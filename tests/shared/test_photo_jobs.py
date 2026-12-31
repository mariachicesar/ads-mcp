from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

from shared import photo_jobs, scheduling

PROFILE = {"platforms": ["gbp"], "baselineCutoff": "2000-01-01T00:00:00Z", "jobGapMinutes": 120,
           "readyFolder": "unused"}
EMPTY = {"songs": {}}


def _photo(folder, name, *, mtime=None, data=None):
    path = folder / name
    path.write_bytes(data if data is not None else name.encode())
    if mtime:
        os.utime(path, (mtime.timestamp(), mtime.timestamp()))
    return path


def _sha(path):
    return scheduling.sha256_file(str(path))


def test_capture_time_from_pixel_name(tmp_path):
    p = _photo(tmp_path, "PXL_20260425_002948011.MP.jpg")
    when, source = photo_jobs.capture_time(str(p))
    assert (when, source) == (datetime(2026, 4, 25, 0, 29, 48, tzinfo=timezone.utc), "name")


def test_capture_time_from_exif_is_los_angeles_time(tmp_path):
    image = pytest.importorskip("PIL.Image")
    exif = image.Exif()
    exif[0x8769] = {36867: "2026:04:24 17:29:48"}
    p = tmp_path / "panel.jpg"
    image.new("RGB", (2, 2)).save(p, exif=exif)
    assert photo_jobs.capture_time(str(p)) == (datetime(2026, 4, 25, 0, 29, 48, tzinfo=timezone.utc), "exif")


def test_capture_time_falls_back_to_mtime(tmp_path):                      # Review Focus 1
    p = _photo(tmp_path, "solar-lift.jpg", mtime=datetime(2025, 11, 26, 20, 0, tzinfo=timezone.utc))
    when, source = photo_jobs.capture_time(str(p))
    assert source == "mtime" and when == datetime(2025, 11, 26, 20, 0, tzinfo=timezone.utc)


def test_groups_by_gap_and_keys_by_earliest(tmp_path):
    for name in ("PXL_20260425_002948011.jpg", "PXL_20260425_012150442.jpg", "PXL_20260428_230509954.jpg"):
        _photo(tmp_path, name)
    r = photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))
    assert [(j["jobKey"], len(j["photos"]), j["confirmed"]) for j in r["jobs"]] == [
        ("job-20260425-0029", 2, False), ("job-20260428-2305", 1, False)]
    assert r["jobs"][0]["missingPlatforms"] == ["gbp"]


def test_ignores_other_files_and_reports_videos(tmp_path):                # Review Focus 2
    _photo(tmp_path, "PXL_20260425_002948011.jpg")
    (tmp_path / "clip.mp4").write_bytes(b"v"); (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "sub").mkdir(); _photo(tmp_path / "sub", "PXL_20260101_000000000.jpg")
    r = photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))
    assert len(r["jobs"]) == 1 and len(r["jobs"][0]["photos"]) == 1
    assert r["skipped"] == [{"file": str(tmp_path / "clip.mp4"),
                             "reason": "videos are not part of the photo flow yet"}]


def test_duplicate_content_counts_once(tmp_path):                         # Review Focus 3
    _photo(tmp_path, "PXL_20260425_002948011.jpg", data=b"same")
    _photo(tmp_path, "PXL_20260425_002948011 (1).jpg", data=b"same")
    r = photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))
    assert len(r["jobs"][0]["photos"]) == 1


def test_manifest_job_wins_and_dropped_is_hidden(tmp_path):
    a = _photo(tmp_path, "PXL_20260425_002948011.jpg"); b = _photo(tmp_path, "PXL_20260601_000000000.jpg")
    c = _photo(tmp_path, "PXL_20260425_003000000.jpg")
    photo_jobs.save_manifest(str(tmp_path), {
        "jobs": {"job-20260425-0029": {"title": "Panel upgrade", "shas": [_sha(a), _sha(b)]}},
        "dropped": [_sha(c)]})
    r = photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))
    assert [(j["jobKey"], j["title"], j["confirmed"], len(j["photos"])) for j in r["jobs"]] == [
        ("job-20260425-0029", "Panel upgrade", True, 2)]


def test_manifest_job_with_no_photos_left_is_omitted(tmp_path):           # Review Focus 5
    photo_jobs.save_manifest(str(tmp_path), {"jobs": {"job-20260101-0000": {"title": "Gone", "shas": ["ab"]}},
                                             "dropped": []})
    assert photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))["jobs"] == []


def test_logged_photo_belongs_to_its_record(tmp_path):
    a = _photo(tmp_path, "PXL_20260601_000000000.jpg")
    ledger = {"songs": {"job-20260425-0029": {"files": [_sha(a)], "platforms": {}}}}
    r = photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))
    assert [(j["jobKey"], j["title"], j["confirmed"]) for j in r["jobs"]] == [("job-20260425-0029", None, True)]


def test_queued_job_is_not_offered_again(tmp_path):
    a = _photo(tmp_path, "PXL_20260425_002948011.jpg")
    ledger = {"songs": {"job-20260425-0029": {"files": [_sha(a)], "platforms": {
        "gbp": {"state": "queued", "scheduledAt": "2027-01-02T18:00:00Z", "sha256": _sha(a), "ref": "e1",
                "updatedAt": "2026-12-28T00:00:00Z"}}}}}
    assert photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))["jobs"] == []
    ledger["songs"]["job-20260425-0029"]["platforms"]["gbp"]["state"] = "failed"
    assert photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))["jobs"][0]["missingPlatforms"] == ["gbp"]


def test_pending_queue_entry_counts_as_queued(tmp_path):
    a = _photo(tmp_path, "PXL_20260425_002948011.jpg")
    entries = [{"platform": "gbp", "jobKey": "job-20260425-0029", "videoSha256": _sha(a)}]
    assert photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path), queue_entries=entries)["jobs"] == []


def test_photos_before_cutoff_are_baseline(tmp_path):
    _photo(tmp_path, "PXL_20240101_000000000.jpg")
    r = photo_jobs.find_new_jobs({**PROFILE, "baselineCutoff": "2025-01-01T00:00:00Z"}, EMPTY, folder=str(tmp_path))
    assert r["jobs"] == [] and r["baselineCount"] == 1


@pytest.mark.parametrize("taken_by", ["manifest", "queued record"])
def test_loose_photo_never_joins_a_job_with_the_same_minute(tmp_path, taken_by):
    a = _photo(tmp_path, "PXL_20260425_002900000.jpg"); _photo(tmp_path, "PXL_20260425_002948011.jpg")
    ledger = EMPTY
    if taken_by == "manifest":
        photo_jobs.save_manifest(str(tmp_path), {
            "jobs": {"job-20260425-0029": {"title": "Panel upgrade", "shas": [_sha(a)]}}, "dropped": []})
    else:
        ledger = {"songs": {"job-20260425-0029": {"files": [_sha(a)], "platforms": {"gbp": {"state": "queued"}}}}}
    jobs = photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))["jobs"]
    new = jobs[-1]
    assert (new["jobKey"], new["title"], new["confirmed"], len(new["photos"])) == ("job-20260425-0030", None, False, 1)
    assert len(jobs) == (2 if taken_by == "manifest" else 1)


def test_interrupted_manifest_write_keeps_the_old_manifest(tmp_path, monkeypatch):
    folder = tmp_path / "ready"  # tmp_path itself also holds conftest's files
    folder.mkdir()
    old = {"jobs": {}, "dropped": ["ab"]}
    photo_jobs.save_manifest(str(folder), old)

    def fail(obj, fh, **kwargs):
        fh.write("{")
        raise OSError("disk full")

    monkeypatch.setattr(photo_jobs.json, "dump", fail)
    with pytest.raises(OSError):
        photo_jobs.save_manifest(str(folder), {"jobs": {}, "dropped": []})
    monkeypatch.undo()
    assert photo_jobs.load_manifest(str(folder)) == old
    assert os.listdir(folder) == [photo_jobs.MANIFEST_NAME]


def test_photo_queued_under_another_key_hides_the_manifest_job(tmp_path):
    a = _photo(tmp_path, "PXL_20260425_002948011.jpg"); b = _photo(tmp_path, "PXL_20260425_003000000.jpg")
    photo_jobs.save_manifest(str(tmp_path), {
        "jobs": {"job-20260425-0029": {"title": "Panel upgrade", "shas": [_sha(a), _sha(b)]}}, "dropped": []})
    ledger = {"songs": {"job-20260101-0000": {"files": [_sha(b)], "platforms": {"gbp": {"state": "queued"}}}}}
    assert photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))["jobs"] == []
    ledger["songs"]["job-20260101-0000"]["platforms"]["gbp"]["state"] = "cancelled"
    [job] = photo_jobs.find_new_jobs(PROFILE, ledger, folder=str(tmp_path))["jobs"]
    assert job["jobKey"] == "job-20260425-0029" and job["missingPlatforms"] == ["gbp"]


@pytest.mark.parametrize("ext", [".heic", ".heif", ".webp", ".jfif", ".tif", ".tiff", ".bmp", ".GIF"])
def test_unsupported_image_types_are_reported(tmp_path, ext):
    photo = _photo(tmp_path, "PXL_20260425_002948011" + ext)
    r = photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))
    assert r["jobs"] == []
    assert r["skipped"] == [{"file": str(photo), "reason": "image type not supported; export as JPG or PNG"}]


# --- videos, and platforms switched on later ---------------------------------------------------

BOTH = {**PROFILE, "platforms": ["gbp", "facebook", "instagram"], "media": ["photo-jobs", "videos"],
        "videoPlatforms": ["facebook", "instagram"]}


def _video(folder, name, data=b"v"):
    path = folder / name
    path.write_bytes(data)
    return path


def test_videos_are_items_for_a_client_that_posts_videos(tmp_path):
    _photo(tmp_path, "PXL_20260425_002948011.jpg")
    _video(tmp_path, "PXL_20260425_004000000.mp4", b"v1"); _video(tmp_path, "PXL_20260601_120000000.mov", b"v2")
    r = photo_jobs.find_new_jobs(BOTH, EMPTY, folder=str(tmp_path))
    assert [(v["videoKey"], v["missingPlatforms"], v["nearJobKey"], v["instagramTooLarge"]) for v in r["videos"]] == [
        ("video-20260425-0040", ["facebook", "instagram"], "job-20260425-0029", False),
        ("video-20260601-1200", ["facebook", "instagram"], None, False)]
    assert r["skipped"] == [] and r["jobs"][0]["missingPlatforms"] == ["gbp", "facebook", "instagram"]
    assert photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))["videos"] == []     # photo-only profile


def test_video_item_fields_and_identical_copies_count_once(tmp_path, monkeypatch):
    first = _video(tmp_path, "PXL_20260425_004000000.mp4", b"four")
    _video(tmp_path, "PXL_20260425_004000000 (1).mp4", b"four")
    (tmp_path / "sub").mkdir(); _video(tmp_path / "sub", "PXL_20260425_005000000.mp4", b"nested")
    monkeypatch.setattr(photo_jobs, "INSTAGRAM_MAX_BYTES", 3)
    [video] = photo_jobs.find_new_jobs(BOTH, EMPTY, folder=str(tmp_path))["videos"]
    assert video == {
        "videoKey": "video-20260425-0040", "file": str(tmp_path / "PXL_20260425_004000000 (1).mp4"),
        "sha256": _sha(first), "capturedAt": "2026-04-25T00:40:00+00:00", "captureSource": "name", "bytes": 4,
        "missingPlatforms": ["facebook", "instagram"], "instagramTooLarge": True, "nearJobKey": None}


@pytest.mark.parametrize("video, near", [
    ("PXL_20260425_015000000.mp4", "job-20260425-0300"),   # 110 min after the first job, 70 before the second
    ("PXL_20260425_010000000.mp4", "job-20260425-0000"),
    ("PXL_20260425_050000000.mp4", "job-20260425-0300"),   # exactly jobGapMinutes away
    ("PXL_20260425_050100000.mp4", None),
])
def test_near_job_is_the_closest_within_the_gap(tmp_path, video, near):
    _photo(tmp_path, "PXL_20260425_000000000.jpg"); _photo(tmp_path, "PXL_20260425_030000000.jpg")
    _video(tmp_path, video)
    assert photo_jobs.find_new_jobs(BOTH, EMPTY, folder=str(tmp_path))["videos"][0]["nearJobKey"] == near


def test_queued_video_platforms_are_not_offered_again(tmp_path):
    sha = _sha(_video(tmp_path, "PXL_20260425_004000000.mp4"))
    ledger = {"songs": {"video-20260425-0041": {"files": [sha], "platforms": {
        "facebook": {"state": "queued", "scheduledAt": "2027-01-02T18:00:00Z", "sha256": sha, "ref": "v1",
                     "updatedAt": "2026-12-28T00:00:00Z"}}}}}
    [video] = photo_jobs.find_new_jobs(BOTH, ledger, folder=str(tmp_path))["videos"]
    assert (video["videoKey"], video["missingPlatforms"]) == ("video-20260425-0041", ["instagram"])   # logged key wins
    entries = [{"platform": "instagram", "videoSha256": sha}]
    assert photo_jobs.find_new_jobs(BOTH, ledger, folder=str(tmp_path), queue_entries=entries)["videos"] == []


def test_two_videos_in_one_minute_get_their_own_keys(tmp_path):
    _video(tmp_path, "PXL_20260425_004000000.mp4", b"v1"); _video(tmp_path, "PXL_20260425_004030000.mp4", b"v2")
    keys = [v["videoKey"] for v in photo_jobs.find_new_jobs(BOTH, EMPTY, folder=str(tmp_path))["videos"]]
    assert keys == ["video-20260425-0040", "video-20260425-0041"]


def test_new_video_never_takes_the_key_of_a_logged_one(tmp_path):
    _video(tmp_path, "PXL_20260425_004000000.mp4")
    ledger = {"songs": {"video-20260425-0040": {"files": ["another"], "platforms": {}}}}
    [video] = photo_jobs.find_new_jobs(BOTH, ledger, folder=str(tmp_path))["videos"]
    assert video["videoKey"] == "video-20260425-0041"


def test_platform_start_snapshot_hides_earlier_jobs_and_videos(tmp_path):
    _photo(tmp_path, "PXL_20260425_002948011.jpg"); _video(tmp_path, "PXL_20260425_004000000.mp4")
    profile = {**BOTH, "platformStarts": {"facebook": {"at": "2026-12-28T00:00:00Z",
                                                       "excludeSongs": ["job-20260425-0029", "video-20260425-0040"]}}}
    r = photo_jobs.find_new_jobs(profile, EMPTY, folder=str(tmp_path))
    assert r["jobs"][0]["missingPlatforms"] == ["gbp", "instagram"] and r["videos"][0]["missingPlatforms"] == ["instagram"]


def test_dropped_or_baseline_video_is_hidden(tmp_path):
    sha = _sha(_video(tmp_path, "PXL_20260425_004000000.mp4")); _video(tmp_path, "PXL_20240101_000000000.mp4", b"old")
    photo_jobs.save_manifest(str(tmp_path), {"jobs": {}, "dropped": [sha]})
    r = photo_jobs.find_new_jobs({**BOTH, "baselineCutoff": "2025-01-01T00:00:00Z"}, EMPTY, folder=str(tmp_path))
    assert r["videos"] == [] and r["baselineCount"] == 1


def test_video_is_offered_only_where_the_tools_accept_it(tmp_path):
    _video(tmp_path, "PXL_20260425_004000000.mp4")
    profile = {k: v for k, v in BOTH.items() if k != "videoPlatforms"}
    [video] = photo_jobs.find_new_jobs(profile, EMPTY, folder=str(tmp_path))["videos"]
    assert video["missingPlatforms"] == ["facebook", "instagram"]
    gbp_only = {**profile, "platforms": ["gbp"]}
    assert photo_jobs.find_new_jobs(gbp_only, EMPTY, folder=str(tmp_path))["videos"] == []
