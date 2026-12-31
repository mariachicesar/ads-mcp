from __future__ import annotations

import shutil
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
SLOT_Z = "2026-11-20T03:00:00Z"
SUMMARY = "Panel upgrade done right\nNew 200A panel, labeled breakers, clean wiring."
LINK = ("https://www.rnrelectrician.com/services/electrical-panel-upgrades"
        "?utm_source=gbp&utm_medium=social&utm_campaign=job-posts")
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "social_profiles" / "rnr-electrician.json"


@pytest.fixture
def env(monkeypatch, fake_s3, social_profile_dir, tmp_path):
    shutil.copy(FIXTURE, social_profile_dir / "rnr-electrician.json")
    monkeypatch.setattr(approval_store, "_MEMORY_APPROVAL_STORE", approval_store.InMemoryApprovalStore())
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    mod = load_service_module("gbp", "tools.photo_post")
    monkeypatch.setattr(mod, "_now", lambda: NOW)
    return {"s3": fake_s3, "mod": mod, "tmp": tmp_path}


def _req(payload, approval_id=None):
    return ToolRequest(businessKey="rnr-electrician", approvalId=approval_id, dryRun=approval_id is None,
                       payload=payload)


def _payload(tmp):
    first, second = tmp / "PXL_20260425_002948011.jpg", tmp / "PXL_20260425_003100000.jpg"
    for path, colour in ((first, "red"), (second, "blue")):
        Image.new("RGB", (1200, 900), colour).save(path)
    return {"filePath": str(first), "jobFiles": [str(first), str(second)], "jobKey": "job-20260425-0029",
            "scheduledTime": SLOT, "summary": SUMMARY, "link": LINK}


def _failed(r):
    return {c["rule"] for c in r["ruleChecks"] if not c["passed"]}


def _execute(env, payload):
    dry = env["mod"].schedule_photo_post(_req(payload), None)
    return dry, env["mod"].schedule_photo_post(_req(payload, dry["approvalId"]), None)


def test_dry_run_previews_prepared_photo(env):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"])), None)
    assert r["mode"] == "dry-run" and r["approvalId"] and _failed(r) == set()
    assert {"schedule-window", "gbp-photo", "caption-hook", "gbp-no-phone", "gbp-length", "site-link",
            "job-city", "blocked-city", "job-not-queued", "job-key"} == {c["rule"] for c in r["ruleChecks"]}
    with Image.open(r["data"]["photoPath"]) as img:
        assert img.size == (1200, 900) and len(img.getexif()) == 0
    assert r["data"]["photo"]["width"] == 1200 and r["data"]["photo"]["height"] == 900
    assert r["data"]["photo"]["bytes"] == Path(r["data"]["photoPath"]).stat().st_size
    entry = r["data"]["entry"]
    assert entry["jobKey"] == entry["songKey"] == "job-20260425-0029" and entry["mediaType"] == "photo"
    assert entry["linkLine"] == "Learn more: " + LINK and entry["languageCode"] == "en"
    assert entry["businessName"] == "RnR Electrician" and entry["postText"] == SUMMARY
    assert entry["platform"] == "gbp" and entry["scheduledAt"] == SLOT_Z and "imageKey" not in entry
    assert media_queue.list_entries(states=media_queue.STATES) == []   # nothing queued on a dry run


def test_execute_uploads_enqueues_and_logs_all_job_photos(env):
    p = _payload(env["tmp"])
    dry, done = _execute(env, p)
    assert done["executed"] and done["data"]["result"]["imageKey"].startswith("images/rnr-electrician/")
    [entry] = media_queue.list_entries(states=("pending",), business_key="rnr-electrician", platform="gbp")
    assert entry["imageKey"] == done["data"]["result"]["imageKey"] and entry["linkLine"].endswith(LINK)
    assert entry["id"] == done["data"]["result"]["entryId"]
    assert entry["videoSha256"] == sha256_file(p["filePath"])
    assert env["s3"].objects[entry["imageKey"]] == Path(dry["data"]["photoPath"]).read_bytes()
    song = social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]
    assert len(song["files"]) == 2 and song["platforms"]["gbp"]["state"] == "queued"


@pytest.mark.parametrize("job_files", [None, "second-only"])
def test_cover_is_always_part_of_the_job(env, job_files):
    p = _payload(env["tmp"])
    second = p.pop("jobFiles")[1]
    if job_files:
        p["jobFiles"] = [second]
    dry, _ = _execute(env, p)
    expected = [p["filePath"], *([second] if job_files else [])]
    assert dry["data"]["jobFiles"] == expected
    song = social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]
    assert sorted(song["files"]) == sorted(sha256_file(f) for f in expected)


@pytest.mark.parametrize("change,rule", [
    ({"summary": SUMMARY + "\nCall 818-430-4020"}, "gbp-no-phone"),
    ({"summary": "Panel upgrade in Pasadena\nClean work."}, "blocked-city"),
    ({"jobCity": "Pasadena"}, "job-city"),
    ({"link": "http://www.rnrelectrician.com/"}, "site-link"),
    ({"link": "https://mariachielcuis.com/"}, "site-link"),
    ({"link": "https://www.rnrelectrician.com/pasadena-electrician"}, "blocked-city"),
    ({"link": "https://www.rnrelectrician.com/x\nCall 626-922-0091"}, "site-link"),
    ({"link": "https://www.rnrelectrician.com/x\nCall 626-922-0091"}, "gbp-no-phone"),
    ({"link": "https://www.rnrelectrician.com/x?call=626-922-0091"}, "gbp-no-phone"),
    ({"summary": "#electrician\nClean work."}, "caption-hook"),
    ({"scheduledTime": "2026-11-12T08:05:00"}, "schedule-window"),
    ({"summary": "Hook\n" + "x" * 1500}, "gbp-length")])
def test_blocking_rules(env, change, rule):
    r = env["mod"].schedule_photo_post(_req({**_payload(env["tmp"]), **change}), None)
    assert rule in _failed(r) and not r.get("approvalId")


def test_length_counts_the_blank_line_and_link_line(env):
    room = 1500 - 2 - len("Learn more: " + LINK)
    ok = "Hook\n" + "x" * (room - 5)
    for summary, blocked in ((ok, False), (ok + "x", True)):
        r = env["mod"].schedule_photo_post(_req({**_payload(env["tmp"]), "summary": summary}), None)
        assert ("gbp-length" in _failed(r)) is blocked


def test_corrupt_cover_is_a_blocking_rule_not_a_crash(env):    # Review Focus 4
    p = _payload(env["tmp"])
    Path(p["filePath"]).write_bytes(b"not an image")
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert "gbp-photo" in _failed(r) and not r.get("approvalId")
    assert r["data"]["photoPath"] is None and r["data"]["photo"] is None


def test_tiny_cover_is_blocked(env):
    p = _payload(env["tmp"])
    Image.new("RGB", (1200, 200), "red").save(p["filePath"])
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert "gbp-photo" in _failed(r) and not r.get("approvalId")


@pytest.mark.parametrize("index", [0, 1])
def test_editing_a_job_photo_after_dry_run_invalidates_approval(env, index):
    p = _payload(env["tmp"])
    dry = env["mod"].schedule_photo_post(_req(p), None)
    Image.new("RGB", (1200, 900), "green").save(p["jobFiles"][index])
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)


@pytest.mark.parametrize("change", [
    {"jobKey": "Reloj"}, {"jobKey": "job-20260425-0029\n"}, {"filePath": "C:/nope.jpg"},
    {"jobFiles": ["C:/nope.jpg"]}, {"jobFiles": "not-a-list"}, {"filePath": __file__},
    {"summary": "  "}, {"link": ""}])
def test_invalid_arguments(env, change):
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req({**_payload(env["tmp"]), **change}), None)


def test_profile_is_required(env, social_profile_dir):
    (social_profile_dir / "rnr-electrician.json").unlink()
    with pytest.raises(AdsMcpError, match="no social profile"):
        env["mod"].schedule_photo_post(_req(_payload(env["tmp"])), None)


def test_cancel_marks_the_job_cancelled(env):
    entry_id = _execute(env, _payload(env["tmp"]))[1]["data"]["result"]["entryId"]
    social = load_service_module("gbp", "tools.social_post")
    c = social.cancel_social_post(_req({"entryId": entry_id}), None)
    social.cancel_social_post(_req({"entryId": entry_id}, c["approvalId"]), None)
    song = social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]
    assert song["platforms"]["gbp"]["state"] == "cancelled"


def test_mcp_server_registers_the_tool():
    server = load_service_module("gbp", "mcp_server")
    assert server.gbp_schedule_photo_post is not None


def test_photo_entry_has_no_summary_so_an_older_runner_fails_closed(env):
    """The runner before this feature reads entry["summary"] and appends the El Cuis link line.

    Without that key it raises KeyError before calling Google, so an RnR post can never go out
    with El Cuis text from a runner that was not updated.
    """
    _execute(env, _payload(env["tmp"]))
    [entry] = media_queue.list_entries(states=("pending",), business_key="rnr-electrician", platform="gbp")
    assert "summary" not in entry and entry["postText"] == SUMMARY


def _log(key, sha, state="queued"):
    social_ledger.mark("rnr-electrician", song_key=key, sha256=sha, platform="gbp", state=state,
                       scheduled_at=SLOT_Z, ref="old-entry")


def _message(r, rule):
    return next(c["message"] for c in r["ruleChecks"] if c["rule"] == rule)


def test_scheduling_the_same_job_twice_is_blocked(env):
    p = _payload(env["tmp"])
    early = env["mod"].schedule_photo_post(_req(p), None)     # approved before the first post is queued
    _execute(env, p)
    again = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(again) == {"job-not-queued"} and not again.get("approvalId")
    assert SLOT_Z in _message(again, "job-not-queued")
    with pytest.raises(AdsMcpError, match="business rules"):  # checked again at execute
        env["mod"].schedule_photo_post(_req(p, early["approvalId"]), None)
    assert len(media_queue.list_entries(states=("pending",))) == 1


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_job_whose_earlier_post_did_not_go_out_can_be_scheduled_again(env, state):
    p = _payload(env["tmp"])
    _log("job-20260425-0029", sha256_file(p["filePath"]), state)
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(r) == set() and r["approvalId"]


@pytest.mark.parametrize("state,rules", [("queued", {"job-key", "job-not-queued"}), ("failed", {"job-key"})])
def test_photo_logged_under_another_key_is_blocked(env, state, rules):
    p = _payload(env["tmp"])
    _log("job-20260101-0000", sha256_file(p["jobFiles"][1]), state)
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(r) == rules and not r.get("approvalId")
    assert "photo already logged under job-20260101-0000" in _message(r, "job-key")


@pytest.mark.parametrize("held_by", ["jobKey", "videoSha256"])
@pytest.mark.parametrize("state", ["pending", "processing"])
def test_live_queue_entry_blocks_the_job_even_if_the_log_missed_it(env, held_by, state):
    p = _payload(env["tmp"])
    held = {"jobKey": p["jobKey"]} if held_by == "jobKey" else {"videoSha256": sha256_file(p["jobFiles"][1])}
    key = media_queue.enqueue({"platform": "gbp", "businessKey": "rnr-electrician", "scheduledAt": SLOT_Z, **held})
    if state == "processing":
        media_queue.move(key, "processing")
    [entry] = media_queue.list_entries(states=(state,))
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert _failed(r) == {"job-not-queued"} and entry["id"] in _message(r, "job-not-queued")


def test_queue_entries_of_other_jobs_platforms_and_businesses_do_not_block(env):
    p = _payload(env["tmp"])
    base = {"platform": "gbp", "businessKey": "rnr-electrician", "scheduledAt": SLOT_Z, "jobKey": p["jobKey"]}
    for change in ({"jobKey": "job-20260101-0000"}, {"platform": "facebook"}, {"businessKey": "el-cuis"}):
        media_queue.enqueue({**base, **change})
    assert _failed(env["mod"].schedule_photo_post(_req(p), None)) == set()


# --- social profile ----------------------------------------------------------------------------

def test_photo_post_refused_when_gbp_is_not_listed(env, demo_profile):
    demo_profile(platforms=["facebook", "instagram"])
    with pytest.raises(AdsMcpError, match="platforms") as exc:
        env["mod"].schedule_photo_post(ToolRequest(businessKey="demo-client", payload=_payload(env["tmp"])), None)
    assert exc.value.error_code == "REQUEST_INVALID" and env["s3"].objects == {}


def test_photo_post_refused_for_a_video_client(env):
    with pytest.raises(AdsMcpError, match="does not post photo jobs"):
        env["mod"].schedule_photo_post(ToolRequest(businessKey="el-cuis", payload=_payload(env["tmp"])), None)
    assert env["s3"].objects == {}
