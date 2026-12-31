from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

import shared
from shared import media_queue, photo_jobs, scheduling, social_ledger
from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)
from tests.service_import import load_service_module

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "social_profiles" / "rnr-electrician.json"
NAMES = ("PXL_20260425_002948011.jpg", "PXL_20260425_003100000.jpg", "PXL_20260428_230509954.jpg")


@pytest.fixture
def env(fake_s3, social_profile_dir, tmp_path):
    folder = tmp_path / "Ready"
    folder.mkdir()
    photos = []
    for name in NAMES:
        photo = folder / name
        photo.write_bytes(name.encode())
        photos.append(photo)
    profile = json.loads(FIXTURE.read_text(encoding="utf-8"))
    profile["readyFolder"] = str(folder)
    (social_profile_dir / "rnr-electrician.json").write_text(json.dumps(profile), encoding="utf-8")
    return {"mod": load_service_module("social", "tools.jobs"), "folder": folder, "photos": photos}


def _req(payload=None, key="rnr-electrician"):
    return ToolRequest(businessKey=key, payload=payload or {})


def _save(env, jobs, dropped=None):
    payload = {"jobs": [{"title": t, "files": [str(f) for f in files], "jobKey": k} for t, files, k in jobs]}
    if dropped is not None:
        payload["dropped"] = [str(f) for f in dropped]
    return env["mod"].save_job_groups(_req(payload), None)


def _sha(path):
    return scheduling.sha256_file(str(path))


def _manifest(env):
    return photo_jobs.load_manifest(str(env["folder"]))


def _log(env, key, *photos):
    social_ledger.mark("rnr-electrician", song_key=key, sha256=_sha(photos[0]), platform="gbp", state="queued",
                       scheduled_at="2026-11-19T03:00:00Z", ref="r", extra_files=tuple(_sha(p) for p in photos[1:]))


def test_find_new_jobs_reads_folder(env):
    r = env["mod"].find_new_jobs(_req({"folder": str(env["folder"])}), None)
    assert r["mode"] == "read"
    assert [j["jobKey"] for j in r["data"]["jobs"]] == ["job-20260425-0029", "job-20260428-2305"]
    assert r["summary"] == "2 job(s) with 3 photo(s) and 0 video(s) to post."


def test_find_new_jobs_counts_live_queue_entries(env):
    a, b, c = env["photos"]
    media_queue.enqueue({"businessKey": "rnr-electrician", "platform": "gbp", "videoSha256": _sha(c),
                         "scheduledAt": "2026-11-17T03:00:00Z"})
    jobs = env["mod"].find_new_jobs(_req(), None)["data"]["jobs"]
    assert [j["jobKey"] for j in jobs] == ["job-20260425-0029"]


def test_find_new_jobs_rejects_video_profile(env):
    with pytest.raises(AdsMcpError, match="photo"):
        env["mod"].find_new_jobs(ToolRequest(businessKey="el-cuis", payload={"folder": str(env["folder"])}), None)


@pytest.mark.parametrize("fn", ["find_new_jobs", "save_job_groups"])
def test_unknown_business_is_request_invalid(env, fn):
    with pytest.raises(AdsMcpError, match="no social profile"):
        getattr(env["mod"], fn)(_req(key="nobody"), None)


def test_find_new_jobs_unreadable_folder(env, tmp_path):
    with pytest.raises(AdsMcpError, match="Cannot read the folder") as exc:
        env["mod"].find_new_jobs(_req({"folder": str(tmp_path / "missing")}), None)
    assert exc.value.error_code == "REQUEST_INVALID"


def test_save_groups_merges_two_auto_jobs_and_drops_a_photo(env):
    a, b, c = env["photos"]            # a,b 2026-04-25 (one auto job); c 2026-04-28
    r = env["mod"].save_job_groups(_req({"jobs": [{"title": "Panel upgrade", "files": [str(a), str(c)]}],
                                         "dropped": [str(b)]}), None)
    assert r["data"]["jobs"] == [{"jobKey": "job-20260425-0029", "title": "Panel upgrade", "photoCount": 2}]
    assert r["data"]["droppedCount"] == 1
    assert r["data"]["manifestPath"] == os.path.join(str(env["folder"]), "_jobs.json")
    assert r["mode"] == "execute" and r["executed"] is True
    jobs = env["mod"].find_new_jobs(_req({}), None)["data"]["jobs"]
    assert [(j["jobKey"], j["confirmed"], len(j["photos"])) for j in jobs] == [("job-20260425-0029", True, 2)]


def test_save_groups_keeps_key_when_regrouped(env):
    a, b, c = env["photos"]
    env["mod"].save_job_groups(_req({"jobs": [{"title": "Panel", "files": [str(a), str(b)]}]}), None)
    r = env["mod"].save_job_groups(_req({"jobs": [{"title": "Panel upgrade", "files": [str(b), str(c)]}]}), None)
    assert r["data"]["jobs"][0]["jobKey"] == "job-20260425-0029"


def test_save_groups_rejects_paths_outside_ready_folder(env, tmp_path):
    other = tmp_path / "elsewhere.jpg"; other.write_bytes(b"x")
    with pytest.raises(AdsMcpError, match="Ready folder"):
        env["mod"].save_job_groups(_req({"jobs": [{"title": "X", "files": [str(other)]}]}), None)
    with pytest.raises(AdsMcpError, match="Ready folder"):
        _save(env, [], dropped=[env["folder"] / ".." / "elsewhere.jpg"])
    assert not (env["folder"] / "_jobs.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="paths are case-insensitive on Windows only")
def test_save_groups_accepts_differently_cased_path(env):
    a = env["photos"][0]
    r = _save(env, [("Panel", [str(a).upper()], None)])
    assert r["data"]["jobs"][0]["photoCount"] == 1


@pytest.mark.parametrize("name", ["missing.jpg", "notes.txt"])
def test_save_groups_rejects_non_images(env, name):
    (env["folder"] / "notes.txt").write_bytes(b"x")
    with pytest.raises(AdsMcpError, match="image file"):
        _save(env, [("X", [env["folder"] / name], None)])


def test_save_groups_rejects_empty_job(env):
    with pytest.raises(AdsMcpError, match="files") as exc:
        _save(env, [("X", [], None)])
    assert exc.value.error_code == "REQUEST_INVALID"


def test_save_groups_rejects_photo_in_two_groups(env):
    a, b, c = env["photos"]
    with pytest.raises(AdsMcpError, match="more than one"):
        _save(env, [("X", [a, b], None), ("Y", [b], None)])
    with pytest.raises(AdsMcpError, match="more than one"):
        _save(env, [("X", [a], None)], dropped=[a])


def test_splitting_a_saved_job_gives_the_second_part_a_new_key(env):
    a, b, c = env["photos"]
    _save(env, [("Both", [a, b], None)])
    r = _save(env, [("First", [a], None), ("Second", [b], None)])
    assert [j["jobKey"] for j in r["data"]["jobs"]] == ["job-20260425-0029", "job-20260425-0031"]
    assert [j["shas"] for j in _manifest(env)["jobs"].values()] == [[_sha(a)], [_sha(b)]]


def test_new_job_advances_past_a_used_key(env):
    a, b, c = env["photos"]
    _log(env, "job-20260425-0029", c)
    r = _save(env, [("Panel", [a], None)])
    assert r["data"]["jobs"][0]["jobKey"] == "job-20260425-0030"


def test_moved_and_dropped_photos_leave_other_jobs(env):
    a, b, c = env["photos"]
    _save(env, [("One", [a], None), ("Two", [b, c], None)])
    _save(env, [("Three", [b], "job-20260101-0000")], dropped=[a])
    manifest = _manifest(env)
    assert {k: j["shas"] for k, j in manifest["jobs"].items()} == {
        "job-20260425-0031": [_sha(c)], "job-20260101-0000": [_sha(b)]}
    assert manifest["dropped"] == [_sha(a)]
    _save(env, [("Back", [a], None)])
    assert _manifest(env)["dropped"] == []


def test_save_groups_refuses_photo_scheduled_under_another_key(env):
    a, b, c = env["photos"]
    _log(env, "job-20260101-0000", a)
    with pytest.raises(AdsMcpError, match="already scheduled as job-20260101-0000") as exc:
        _save(env, [("Panel", [a, b], None)])
    assert exc.value.error_code == "REQUEST_INVALID"
    assert not (env["folder"] / "_jobs.json").exists()
    r = _save(env, [("Panel", [a, b], "job-20260101-0000")])
    assert r["data"]["jobs"][0]["jobKey"] == "job-20260101-0000"


def test_save_groups_reuses_derived_key_of_its_own_log_record(env):
    a, b, c = env["photos"]
    _log(env, "job-20260425-0029", a)
    r = _save(env, [("Panel", [a, b], None)])
    assert r["data"]["jobs"][0]["jobKey"] == "job-20260425-0029"


def test_save_groups_writes_nothing_to_s3(env, fake_s3):
    _save(env, [("Panel", [env["photos"][0]], None)])
    assert fake_s3.puts == []


def test_save_groups_refuses_merging_two_scheduled_jobs(env):
    a, b, c = env["photos"]
    _log(env, "job-20260101-0000", a)
    _log(env, "job-20260102-0000", c)
    _save(env, [("One", [a], "job-20260101-0000")])
    before = _manifest(env)
    with pytest.raises(AdsMcpError, match="already scheduled as job-20260102-0000"):
        _save(env, [("Merged", [a, c], None)])
    assert _manifest(env) == before


def test_save_groups_rejects_photo_in_a_subfolder(env):
    sub = env["folder"] / "old"
    sub.mkdir()
    photo = sub / "nested.jpg"
    photo.write_bytes(b"nested")
    with pytest.raises(AdsMcpError, match="Ready folder"):
        _save(env, [("X", [photo], None)])
    assert not (env["folder"] / "_jobs.json").exists()


@pytest.mark.parametrize("key", ["panel", "job-2026-0425", "job-20260425-0029x", "job-20260425-0029\n"])
def test_save_groups_rejects_badly_formed_job_key(env, key):
    with pytest.raises(AdsMcpError, match="jobKey") as exc:
        _save(env, [("X", [env["photos"][0]], key)])
    assert exc.value.error_code == "REQUEST_INVALID"


def test_save_groups_rejects_key_of_an_unrelated_manifest_job(env):
    a, b, c = env["photos"]
    _save(env, [("One", [a], "job-20260101-0000")])
    before = _manifest(env)
    with pytest.raises(AdsMcpError, match="job-20260101-0000 belongs to another job"):
        _save(env, [("Two", [c], "job-20260101-0000")])
    assert _manifest(env) == before


def test_save_groups_rejects_key_of_an_unrelated_log_record(env):
    a, b, c = env["photos"]
    _log(env, "job-20260101-0000", a)
    with pytest.raises(AdsMcpError, match="job-20260101-0000 belongs to another job"):
        _save(env, [("Two", [c], "job-20260101-0000")])
    assert not (env["folder"] / "_jobs.json").exists()


def test_save_groups_merge_keeps_the_key_already_in_the_log(env):
    a, b, c = env["photos"]
    _save(env, [("One", [a], None), ("Two", [c], None)])      # job-20260425-0029 and job-20260428-2305
    _log(env, "job-20260428-2305", c)
    r = _save(env, [("Merged", [a, c], None)])
    assert [j["jobKey"] for j in r["data"]["jobs"]] == ["job-20260428-2305"]
    assert list(_manifest(env)["jobs"]) == ["job-20260428-2305"]


def test_save_groups_rejects_the_same_job_key_twice(env):
    a, b, c = env["photos"]
    with pytest.raises(AdsMcpError, match="job-20260101-0000 is used by more than one job") as exc:
        _save(env, [("One", [a], "job-20260101-0000"), ("Two", [c], "job-20260101-0000")])
    assert exc.value.error_code == "REQUEST_INVALID"
    assert not (env["folder"] / "_jobs.json").exists()


def test_previews_are_small_copies_and_a_corrupt_photo_is_reported(env, monkeypatch, tmp_path):
    image = pytest.importorskip("PIL.Image")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    image.new("RGB", (2000, 1000), "red").save(env["photos"][0])   # the other two are not images
    r = env["mod"].find_new_jobs(_req({"previews": True}), None)
    first, second, third = [p for j in r["data"]["jobs"] for p in j["photos"]]
    assert Path(first["preview"]).parent == tmp_path / "localappdata" / "ads-mcp" / "photos" / "previews"
    with image.open(first["preview"]) as preview:
        assert preview.size == (768, 384)
    assert "previewError" not in first
    for bad in (second, third):
        assert bad["preview"] is None and "Could not prepare photo" in bad["previewError"]


def _without_pillow(monkeypatch):
    monkeypatch.delattr(shared, "photo_prepare", raising=False)
    monkeypatch.delitem(sys.modules, "shared.photo_prepare", raising=False)
    monkeypatch.setitem(sys.modules, "PIL", None)


def test_scan_without_previews_does_not_need_pillow(env, monkeypatch):
    _without_pillow(monkeypatch)
    r = env["mod"].find_new_jobs(_req(), None)
    photos = [p for j in r["data"]["jobs"] for p in j["photos"]]
    assert len(photos) == 3 and not any({"preview", "previewError"} & p.keys() for p in photos)
    assert "shared.photo_prepare" not in sys.modules


def test_previews_without_pillow_are_reported_not_a_crash(env, monkeypatch):
    _without_pillow(monkeypatch)
    r = env["mod"].find_new_jobs(_req({"previews": True}), None)
    photos = [p for j in r["data"]["jobs"] for p in j["photos"]]
    assert len(photos) == 3 and all(p["preview"] is None and p["previewError"] for p in photos)


def test_mcp_tool_passes_previews_through(env):
    server = load_service_module("social", "mcp_server")
    tool = getattr(server.social_find_new_jobs, "fn", server.social_find_new_jobs)
    assert "preview" not in tool("rnr-electrician")["data"]["jobs"][0]["photos"][0]
    assert "preview" in tool("rnr-electrician", previews=True)["data"]["jobs"][0]["photos"][0]


# --- a client with photo jobs and videos -------------------------------------------------------

def test_find_new_jobs_accepts_a_client_with_both_media(env, demo_profile):
    demo_profile(readyFolder=str(env["folder"]))
    assert len(env["mod"].find_new_jobs(_req(key="demo-client"), None)["data"]["jobs"]) == 2


def test_a_video_can_be_dropped_and_the_summary_counts_videos(env, demo_profile):
    demo_profile(readyFolder=str(env["folder"]))
    clip = env["folder"] / "PXL_20260425_004000000.mp4"; clip.write_bytes(b"v")
    r = env["mod"].find_new_jobs(_req(key="demo-client"), None)
    assert "1 video(s)" in r["summary"] and len(r["data"]["videos"]) == 1
    env["mod"].save_job_groups(_req({"jobs": [], "dropped": [str(clip)]}, key="demo-client"), None)
    assert env["mod"].find_new_jobs(_req(key="demo-client"), None)["data"]["videos"] == []


def test_a_video_cannot_be_part_of_a_job(env):
    clip = env["folder"] / "PXL_20260425_004000000.mov"; clip.write_bytes(b"v")
    with pytest.raises(AdsMcpError, match="image file"):
        _save(env, [("X", [clip], None)])
    assert not (env["folder"] / "_jobs.json").exists()


def test_dropped_still_refuses_other_files(env):
    notes = env["folder"] / "notes.txt"; notes.write_bytes(b"x")
    with pytest.raises(AdsMcpError, match="image or video file"):
        _save(env, [], dropped=[notes])
