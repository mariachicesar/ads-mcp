from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pytest

from shared import approval_store, photo_jobs, social_ledger
from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)
from tests.service_import import load_service_module
from tests.social_fixtures import GOOD, VIDEO_CAPTION

publish = load_service_module("meta-ads", "tools.publish")

CONFIG = {"ad_account_id": "act_123", "access_token": "tok", "app_secret": "sec", "page_id": "999"}


@pytest.fixture
def publish_env(monkeypatch):
    """Stub every Graph call the publish tools make and record them."""
    env: dict[str, list] = {"posts": [], "calls": [], "tokens": []}

    def post_video(config, *, path, fields, file_path, file_url, access_token=None, tool=None):
        env["posts"].append((path, dict(fields)))
        env["tokens"].append(access_token)
        return {"id": "new-video"}

    def get_page_access_token(config, *, page_id, tool=None):
        env["calls"].append(f"token:{page_id}")
        return "page-tok"

    monkeypatch.setattr(publish, "load_meta_ads_config", lambda **kwargs: dict(CONFIG))
    monkeypatch.setattr(publish, "post_video", post_video)
    monkeypatch.setattr(publish, "get_page_access_token", get_page_access_token)
    monkeypatch.setattr(approval_store, "_MEMORY_APPROVAL_STORE", approval_store.InMemoryApprovalStore())
    return env


def _req(payload, approval_id=None):
    return ToolRequest(businessKey="el-cuis", approvalId=approval_id, payload=payload)


def _video(tmp_path, name="a.mp4", data=b"abc"):
    f = tmp_path / name
    f.write_bytes(data)
    return f


# ── upload_ad_video ──────────────────────────────────────────────────────────


def test_upload_ad_video_dry_run_binds_sha(publish_env, tmp_path):
    f = _video(tmp_path)
    r = publish.upload_ad_video(_req({"filePath": str(f), "name": "V1"}), None)

    assert r["approvalId"]
    assert r["data"]["file"]["sha256"] == hashlib.sha256(b"abc").hexdigest()
    assert r["data"]["graphRequest"]["path"] == "act_123/advideos"
    assert publish_env["posts"] == []


def test_upload_ad_video_executes_once(publish_env, tmp_path):
    payload = {"filePath": str(_video(tmp_path)), "name": "V1"}
    dry = publish.upload_ad_video(_req(payload), None)
    done = publish.upload_ad_video(_req(payload, dry["approvalId"]), None)

    assert done["executed"] is True
    assert publish_env["posts"] == [("act_123/advideos", {"name": "V1"})]
    assert done["data"]["result"] == {"videoId": "new-video"}
    with pytest.raises(AdsMcpError):
        publish.upload_ad_video(_req(payload, dry["approvalId"]), None)


def test_upload_ad_video_rejects_changed_file(publish_env, tmp_path):
    f = _video(tmp_path)
    payload = {"filePath": str(f), "name": "V1"}
    dry = publish.upload_ad_video(_req(payload), None)
    f.write_bytes(b"abcd")

    with pytest.raises(AdsMcpError):
        publish.upload_ad_video(_req(payload, dry["approvalId"]), None)
    assert publish_env["posts"] == []


def test_upload_ad_video_by_url(publish_env):
    r = publish.upload_ad_video(_req({"fileUrl": "https://cdn.example/v.mp4", "name": "V"}), None)

    assert r["approvalId"]
    assert r["data"]["file"] == {"url": "https://cdn.example/v.mp4"}


@pytest.mark.parametrize("payload", [
    {"name": "V"},                                                    # no source
    {"name": "V", "filePath": "x.mp4", "fileUrl": "https://a/b.mp4"}, # both
    {"name": "V", "fileUrl": "http://a/b.mp4"},                       # not https
    {"name": "V", "filePath": "missing.mp4"},                         # missing file
])
def test_upload_ad_video_rejects_bad_sources(publish_env, payload):
    with pytest.raises(AdsMcpError) as exc:
        publish.upload_ad_video(_req(payload), None)
    assert exc.value.error_code == "REQUEST_INVALID"


def test_video_source_rejects_wrong_extension_and_oversize(tmp_path, monkeypatch):
    with pytest.raises(AdsMcpError):
        publish._video_source({"filePath": str(_video(tmp_path, "a.avi"))}, "t")

    monkeypatch.setattr(publish, "MAX_VIDEO_BYTES", 2)
    with pytest.raises(AdsMcpError):
        publish._video_source({"filePath": str(_video(tmp_path, "b.mp4"))}, "t")


# ── scheduling helpers + schedule_page_video ─────────────────────────────────


NOW = datetime(2026, 11, 10, 16, 0, tzinfo=timezone.utc)  # 08:00 PST
NOON_NOV12_PT = 1794513600  # 2026-11-12T12:00:00-08:00


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(publish, "_now", lambda: NOW)


def _sched(tmp_path, **extra):
    return {"filePath": str(_video(tmp_path)), "scheduledTime": "2026-11-12T12:00:00",
            "description": "Mariachi El Cuis 🎺", **extra}


def test_parse_schedule_time_naive_is_pacific_after_dst():
    assert publish._parse_schedule_time("2026-11-01T09:00:00", "t") == datetime(2026, 11, 1, 17, 0, tzinfo=timezone.utc)


def test_parse_schedule_time_keeps_explicit_offset():
    assert publish._parse_schedule_time("2026-11-12T12:00:00-08:00", "t").hour == 20


def test_parse_schedule_time_rejects_garbage():
    with pytest.raises(AdsMcpError):
        publish._parse_schedule_time("next tuesday", "t")


def test_schedule_page_video_dry_run_fields(publish_env, fixed_now, tmp_path):
    r = publish.schedule_page_video(_req(_sched(tmp_path, title="Serenata")), None)
    fields = r["data"]["graphRequest"]["fields"]

    assert r["approvalId"]
    assert r["data"]["graphRequest"]["path"] == "999/videos"
    assert fields["scheduled_publish_time"] == NOON_NOV12_PT
    assert fields["published"] is False
    assert fields["title"] == "Serenata" and fields["description"] == "Mariachi El Cuis 🎺"
    assert publish_env["calls"] == [] and publish_env["posts"] == []


@pytest.mark.parametrize("when", ["2026-11-10T08:05:00", "2026-11-09T12:00:00", "2027-02-01T12:00:00"])
def test_schedule_page_video_blocks_out_of_window_times(publish_env, fixed_now, tmp_path, when):
    r = publish.schedule_page_video(_req(_sched(tmp_path, scheduledTime=when)), None)

    assert "approvalId" not in r
    assert any(c["rule"] == "schedule-window" and not c["passed"] for c in r["ruleChecks"])


def test_schedule_page_video_blocks_other_page(publish_env, fixed_now, tmp_path):
    r = publish.schedule_page_video(_req(_sched(tmp_path, pageId="555")), None)

    assert "approvalId" not in r
    assert any(c["rule"] == "page-is-configured" and not c["passed"] for c in r["ruleChecks"])


def test_schedule_page_video_execute_uses_page_token(publish_env, fixed_now, tmp_path):
    payload = _sched(tmp_path)
    dry = publish.schedule_page_video(_req(payload), None)
    done = publish.schedule_page_video(_req(payload, dry["approvalId"]), None)

    assert done["executed"] is True
    assert publish_env["calls"] == ["token:999"]
    assert publish_env["tokens"] == ["page-tok"]
    assert publish_env["posts"][0][0] == "999/videos"
    assert done["data"]["result"] == {"videoId": "new-video"}


# ── schedule_page_reel ───────────────────────────────────────────────────────


@pytest.fixture
def reel_env(publish_env, monkeypatch):
    publish_env["finish_error"] = None

    def graph_request(config, method, path, *, params=None, data=None, access_token=None, tool=None, **kw):
        assert path == "999/video_reels" and access_token == "page-tok"
        if data["upload_phase"] == "start":
            publish_env["calls"].append("start")
            return {"video_id": "vid1", "upload_url": "https://rupload.facebook.com/video-upload/v23.0/vid1"}
        publish_env["calls"].append(f"finish:{data['video_id']}:{data['video_state']}:{data['scheduled_publish_time']}")
        if publish_env["finish_error"]:
            raise publish_env["finish_error"]
        return {"success": True}

    def upload_reel_bytes(config, *, video_id, access_token, file_path, file_url, tool=None):
        publish_env["calls"].append(f"upload:{video_id}")
        return {"success": True}

    monkeypatch.setattr(publish, "_graph_request", graph_request)
    monkeypatch.setattr(publish, "upload_reel_bytes", upload_reel_bytes)
    return publish_env


def test_schedule_page_reel_calls_start_upload_finish_in_order(reel_env, fixed_now, tmp_path):
    payload = _sched(tmp_path)
    dry = publish.schedule_page_reel(_req(payload), None)
    done = publish.schedule_page_reel(_req(payload, dry["approvalId"]), None)

    assert reel_env["calls"] == ["token:999", "start", "upload:vid1", f"finish:vid1:SCHEDULED:{NOON_NOV12_PT}"]
    assert done["data"]["result"]["videoId"] == "vid1"


def test_schedule_page_reel_finish_failure_reports_video_id(reel_env, fixed_now, tmp_path):
    reel_env["finish_error"] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="boom", tool="t")
    payload = _sched(tmp_path)
    dry = publish.schedule_page_reel(_req(payload), None)

    with pytest.raises(AdsMcpError) as exc:
        publish.schedule_page_reel(_req(payload, dry["approvalId"]), None)

    assert exc.value.details["videoId"] == "vid1"
    assert exc.value.details["note"] == "Reel bytes were uploaded but the reel was not scheduled."


def test_schedule_page_reel_dry_run_makes_no_calls(reel_env, fixed_now, tmp_path):
    dry = publish.schedule_page_reel(_req(_sched(tmp_path)), None)

    assert dry["approvalId"]
    assert [s["step"] for s in dry["data"]["graphRequests"]] == [1, 2, 3]
    assert reel_env["calls"] == []


# ── list_scheduled_page_videos + registration ────────────────────────────────


def test_list_scheduled_page_videos_filters_and_converts(publish_env, monkeypatch, fake_s3):
    rows = [
        {"id": "v1", "title": "keep", "published": False, "scheduled_publish_time": NOON_NOV12_PT},
        {"id": "v2", "title": "live", "published": True},
        {"id": "v3", "title": "draft", "published": False},
    ]

    def graph_request(config, method, path, *, params=None, access_token=None, tool=None, **kw):
        assert (method, path, access_token) == ("GET", "999/videos", "page-tok")
        return {"data": rows}

    monkeypatch.setattr(publish, "_graph_request", graph_request)
    r = publish.list_scheduled_page_videos(_req({}), None)

    assert r["mode"] == "read"
    assert [v["id"] for v in r["data"]["videos"]] == ["v1"]
    assert r["data"]["videos"][0]["scheduledPacific"] == "2026-11-12T12:00:00-08:00"


def _ledger(fake_s3, platforms):
    fake_s3.objects["ledger/el-cuis.json"] = json.dumps(
        {"songs": {"a": {"files": ["sha"], "platforms": platforms}}}).encode()


def test_list_scheduled_page_videos_includes_queued_reels(publish_env, monkeypatch, fake_s3):
    # Graph's {page}/videos and {page}/video_reels edges both omit scheduled Reels,
    # so Reels the posting log has as queued are looked up by id.
    _ledger(fake_s3, {"facebook": {"state": "queued", "ref": "reel1"},
                      "instagram": {"state": "queued", "ref": "not-a-video"}})
    calls = []

    def graph_request(config, method, path, *, params=None, access_token=None, tool=None, **kw):
        calls.append(path)
        if path == "999/videos":
            return {"data": []}
        assert (method, path, access_token) == ("GET", "reel1", "page-tok")
        return {"id": "reel1", "description": "d", "published": False,
                "scheduled_publish_time": "2026-11-13T03:00:00+0000"}

    monkeypatch.setattr(publish, "_graph_request", graph_request)
    videos = publish.list_scheduled_page_videos(_req({}), None)["data"]["videos"]

    assert calls == ["999/videos", "reel1"]
    assert [(v["id"], v["scheduledPacific"]) for v in videos] == [("reel1", "2026-11-12T19:00:00-08:00")]


def test_list_scheduled_page_videos_skips_published_and_listed_reels(publish_env, monkeypatch, fake_s3):
    _ledger(fake_s3, {"facebook": {"state": "queued", "ref": "v1"}})
    rows = [{"id": "v1", "published": False, "scheduled_publish_time": NOON_NOV12_PT}]
    calls = []

    def graph_request(config, method, path, **kw):
        calls.append(path)
        return {"data": rows}

    monkeypatch.setattr(publish, "_graph_request", graph_request)
    videos = publish.list_scheduled_page_videos(_req({}), None)["data"]["videos"]

    assert calls == ["999/videos"]  # already listed, no second lookup
    assert [v["id"] for v in videos] == ["v1"]


def test_list_scheduled_page_videos_blocks_other_page(publish_env):
    with pytest.raises(AdsMcpError):
        publish.list_scheduled_page_videos(_req({"pageId": "555"}), None)


def test_http_routes_registered():
    main = load_service_module("meta-ads", "main")
    paths = {r.path for r in main.app.routes}
    assert {"/tools/upload_ad_video", "/tools/schedule_page_video",
            "/tools/schedule_page_reel", "/tools/list_scheduled_page_videos"} <= paths


def test_mcp_tools_registered():
    server = load_service_module("meta-ads", "mcp_server")
    for name in ("meta_ads_upload_ad_video", "meta_ads_schedule_page_video",
                 "meta_ads_schedule_page_reel", "meta_ads_list_scheduled_page_videos"):
        assert hasattr(server, name)


def test_list_scheduled_page_videos_accepts_graph_datetime_strings(publish_env, monkeypatch, fake_s3):
    rows = [
        {"id": "late", "published": False, "scheduled_publish_time": "2026-11-13T20:00:00+0000"},
        {"id": "early", "published": False, "scheduled_publish_time": NOON_NOV12_PT},
    ]
    monkeypatch.setattr(publish, "_graph_request", lambda *a, **k: {"data": rows})

    videos = publish.list_scheduled_page_videos(_req({}), None)["data"]["videos"]

    assert [v["id"] for v in videos] == ["early", "late"]
    assert videos[1]["scheduledPacific"] == "2026-11-13T12:00:00-08:00"


# ── caption rules (profiled businesses) ──────────────────────────────────────


CAPTION_RULES = {"caption-hook", "caption-https-link", "caption-hashtags", "caption-city"}


@pytest.mark.parametrize("tool", ["schedule_page_video", "schedule_page_reel"])
def test_page_tools_block_caption_without_link(tool, reel_env, social_profile_dir, fixed_now, tmp_path):
    r = getattr(publish, tool)(_req(_sched(tmp_path)), None)

    assert "approvalId" not in r
    assert r["summary"].startswith("Blocked by business rules")
    assert any(c["rule"] == "caption-https-link" and not c["passed"] for c in r["ruleChecks"])


@pytest.mark.parametrize("tool", ["schedule_page_video", "schedule_page_reel"])
def test_page_tools_pass_good_caption(tool, reel_env, social_profile_dir, fixed_now, tmp_path):
    r = getattr(publish, tool)(_req(_sched(tmp_path, description=GOOD)), None)

    assert r["approvalId"]
    caption_checks = [c for c in r["ruleChecks"] if c["rule"] in CAPTION_RULES]
    assert {c["rule"] for c in caption_checks} == CAPTION_RULES and all(c["passed"] for c in caption_checks)


# ── posting log ──────────────────────────────────────────────────────────────




@pytest.mark.parametrize("tool,ref", [("schedule_page_video", "new-video"), ("schedule_page_reel", "vid1")])
def test_page_tools_execute_mark_ledger_queued(tool, ref, reel_env, fake_s3, social_profile_dir, fixed_now, tmp_path):
    payload = _sched(tmp_path, description=GOOD)
    dry = getattr(publish, tool)(_req(payload), None)
    getattr(publish, tool)(_req(payload, dry["approvalId"]), None)

    p = json.loads(fake_s3.objects["ledger/el-cuis.json"])["songs"]["a"]["platforms"]["facebook"]
    assert p["state"] == "queued" and p["ref"] == ref
    assert p["scheduledAt"] == "2026-11-12T20:00:00Z"


def test_page_reel_failure_marks_ledger_failed(reel_env, fake_s3, social_profile_dir, fixed_now, tmp_path):
    reel_env["finish_error"] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="boom", tool="t")
    payload = _sched(tmp_path, description=GOOD)
    dry = publish.schedule_page_reel(_req(payload), None)
    with pytest.raises(AdsMcpError):
        publish.schedule_page_reel(_req(payload, dry["approvalId"]), None)

    assert json.loads(fake_s3.objects["ledger/el-cuis.json"])["songs"]["a"]["platforms"]["facebook"]["state"] == "failed"


def test_page_reel_ledger_write_failure_returns_warning(reel_env, fake_s3, social_profile_dir, fixed_now, tmp_path):
    payload = _sched(tmp_path, description=GOOD)
    dry = publish.schedule_page_reel(_req(payload), None)
    real_put = fake_s3.put_object

    def put_object(**kw):
        if kw["Key"].startswith("ledger/"):
            raise RuntimeError("s3 down")
        return real_put(**kw)

    fake_s3.put_object = put_object
    done = publish.schedule_page_reel(_req(payload, dry["approvalId"]), None)

    result = done["data"]["result"]
    assert result["videoId"] == "vid1"
    assert "posting log was not updated" in result["ledgerWarning"]
    assert "ledger/el-cuis.json" not in fake_s3.objects


def test_page_tools_without_profile_write_no_ledger(reel_env, fake_s3, fixed_now, tmp_path):
    payload = _sched(tmp_path)
    dry = publish.schedule_page_video(_req(payload), None)
    publish.schedule_page_video(_req(payload, dry["approvalId"]), None)

    assert not any(k.startswith("ledger/") for k in fake_s3.objects)


# --- social profile ----------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["schedule_page_reel", "schedule_page_video"])
def test_page_tools_refused_when_facebook_is_not_listed(tool, reel_env, demo_profile, fixed_now, tmp_path):
    demo_profile(platforms=["gbp", "instagram"], videoPlatforms=["instagram"])
    with pytest.raises(AdsMcpError, match="platforms") as exc:
        getattr(publish, tool)(ToolRequest(businessKey="demo-client", payload=_sched(tmp_path)), None)
    assert exc.value.error_code == "REQUEST_INVALID" and reel_env["calls"] == []


def test_only_the_ad_upload_needs_an_ad_account(reel_env, fake_s3, monkeypatch, fixed_now, tmp_path):
    seen = []
    monkeypatch.setattr(publish, "load_meta_ads_config", lambda **kw: seen.append(kw.get("organic", False)) or dict(CONFIG))
    monkeypatch.setattr(publish, "_graph_request", lambda *a, **kw: {"data": []})
    publish.schedule_page_video(_req(_sched(tmp_path)), None)
    publish.schedule_page_reel(_req(_sched(tmp_path)), None)
    publish.list_scheduled_page_videos(_req({}), None)
    publish.upload_ad_video(_req({"filePath": str(_video(tmp_path)), "name": "V1"}), None)
    assert seen == [True, True, True, False]


# ── post_key (photo-job clients) ─────────────────────────────────────────────


VIDEO_TOOLS = ["schedule_page_reel", "schedule_page_video"]


def _demo_payload(tmp_path, **extra):
    f = _video(tmp_path, "PXL_20260425_004000000.mp4", b"clip")
    return {"filePath": str(f), "scheduledTime": "2026-11-12T12:00:00", "description": VIDEO_CAPTION,
            "postKey": "video-20260425-0040", **extra}


def _demo_req(payload, approval_id=None):
    return ToolRequest(businessKey="demo-client", approvalId=approval_id, payload=payload)


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_video_is_logged_under_its_post_key_and_not_offered_twice(tool, reel_env, fake_s3, demo_profile,
                                                                  fixed_now, tmp_path):
    demo_profile()
    payload = _demo_payload(tmp_path)
    dry = getattr(publish, tool)(_demo_req(payload), None)
    assert all(c["passed"] for c in dry["ruleChecks"])
    getattr(publish, tool)(_demo_req(payload, dry["approvalId"]), None)
    assert list(social_ledger.load("demo-client")["songs"]) == ["video-20260425-0040"]
    again = getattr(publish, tool)(_demo_req(payload), None)
    assert "approvalId" not in again
    assert not next(c for c in again["ruleChecks"] if c["rule"] == "job-not-queued")["passed"]


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_post_key_is_required_for_a_photo_job_client(tool, reel_env, demo_profile, fixed_now, tmp_path):
    demo_profile()
    payload = _demo_payload(tmp_path)
    del payload["postKey"]
    with pytest.raises(AdsMcpError, match="postKey"):
        getattr(publish, tool)(_demo_req(payload), None)


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_blocked_city_blocks_a_page_video(tool, reel_env, fake_s3, demo_profile, fixed_now, tmp_path):
    demo_profile()
    caption = VIDEO_CAPTION.replace("Springfield", "Springfield and Capital City")
    r = getattr(publish, tool)(_demo_req(_demo_payload(tmp_path, description=caption)), None)
    assert "approvalId" not in r
    assert not next(c for c in r["ruleChecks"] if c["rule"] == "blocked-city")["passed"]


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_post_key_needs_a_local_file(tool, reel_env, demo_profile, fixed_now, tmp_path):
    demo_profile()                                  # a URL cannot be hashed or logged, so it could post twice
    payload = _demo_payload(tmp_path, fileUrl="https://cdn.example/a.mp4")
    del payload["filePath"]
    with pytest.raises(AdsMcpError, match="filePath"):
        getattr(publish, tool)(_demo_req(payload), None)


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_el_cuis_page_rules_and_log_key_are_unchanged(tool, reel_env, fake_s3, social_profile_dir,
                                                      fixed_now, tmp_path):                        # El Cuis pin
    payload = _sched(tmp_path, description=GOOD)
    dry = getattr(publish, tool)(_req(payload), None)
    assert [c["rule"] for c in dry["ruleChecks"]] == ["page-is-configured", "schedule-window", "caption-hook",
                                                      "caption-https-link", "caption-hashtags", "caption-city", "phone"]
    getattr(publish, tool)(_req(payload, dry["approvalId"]), None)
    assert list(social_ledger.load("el-cuis")["songs"]) == ["a"]
    with pytest.raises(AdsMcpError, match="postKey"):
        getattr(publish, tool)(_req({**payload, "postKey": "video-20260425-0040"}), None)


@pytest.mark.parametrize("name,fn", [("meta_ads_schedule_page_video", "schedule_page_video"),
                                     ("meta_ads_schedule_page_reel", "schedule_page_reel"),
                                     ("meta_ads_schedule_instagram_reel", "schedule_instagram_reel")])
def test_mcp_video_tools_pass_post_key(name, fn, monkeypatch):
    server = load_service_module("meta-ads", "mcp_server")
    seen = []
    monkeypatch.setattr(server, fn, lambda request, request_id: seen.append(request.payload) or {})
    args = {"business_key": "demo-client", "scheduled_time": "2026-11-12T12:00:00", "file_path": "a.mp4",
            ("caption" if "instagram" in name else "description"): "x"}
    getattr(server, name)(**args)
    getattr(server, name)(**args, post_key="video-20260425-0040")
    assert "postKey" not in seen[0] and seen[1]["postKey"] == "video-20260425-0040"


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_another_phone_number_blocks_a_page_video(tool, reel_env, fake_s3, demo_profile, fixed_now, tmp_path):
    demo_profile()
    caption = VIDEO_CAPTION.replace("Call 555-010-0199", "Call 555-010-0199 or 626-922-0091")
    r = getattr(publish, tool)(_demo_req(_demo_payload(tmp_path, description=caption)), None)
    assert "approvalId" not in r
    assert not next(c for c in r["ruleChecks"] if c["rule"] == "phone-own")["passed"]


@pytest.mark.parametrize("title,rule", [("Drain in Capital City", "blocked-city"),
                                        ("Drain cleared, call 626-922-0091", "phone-own")])
def test_page_video_title_is_checked(title, rule, reel_env, fake_s3, demo_profile, fixed_now, tmp_path):
    demo_profile()
    r = publish.schedule_page_video(_demo_req(_demo_payload(tmp_path, title=title)), None)
    assert "approvalId" not in r
    assert [c["rule"] for c in r["ruleChecks"] if not c["passed"]] == [rule]


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_a_photo_job_key_is_refused_for_a_page_video(tool, reel_env, demo_profile, fixed_now, tmp_path):
    demo_profile()
    payload = _demo_payload(tmp_path, postKey="job-20260425-0029", filePath=str(tmp_path / "missing.mp4"))
    with pytest.raises(AdsMcpError, match="videoKey") as exc:
        getattr(publish, tool)(_demo_req(payload), None)
    assert exc.value.error_code == "REQUEST_INVALID" and reel_env["calls"] == [] and reel_env["posts"] == []


# ── lost responses ───────────────────────────────────────────────────────────


def _upstream(status=None, retryable=False):
    return AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="boom", tool="t", retryable=retryable,
                       details={"reason": "x", **({"httpStatus": status} if status else {})})


def _break_upload(tool, env, monkeypatch, error):
    """Fail the last upload call of either tool."""
    env["finish_error"] = error
    if tool == "schedule_page_video":
        monkeypatch.setattr(publish, "post_video", lambda *a, **k: (_ for _ in ()).throw(error))


def _run_failing(tool, make_req, payload):
    dry = getattr(publish, tool)(make_req(payload), None)
    with pytest.raises(Exception) as exc:
        getattr(publish, tool)(make_req(payload, dry["approvalId"]), None)
    return exc.value


def _offered(tmp_path, profile):
    videos = photo_jobs.find_new_jobs(profile, social_ledger.load("demo-client"), folder=str(tmp_path))["videos"]
    return videos[0]["missingPlatforms"]


@pytest.mark.parametrize("make_error", [
    lambda: _upstream(retryable=True), lambda: _upstream(500), _upstream, lambda: _upstream(200),
    lambda: _upstream(400, retryable=True), lambda: RuntimeError("socket closed")],
    ids=["timeout", "5xx", "no-status", "error-in-200", "transient-400", "other-exception"])
@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_keyed_video_with_unknown_outcome_stays_queued(tool, make_error, reel_env, fake_s3, demo_profile, monkeypatch,
                                                       fixed_now, tmp_path):
    profile = demo_profile()
    _break_upload(tool, reel_env, monkeypatch, make_error())
    raised = _run_failing(tool, _demo_req, _demo_payload(tmp_path))

    assert isinstance(raised, AdsMcpError) and not raised.retryable
    assert "unknown" in raised.message and "Meta Business Suite" in raised.message
    assert "was not scheduled" not in str(raised.details)
    record = social_ledger.load("demo-client")["songs"]["video-20260425-0040"]["platforms"]["facebook"]
    assert record["state"] == "queued" and record["ref"] is None
    assert _offered(tmp_path, profile) == ["instagram"]


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_keyed_video_refused_by_meta_is_failed_and_offered_again(tool, reel_env, fake_s3, demo_profile, monkeypatch,
                                                                 fixed_now, tmp_path):
    profile = demo_profile()
    error = _upstream(400)
    _break_upload(tool, reel_env, monkeypatch, error)
    assert _run_failing(tool, _demo_req, _demo_payload(tmp_path)) is error
    record = social_ledger.load("demo-client")["songs"]["video-20260425-0040"]["platforms"]["facebook"]
    assert record["state"] == "failed"
    assert "facebook" in _offered(tmp_path, profile)


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_keyed_video_without_a_page_token_is_failed(tool, reel_env, fake_s3, demo_profile, monkeypatch,
                                                    fixed_now, tmp_path):
    profile = demo_profile()
    error = _upstream(retryable=True)               # the token is read before anything is uploaded
    monkeypatch.setattr(publish, "get_page_access_token", lambda *a, **k: (_ for _ in ()).throw(error))
    assert _run_failing(tool, _demo_req, _demo_payload(tmp_path)) is error
    assert reel_env["calls"] == [] and "facebook" in _offered(tmp_path, profile)


def test_unknown_outcome_says_when_the_log_was_not_written(reel_env, fake_s3, demo_profile, monkeypatch,
                                                           fixed_now, tmp_path):
    demo_profile()
    reel_env["finish_error"] = _upstream(retryable=True)
    monkeypatch.setattr(social_ledger, "mark", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("s3 down")))
    raised = _run_failing("schedule_page_reel", _demo_req, _demo_payload(tmp_path))
    assert "unknown" in raised.message and "posting log was not updated" in raised.message


@pytest.mark.parametrize("tool", VIDEO_TOOLS)
def test_el_cuis_video_timeout_is_unchanged(tool, reel_env, fake_s3, social_profile_dir, monkeypatch,
                                            fixed_now, tmp_path):                                  # El Cuis pin
    error = _upstream(retryable=True)
    _break_upload(tool, reel_env, monkeypatch, error)
    assert _run_failing(tool, _req, _sched(tmp_path, description=GOOD)) is error
    assert error.message == "boom" and error.retryable
    if tool == "schedule_page_reel":
        assert error.details["note"] == "Reel bytes were uploaded but the reel was not scheduled."
    assert social_ledger.load("el-cuis")["songs"]["a"]["platforms"]["facebook"]["state"] == "failed"
