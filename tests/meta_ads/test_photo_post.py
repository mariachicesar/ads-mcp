from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

from shared import approval_store, media_queue, social_ledger
from shared.errors import AdsMcpError
from shared.models import ToolRequest
from shared.scheduling import sha256_file
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)
from tests.service_import import load_service_module

NOW = datetime(2026, 11, 12, 16, 0, tzinfo=timezone.utc)  # 08:00 PST
SLOT = "2026-11-19T19:00:00"  # Pacific -> 2026-11-20T03:00:00Z
TEXT = "Leaky valve replaced\nNew shutoff valve, no more drips.\nCall 555-010-0199"
CAPTIONS = {"facebook": TEXT, "instagram": TEXT + "\n\n#plumber #demoplumbing"}
LINK = "https://www.demoplumbing.example/valves?utm_source=facebook&utm_medium=social&utm_campaign=job-posts"
PHOTOS = {"a.jpg": ((1200, 900), "red"), "b.jpg": ((900, 1200), "blue"), "c.jpg": ((1600, 900), "yellow")}


@pytest.fixture
def env(monkeypatch, fake_s3, demo_profile, tmp_path):
    demo_profile()
    monkeypatch.setattr(approval_store, "_MEMORY_APPROVAL_STORE", approval_store.InMemoryApprovalStore())
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    mod = load_service_module("meta-ads", "tools.photo_post")
    monkeypatch.setattr(mod, "_now", lambda: NOW)
    monkeypatch.setattr(mod, "load_meta_ads_config", lambda **k: {"access_token": "tok", "page_id": "999"})
    monkeypatch.setattr(mod, "get_page_access_token", lambda *a, **k: "page-tok")
    monkeypatch.setattr(mod, "get_instagram_user_id", lambda *a, **k: "178")
    monkeypatch.setattr(mod, "check_instagram_publish_access", lambda *a, **k: (True, "ok", "demo"))
    monkeypatch.setattr(mod, "_graph_request", lambda *a, **k: {"name": "Demo Plumbing Page", "instagram_business_account": {"id": "178"}})
    return {"s3": fake_s3, "mod": mod, "tmp": tmp_path}


def _req(payload, approval_id=None):
    return ToolRequest(businessKey="demo-client", approvalId=approval_id, dryRun=approval_id is None, payload=payload)


def _payload(tmp, platform, /, **extra):
    for name, (size, colour) in PHOTOS.items():
        Image.new("RGB", size, colour).save(tmp / name)
    return {"platform": platform, "jobKey": "job-20260425-0029", "files": [str(tmp / name) for name in PHOTOS],
            "scheduledTime": SLOT, "caption": CAPTIONS[platform] if platform in CAPTIONS else TEXT,
            **({"link": LINK} if platform == "facebook" else {}), **extra}


def _failed(r):
    return {c["rule"] for c in r["ruleChecks"] if not c["passed"]}


def _message(r, rule):
    return next(c["message"] for c in r["ruleChecks"] if c["rule"] == rule)


def test_facebook_dry_run_and_entry_contract(env):                   # Review Focus 1
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None)
    entry = r["data"]["entry"]
    assert r["mode"] == "dry-run" and r["approvalId"] and _failed(r) == set()
    assert entry["postText"] == TEXT + "\n\n" + LINK == r["data"]["publishedText"]
    assert (entry["platform"], entry["mediaType"], entry["pageId"], entry["businessName"]) == (
        "facebook", "photo", "999", "Demo Plumbing")
    assert entry["jobKey"] == entry["songKey"] == "job-20260425-0029"
    assert not {"caption", "summary", "videoKey", "imageKey"} & entry.keys()
    assert len(r["data"]["photoPaths"]) == 3 and env["s3"].objects == {}


def test_instagram_photos_share_the_cover_shape(env):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)
    sizes = [Image.open(p).size for p in r["data"]["photoPaths"]]
    assert _failed(r) == set() and sizes[0] == (1200, 900) and r["data"]["entry"]["igUserId"] == "178"
    assert all(abs(w / h - 1200 / 900) < 0.01 for w, h in sizes)
    assert all(len(Image.open(p).getexif()) == 0 for p in r["data"]["photoPaths"])


def test_instagram_tall_cover_is_padded_to_four_by_five(env):        # Review Focus 3
    p = _payload(env["tmp"], "instagram"); p["files"] = [p["files"][1], p["files"][0]]
    sizes = [Image.open(x).size for x in env["mod"].schedule_photo_post(_req(p), None)["data"]["photoPaths"]]
    assert sizes[0] == (960, 1200) and abs(sizes[1][0] / sizes[1][1] - 0.8) < 0.01


@pytest.mark.parametrize("platform", ["facebook", "instagram"])
def test_execute_uploads_enqueues_and_logs(env, platform):
    p = _payload(env["tmp"], platform)
    dry = env["mod"].schedule_photo_post(_req(p), None)
    done = env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)
    keys = done["data"]["result"]["imageKeys"]
    [entry] = media_queue.list_entries(states=("pending",), business_key="demo-client", platform=platform)
    assert done["executed"] and len(keys) == 3 and all(k.startswith("images/demo-client/") for k in keys)
    assert entry["imageKeys"] == keys and entry["postText"] == dry["data"]["publishedText"]
    song = social_ledger.load("demo-client")["songs"]["job-20260425-0029"]
    assert len(song["files"]) == 3 and song["platforms"][platform]["state"] == "queued"


@pytest.mark.parametrize("platform,change,rule", [
    ("instagram", {"caption": TEXT + "\nhttps://www.demoplumbing.example/\n#plumber #demoplumbing"}, "caption-no-link"),
    ("instagram", {"caption": TEXT}, "profile-hashtags"),
    ("instagram", {"caption": TEXT + "\n\n" + " ".join(f"#t{i}" for i in range(29)) + " #plumber #demoplumbing"}, "caption-length"),
    ("facebook", {"caption": TEXT + " or 626-922-0091"}, "phone-own"),
    ("facebook", {"link": "https://mariachielcuis.com/"}, "site-link"),
    ("facebook", {"caption": "Valve job in Capital City\nDone."}, "blocked-city"),
    ("facebook", {"jobCity": "Capital City"}, "job-city"),
    ("facebook", {"caption": "Hook\n" + "x" * 2200}, "caption-length"),
    ("facebook", {"caption": "#plumber first"}, "caption-hook")])
def test_blocking_rules(env, platform, change, rule):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], platform, **change)), None)
    assert rule in _failed(r) and not r.get("approvalId")


def test_account_not_reachable_blocks(env, monkeypatch):
    err = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="cannot see the Page")
    monkeypatch.setattr(env["mod"], "get_page_access_token", lambda *a, **k: (_ for _ in ()).throw(err))
    monkeypatch.setattr(env["mod"], "get_instagram_user_id", lambda *a, **k: None)
    assert "facebook-page" in _failed(env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None))
    assert "instagram-linked" in _failed(env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None))


def test_platform_not_in_profile_is_refused(env, demo_profile):
    demo_profile(platforms=["gbp", "facebook"])
    with pytest.raises(AdsMcpError, match="platforms"):
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)


@pytest.mark.parametrize("change", [{"platform": "tiktok"}, {"files": []}, {"jobKey": "Reloj"}, {"files": ["C:/nope.jpg"]}])
def test_invalid_arguments(env, change):
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook", **change)), None)


def test_more_than_ten_photos_same_photo_twice_and_instagram_link_are_invalid(env):
    p = _payload(env["tmp"], "facebook")
    for bad in ({**p, "files": p["files"][:1] * 2}, {**p, "files": p["files"] * 4},
                {**_payload(env["tmp"], "instagram"), "link": LINK}):
        with pytest.raises(AdsMcpError):
            env["mod"].schedule_photo_post(_req(bad), None)


def test_corrupt_photo_or_missing_pillow_is_a_blocking_rule(env, monkeypatch):    # Review Focus 5
    p = _payload(env["tmp"], "facebook"); Path(p["files"][2]).write_bytes(b"not an image")
    assert "photos" in _failed(env["mod"].schedule_photo_post(_req(p), None))
    monkeypatch.setitem(sys.modules, "shared.photo_prepare", None)   # import now raises ImportError
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)
    assert "photos" in _failed(r) and "Pillow" in next(c["message"] for c in r["ruleChecks"] if c["rule"] == "photos")


def test_job_posted_elsewhere_is_open_here_but_not_twice(env):
    p = _payload(env["tmp"], "facebook")
    sha = sha256_file(p["files"][0])
    social_ledger.mark("demo-client", song_key=p["jobKey"], sha256=sha, platform="gbp", state="queued",
                       scheduled_at="2026-11-20T03:00:00Z", ref="g1")
    dry = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(dry) == set()
    env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)
    assert "job-not-queued" in _failed(env["mod"].schedule_photo_post(_req(p), None))


def test_editing_a_photo_after_the_dry_run_invalidates_the_approval(env):
    p = _payload(env["tmp"], "facebook"); dry = env["mod"].schedule_photo_post(_req(p), None)
    Image.new("RGB", (1200, 900), "green").save(p["files"][1])
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)


def test_cancel_marks_the_platform_cancelled(env):
    p = _payload(env["tmp"], "instagram"); dry = env["mod"].schedule_photo_post(_req(p), None)
    entry_id = env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)["data"]["result"]["entryId"]
    ig = load_service_module("meta-ads", "tools.instagram")
    c = ig.cancel_scheduled_social(_req({"entryId": entry_id}), None)
    ig.cancel_scheduled_social(_req({"entryId": entry_id}, c["approvalId"]), None)
    assert social_ledger.load("demo-client")["songs"][p["jobKey"]]["platforms"]["instagram"]["state"] == "cancelled"


def test_mcp_server_registers_the_tool():
    assert load_service_module("meta-ads", "mcp_server").meta_ads_schedule_photo_post is not None


def test_each_platform_runs_its_own_rules(env):
    shared = {"schedule-window", "photos", "caption-hook", "caption-length", "caption-no-link", "phone-own",
              "blocked-city", "job-city", "job-not-queued", "job-key"}
    for platform, own in (("facebook", {"facebook-page", "site-link"}),
                          ("instagram", {"instagram-linked", "profile-hashtags"})):
        r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], platform)), None)
        assert {c["rule"] for c in r["ruleChecks"]} == shared | own
    p = _payload(env["tmp"], "facebook"); del p["link"]
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert "site-link" not in {c["rule"] for c in r["ruleChecks"]} and r["data"]["publishedText"] == TEXT


@pytest.mark.parametrize("cover,other", [
    ((4000, 3000), (3000, 4000)), ((4000, 3000), (1300, 1200)), ((1910, 900), (901, 1203)),
    ((3000, 4000), (1001, 700)), ((900, 1200), (1439, 1300))])
def test_every_instagram_photo_stays_inside_the_limits(env, cover, other):
    p = _payload(env["tmp"], "instagram")
    p["files"] = p["files"][:2]
    for path, size, colour in zip(p["files"], (cover, other), ("red", "blue")):
        Image.new("RGB", size, colour).save(path)
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(r) == set()
    ratios = [photo["width"] / photo["height"] for photo in r["data"]["photos"]]
    assert all(320 <= photo["width"] <= 1440 for photo in r["data"]["photos"])
    assert all(0.8 <= ratio <= 1.91 for ratio in ratios) and abs(ratios[0] - ratios[1]) < 0.015


@pytest.mark.parametrize("cover,other", [
    ((1910, 1000), (755, 755)), ((1600, 1200), (810, 1082)), ((1910, 1000), (800, 780)), ((900, 1200), (1001, 700))])
def test_shaping_an_instagram_photo_takes_few_prepare_calls(env, monkeypatch, cover, other):
    from shared import photo_prepare

    p = _payload(env["tmp"], "instagram")
    p["files"] = p["files"][:2]
    for path, size, colour in zip(p["files"], (cover, other), ("red", "blue")):
        Image.new("RGB", size, colour).save(path)
    calls, real = [], photo_prepare.prepare_photo

    def counted(src, *args, **kwargs):
        calls.append(src)
        assert calls.count(p["files"][1]) <= 4, "too many prepare_photo calls for one photo"
        return real(src, *args, **kwargs)

    monkeypatch.setattr(photo_prepare, "prepare_photo", counted)
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(r) == set() and p["files"][1] in calls
    for photo in r["data"]["photos"]:
        assert 320 <= photo["width"] <= 1440 and 0.8 <= photo["width"] / photo["height"] <= 1.91


def test_wrong_phone_number_in_the_link_is_blocked(env):
    link = "https://www.demoplumbing.example/valves?utm_content=626-922-0091"
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook", link=link)), None)
    assert _failed(r) == {"phone-own"} and not r.get("approvalId")
    assert media_queue.list_entries(states=media_queue.STATES) == []


def test_normal_tracking_link_passes_the_phone_rule(env):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook", link=LINK)), None)
    assert LINK.endswith("?utm_source=facebook&utm_medium=social&utm_campaign=job-posts")
    assert _failed(r) == set() and r["approvalId"]


def test_narrow_or_heavy_photo_is_blocked(env, monkeypatch):
    p = _payload(env["tmp"], "instagram")
    Image.new("RGB", (300, 300), "red").save(p["files"][0])
    assert "photos" in _failed(env["mod"].schedule_photo_post(_req(p), None))
    monkeypatch.setattr(env["mod"], "FB_MAX_BYTES", 10)
    assert "photos" in _failed(env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None))
    monkeypatch.setattr(env["mod"], "IG_MAX_BYTES", 10)
    assert "photos" in _failed(env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None))


def test_empty_page_token_and_failed_instagram_lookup_block(env, monkeypatch):
    err = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="cannot see the Page")
    monkeypatch.setattr(env["mod"], "get_page_access_token", lambda *a, **k: "")
    monkeypatch.setattr(env["mod"], "get_instagram_user_id", lambda *a, **k: (_ for _ in ()).throw(err))
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None)
    assert _failed(r) == {"facebook-page"} and not r.get("approvalId")
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)
    assert _failed(r) == {"instagram-linked"} and "cannot see the Page" in _message(r, "instagram-linked")


def test_unposted_job_photos_are_logged_and_bound(env):
    p = _payload(env["tmp"], "facebook")
    posted, extra = p["files"][:2], p["files"][2]
    p.update(files=posted, jobFiles=[extra])
    dry = env["mod"].schedule_photo_post(_req(p), None)
    assert dry["data"]["jobFiles"] == [*posted, extra] and len(dry["data"]["photoPaths"]) == 2
    done = env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)
    song = social_ledger.load("demo-client")["songs"][p["jobKey"]]
    assert sorted(song["files"]) == sorted(sha256_file(f) for f in [*posted, extra])
    assert len(done["data"]["result"]["imageKeys"]) == 2

    p["jobKey"] = "job-20260426-0029"
    Image.new("RGB", (640, 480), "purple").save(posted[0])
    Image.new("RGB", (640, 480), "orange").save(posted[1])
    Image.new("RGB", (640, 480), "pink").save(extra)
    dry = env["mod"].schedule_photo_post(_req(p), None)
    Image.new("RGB", (640, 480), "green").save(extra)
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)


@pytest.mark.parametrize("change", [{"files": "a.jpg"}, {"jobFiles": "a.jpg"}, {"jobFiles": ["C:/nope.jpg"]},
                                    {"caption": "  "}, {"jobKey": "job-20260425-0029\n"}])
def test_more_invalid_arguments(env, change):
    with pytest.raises(AdsMcpError) as exc:
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook", **change)), None)
    assert exc.value.error_code == "REQUEST_INVALID"


def test_profile_and_display_name_are_required(env, demo_profile, social_profile_dir):
    demo_profile(displayName="")
    with pytest.raises(AdsMcpError, match="displayName"):
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None)
    (social_profile_dir / "demo-client.json").unlink()
    with pytest.raises(AdsMcpError, match="no social profile"):
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None)


def test_photo_post_refused_for_a_video_client(env):
    request = ToolRequest(businessKey="el-cuis", payload=_payload(env["tmp"], "facebook"))
    with pytest.raises(AdsMcpError, match="does not post photo jobs"):
        env["mod"].schedule_photo_post(request, None)
    assert env["s3"].objects == {}


def test_mcp_server_starts_without_pillow(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setitem(sys.modules, "shared.photo_prepare", None)
    server = load_service_module("meta-ads", "mcp_server")
    assert server.meta_ads_schedule_instagram_reel is not None and server.meta_ads_schedule_photo_post is not None


def _graph(monkeypatch, mod, row):
    calls = []

    def graph_request(config, method, path, *, params=None, tool=None, **kw):
        calls.append((method, path))
        if isinstance(row, Exception):
            raise row
        return row

    monkeypatch.setattr(mod, "_graph_request", graph_request)
    return calls


def test_account_rules_name_the_page(env):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "facebook")), None)
    assert "Demo Plumbing Page" in _message(r, "facebook-page") and "999" in _message(r, "facebook-page")
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)
    assert "Demo Plumbing Page" in _message(r, "instagram-linked")


@pytest.mark.parametrize("linked", [{"instagram_business_account": {"id": "555"}}, {}])
def test_instagram_account_of_another_page_is_blocked(env, monkeypatch, linked):
    calls = _graph(monkeypatch, env["mod"], {"name": "Demo Plumbing Page", **linked})
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], "instagram")), None)
    assert _failed(r) == {"instagram-linked"} and not r.get("approvalId")
    assert "178" in _message(r, "instagram-linked") and "Demo Plumbing Page" in _message(r, "instagram-linked")
    assert calls == [("GET", "999")]


@pytest.mark.parametrize("platform,rule", [("facebook", "facebook-page"), ("instagram", "instagram-linked")])
def test_unreadable_page_blocks(env, monkeypatch, platform, rule):
    _graph(monkeypatch, env["mod"], AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="no such Page"))
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"], platform)), None)
    assert _failed(r) == {rule} and "no such Page" in _message(r, rule)
