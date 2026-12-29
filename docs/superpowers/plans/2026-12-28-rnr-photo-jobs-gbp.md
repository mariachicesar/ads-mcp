# RnR Photo Job Posts (Plan 1: groundwork + Google Business Profile) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Group the photos in RnR's Ready folder into jobs and schedule one Google Business Profile post per job, through the same dry run, approval, queue and runner that El Cuis uses.

**Architecture:** A new job scan (`shared/photo_jobs.py`) sits beside the video scan and returns jobs instead of videos. A new GBP write tool prepares the cover photo (Pillow), stores it in S3 and enqueues a `gbp` entry that the existing EC2 runner publishes; the runner reads the link line, language and business name from the entry and falls back to today's El Cuis behaviour when they are absent. A separate skill drives the flow for RnR.

**Tech Stack:** Python 3.12, FastMCP, boto3 (S3), Pillow, pytest. Run tests with `.venv/Scripts/python.exe -m pytest`.

**Spec:** `docs/superpowers/specs/2026-12-28-rnr-photo-job-posting-design.md`

**Out of this plan (Plan 2, written when Meta is linked for RnR):** the Instagram carousel and Facebook multi-photo publishers, adding `facebook` and `instagram` to the RnR profile (with no `excludeSongs` snapshot, so earlier jobs are offered to them in new slots), and Instagram aspect fitting in the skill.

## Global Constraints

- El Cuis must not change: `social/profiles/el-cuis.json`, `.claude/skills/schedule-social/SKILL.md`, `shared/social_scan.py` and every existing test stay as they are and stay green. The full suite runs at the end of every task.
- RnR phone is `818-430-4020`. `626-922-0091` (El Cuis) must never appear in RnR content or fixtures.
- RnR `serviceCities` is exactly `["Los Angeles", "San Fernando Valley"]`. The ten post-move cities (Pasadena, Glendale, Burbank, Silver Lake, Koreatown, Culver City, West Hollywood, Downtown LA, San Marino, North Hollywood) go in `blockedCities`.
- GBP post text carries no phone number and at most 1,500 characters including the link line.
- Every write tool: no `approval_id` = dry run; with it = execute (`shared/scheduling.write_flow`). Rule failures are blocking.
- Prepared photos carry no metadata (no EXIF, no GPS).
- No credentials in code. No Google Ads or Meta Ads writes anywhere.
- Commit after each task on a feature branch `feat/rnr-photo-jobs` (create it from `main` before Task 1). Do not commit `clients/rnr-electrician.json`; that pending edit is the user's.

## Review Focus

1. A photo with a non-camera name and no EXIF data: the scan uses the file's modified time and does not crash. (Task 2)
2. The Ready folder also holds videos, subfolders, `_jobs.json` and other files: videos are listed as skipped with a reason, the rest are ignored. (Task 2)
3. The same photo copied under two names (same content hash): it appears once in its job. (Task 2)
4. A photo that is a PNG with transparency, or a corrupt file: the first becomes a plain RGB JPEG; the second gives a blocking `gbp-photo` rule check, not a traceback. (Tasks 3 and 5)
5. A confirmed job in `_jobs.json` whose photos were all deleted from the folder: the job is left out, no crash. (Task 2)

---

### Task 1: RnR profile, Saturday-only weekend slots

**Files:**
- Create: `social/profiles/rnr-electrician.json`
- Create: `tests/fixtures/social_profiles/rnr-electrician.json` (same content)
- Modify: `shared/social_slots.py` (`open_slots`)
- Test: `tests/shared/test_social_slots.py`

**Interfaces:**
- Produces: profile keys used later: `displayName`, `media` (`"photo-jobs"`), `jobGapMinutes`, `gbpLanguage`, `blockedCities`, `slots.weekendDays`.

- [ ] **Step 1: Write the failing test** in `tests/shared/test_social_slots.py`

```python
def test_weekend_days_limits_weekend_slots():
    profile = {"slots": {"weekdayDays": ["Mon", "Wed", "Fri"], "weekdayWindow": ["17:00", "20:00"],
                         "weekdayDefault": "18:00", "weekend": ["10:00"], "weekendDays": ["Sat"],
                         "horizonDays": 14, "minLeadMinutes": 60}}
    now = datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc)  # Monday 08:00 PST
    slots = open_slots(profile, now=now, taken=[])
    days = [s.astimezone(SCHEDULE_TZ).strftime("%a %H:%M") for s in slots]
    assert "Sun 10:00" not in days and "Sat 10:00" in days and "Mon 18:00" in days
    assert len(slots) == 8  # Mon Wed Fri Sat, two weeks


def test_weekend_days_rejects_weekday_name():
    profile = {"slots": {"weekdayDefault": "18:00", "weekdayWindow": ["17:00", "20:00"], "weekend": ["10:00"],
                         "weekendDays": ["Fri"], "horizonDays": 7, "minLeadMinutes": 60}}
    with pytest.raises(ValueError, match="weekendDays"):
        open_slots(profile, now=datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc), taken=[])
```

- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/shared/test_social_slots.py -v`. Expected: the two new tests FAIL (Sunday slot present; no ValueError).

- [ ] **Step 3: Implement.** In `open_slots`, read `cfg.get("weekendDays", ["Sat", "Sun"])`; names must be `Sat`/`Sun` (else `ValueError("weekendDays ... must use Sat or Sun.")`); a weekend day not listed gets no slots. Profiles without the key behave exactly as today.

- [ ] **Step 4: Write both profile files** with this content:

```json
{
  "businessKey": "rnr-electrician",
  "displayName": "RnR Electrician",
  "websiteDomain": "rnrelectrician.com",
  "serviceCities": ["Los Angeles", "San Fernando Valley"],
  "blockedCities": ["Pasadena", "Glendale", "Burbank", "Silver Lake", "Koreatown", "Culver City",
                    "West Hollywood", "Downtown LA", "San Marino", "North Hollywood"],
  "readyFolder": "C:\\Users\\cesar\\Desktop\\RnR\\Ready",
  "baselineCutoff": "2000-01-01T00:00:00Z",
  "phone": "818-430-4020",
  "hookMaxChars": 150,
  "alwaysHashtags": ["#electrician", "#losangeleselectrician", "#rnrelectrician"],
  "media": "photo-jobs",
  "jobGapMinutes": 120,
  "gbpLanguage": "en",
  "slots": {
    "weekdayDays": ["Mon", "Wed", "Fri"],
    "weekdayWindow": ["17:00", "20:00"],
    "weekdayDefault": "18:00",
    "weekend": ["10:00"],
    "weekendDays": ["Sat"],
    "horizonDays": 28,
    "minLeadMinutes": 60
  },
  "platforms": ["gbp"]
}
```

- [ ] **Step 5: Run** `.venv/Scripts/python.exe -m pytest -q`. Expected: all pass, including `tests/shared/test_live_social_profiles.py[rnr-electrician]`.

- [ ] **Step 6: Commit** `feat(social): RnR Electrician profile and Saturday-only weekend slots`

---

### Task 2: Job scan

**Files:**
- Create: `shared/photo_jobs.py`
- Test: `tests/shared/test_photo_jobs.py`

**Interfaces:**
- Produces:
  - `IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")`, `MANIFEST_NAME = "_jobs.json"`
  - `capture_time(path: str) -> tuple[datetime, str]`: aware UTC time and its source, one of `"name"`, `"exif"`, `"mtime"`. `PXL_YYYYMMDD_HHMMSS...` names are UTC. EXIF `DateTimeOriginal` is read with Pillow and treated as America/Los_Angeles. Any EXIF read error falls through to `mtime`.
  - `job_key(earliest: datetime) -> str`: `"job-YYYYMMDD-HHMM"` in UTC.
  - `load_manifest(folder: str) -> dict` returning `{"jobs": {}, "dropped": []}` when the file is missing; `save_manifest(folder: str, manifest: dict) -> str` (path written).
  - `find_new_jobs(profile: dict, ledger: dict, *, folder: str | None = None, queue_entries: list[dict] | tuple = ()) -> dict` returning `{"jobs": [...], "skipped": [...], "baselineCount": int}`. Each job: `{"jobKey": str, "title": str | None, "confirmed": bool, "photos": [{"file": str, "sha256": str, "capturedAt": iso str, "captureSource": str, "bytes": int}], "missingPlatforms": [str]}`, photos oldest first, jobs oldest first.
- Manifest shape: `{"jobs": {"<jobKey>": {"title": str, "shas": [str]}}, "dropped": [sha]}`.

Grouping rules, in this order:
1. Only top-level files with an image extension. `.mp4`/`.mov` go to `skipped` with reason `"videos are not part of the photo flow yet"`. Everything else is ignored.
2. Two files with the same sha count once (first name, sorted).
3. A sha in `manifest["dropped"]` is left out silently.
4. A sha listed in a manifest job belongs to that job (`confirmed: true`, title from the manifest).
5. Else a sha found in a posting-log record's `files` belongs to that record's key (`confirmed: true`, `title: None`).
6. The rest, with capture time on or after `baselineCutoff` (earlier ones only add to `baselineCount`), are sorted by capture time and split wherever the gap to the previous photo exceeds `profile.get("jobGapMinutes", 120)` minutes. Key = `job_key` of the group's earliest photo, `confirmed: false`.
7. `missingPlatforms` = profile platforms minus those `queued` for that key in the posting log, minus platforms of queue entries whose `jobKey` equals the key or whose `videoSha256` is one of the job's shas. Jobs with nothing missing, or no photos left in the folder, are left out.

- [ ] **Step 1: Write the failing tests.** Helper: `_photo(folder, name, *, mtime=None, data=None)` writes distinct bytes and sets mtime with `os.utime`. `PROFILE = {"platforms": ["gbp"], "baselineCutoff": "2000-01-01T00:00:00Z", "jobGapMinutes": 120, "readyFolder": "unused"}`; `EMPTY = {"songs": {}}`; `_sha(path)` is `scheduling.sha256_file(str(path))`.

```python
def test_capture_time_from_pixel_name(tmp_path):
    p = _photo(tmp_path, "PXL_20260425_002948011.MP.jpg")
    when, source = photo_jobs.capture_time(str(p))
    assert (when, source) == (datetime(2026, 4, 25, 0, 29, 48, tzinfo=timezone.utc), "name")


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
```

- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/shared/test_photo_jobs.py -v`. Expected: FAIL, `No module named 'shared.photo_jobs'`.
- [ ] **Step 3: Implement `shared/photo_jobs.py`** to the interface and rules above. Hash with `shared.scheduling.sha256_file`. Import Pillow lazily inside the EXIF read so the module imports without it.
- [ ] **Step 4: Run** the file's tests, then `.venv/Scripts/python.exe -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): group Ready-folder photos into jobs`

---

### Task 3: Photo preparation

**Files:**
- Create: `shared/photo_prepare.py`
- Modify: `servers/social/requirements.txt` (add `Pillow>=10.0.0`; `servers/gbp/requirements.txt` already has it)
- Test: `tests/shared/test_photo_prepare.py`

**Interfaces:**
- Produces:
  - `class PhotoError(Exception)`
  - `prepare_photo(src: str, out_dir: str, *, max_edge: int = 2048, fit_ratio: tuple[float, float] | None = None) -> dict` returning `{"path": str, "sha256": str, "width": int, "height": int, "bytes": int, "padded": bool}`. Output file name `<sha256 of src>-<max_edge>[-fit].jpg`; an existing output is reused. Steps: open, apply EXIF orientation (`ImageOps.exif_transpose`), flatten transparency onto white and convert to RGB, shrink so the long edge is at most `max_edge` (never enlarge), and if `fit_ratio=(min_w_over_h, max_w_over_h)` is given and the ratio is outside it, pad with white to the nearest bound. Save as JPEG quality 88 with no EXIF. Any Pillow failure raises `PhotoError` with the file name in the message.
  - `default_cache_dir() -> str`: `%LOCALAPPDATA%/ads-mcp/photos` (temp dir fallback, same pattern as `servers/gbp/tools/social_post._frames_dir`).

- [ ] **Step 1: Install Pillow in the venv:** `.venv/Scripts/python.exe -m pip install "Pillow>=10.0.0"`. Expected: installs.
- [ ] **Step 2: Write the failing tests** (build inputs with Pillow in the tests):

```python
def test_strips_metadata_and_rotates(tmp_path):
    src = tmp_path / "in.jpg"
    exif = Image.Exif(); exif[0x0112] = 6; exif[0x010F] = "Google"          # orientation 6, Make
    Image.new("RGB", (400, 300), "red").save(src, exif=exif)
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "out"))
    with Image.open(out["path"]) as img:
        assert img.size == (300, 400) and len(img.getexif()) == 0 and img.format == "JPEG"
    assert (out["width"], out["height"], out["padded"]) == (300, 400, False)
    assert out["sha256"] == hashlib.sha256(Path(out["path"]).read_bytes()).hexdigest()


def test_shrinks_long_edge_never_enlarges(tmp_path):
    big, small = tmp_path / "big.jpg", tmp_path / "small.jpg"
    Image.new("RGB", (4000, 3000)).save(big); Image.new("RGB", (800, 600)).save(small)
    assert photo_prepare.prepare_photo(str(big), str(tmp_path / "o"))["width"] == 2048
    assert photo_prepare.prepare_photo(str(small), str(tmp_path / "o"))["width"] == 800


def test_png_with_transparency_becomes_rgb_jpeg(tmp_path):                 # Review Focus 4
    src = tmp_path / "logo.png"; Image.new("RGBA", (300, 300), (0, 0, 0, 0)).save(src)
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "o"))
    with Image.open(out["path"]) as img:
        assert img.mode == "RGB" and img.getpixel((0, 0)) == (255, 255, 255)


def test_fit_ratio_pads_tall_photo(tmp_path):
    src = tmp_path / "tall.jpg"; Image.new("RGB", (750, 1000), "blue").save(src)   # 0.75
    out = photo_prepare.prepare_photo(str(src), str(tmp_path / "o"), fit_ratio=(0.8, 1.91))
    assert out["padded"] and (out["width"], out["height"]) == (800, 1000)


def test_corrupt_file_raises_photo_error(tmp_path):                        # Review Focus 4
    src = tmp_path / "bad.jpg"; src.write_bytes(b"not an image")
    with pytest.raises(photo_prepare.PhotoError, match="bad.jpg"):
        photo_prepare.prepare_photo(str(src), str(tmp_path / "o"))
```

- [ ] **Step 3: Run** `.venv/Scripts/python.exe -m pytest tests/shared/test_photo_prepare.py -v`. Expected: FAIL, module missing.
- [ ] **Step 4: Implement `shared/photo_prepare.py`.**
- [ ] **Step 5: Run** the file's tests, then the full suite. Expected: all pass.
- [ ] **Step 6: Commit** `feat(social): prepare photos for posting (upright, no metadata, resized)`

---

### Task 4: Rule checks and posting-log support for jobs

**Files:**
- Modify: `shared/caption_rules.py` (add three functions; change nothing existing)
- Modify: `shared/social_ledger.py` (`mark`, `run_and_mark`)
- Test: `tests/shared/test_caption_rules.py`, `tests/shared/test_social_ledger.py`

**Interfaces:**
- Produces:
  - `check_site_url(profile: dict, url: str | None) -> dict`: rule `"site-link"`, passes only for an `https://` URL whose host is `websiteDomain` or `www.` + it.
  - `check_job_city(profile: dict, job_city: str | None) -> dict`: rule `"job-city"`, passes when `job_city` is empty or matches a `serviceCities` entry (case, accents and spacing ignored, via `_normalize`).
  - `check_blocked_cities(profile: dict, text: str | None) -> dict`: rule `"blocked-city"`, fails when the text names any `profile.get("blockedCities", [])` entry; the message lists the ones found.
  - `social_ledger.mark(..., extra_files: tuple[str, ...] = ())`: also appends these hashes to the record's `files`.
  - `social_ledger.run_and_mark(..., key: str | None = None, extra_files: tuple[str, ...] = ())`: `key` replaces the file-name song key; `extra_files` is passed to both `mark` calls.

- [ ] **Step 1: Write the failing tests.** `RNR = {"websiteDomain": "rnrelectrician.com", "serviceCities": ["Los Angeles", "San Fernando Valley"], "blockedCities": ["Pasadena", "Downtown LA"]}`.

```python
@pytest.mark.parametrize("url,ok", [
    ("https://www.rnrelectrician.com/services/ev-charger-installation?utm_source=gbp", True),
    ("https://rnrelectrician.com/", True),
    ("http://www.rnrelectrician.com/", False),
    ("https://rnrelectrician.com.evil.io/", False),
    ("https://mariachielcuis.com/", False),
    (None, False)])
def test_check_site_url(url, ok):
    assert caption_rules.check_site_url(RNR, url)["passed"] is ok


@pytest.mark.parametrize("city,ok", [(None, True), ("", True), ("los angeles", True),
                                     ("San  Fernando Valley", True), ("Pasadena", False)])
def test_check_job_city(city, ok):
    assert caption_rules.check_job_city(RNR, city)["passed"] is ok


def test_check_blocked_cities():
    bad = caption_rules.check_blocked_cities(RNR, "Panel upgrade in pasadena today")
    assert not bad["passed"] and bad["severity"] == "blocking" and "Pasadena" in bad["message"]
    assert caption_rules.check_blocked_cities(RNR, "Panel upgrade in Los Angeles")["passed"]
    assert caption_rules.check_blocked_cities({"serviceCities": []}, "Pasadena")["passed"]   # no list = no rule
```

In `tests/shared/test_social_ledger.py` (uses the `fake_s3` fixture like its neighbours):

```python
def test_run_and_mark_with_job_key_and_extra_files(fake_s3):
    result = social_ledger.run_and_mark(
        "rnr-electrician", enabled=True, file_path="C:/x/PXL_20260425_002948011.jpg", sha256="cover",
        platform="gbp", scheduled_at="2027-01-02T02:00:00Z", call=lambda: {"entryId": "e1"},
        ref_of=lambda r: r["entryId"], key="job-20260425-0029", extra_files=("p2", "p3"))
    song = social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]
    assert result == {"entryId": "e1"} and song["files"] == ["cover", "p2", "p3"]
    assert song["platforms"]["gbp"]["state"] == "queued" and song["platforms"]["gbp"]["ref"] == "e1"
    assert social_ledger.song_for_sha("rnr-electrician", "p3") == "job-20260425-0029"
```

- [ ] **Step 2: Run** both test files. Expected: new tests FAIL (missing functions; unexpected keyword `key`).
- [ ] **Step 3: Implement** the three checks (build them with the module's `_check`) and the two keyword arguments.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): job rule checks and job keys in the posting log`

---

### Task 5: `gbp_schedule_photo_post`

**Files:**
- Create: `servers/gbp/tools/photo_post.py`
- Modify: `servers/gbp/mcp_server.py` (add the tool after `gbp_schedule_social_post`)
- Test: `tests/gbp/test_gbp_photo_post.py` (model the fixtures on `tests/gbp/test_gbp_social_post.py`: `fake_s3`, `social_profile_dir`, in-memory approval store, `monkeypatch.setenv("LOCALAPPDATA", ...)`, patched `_now`)

**Interfaces:**
- Consumes: `photo_prepare.prepare_photo`, `photo_prepare.default_cache_dir`, `PhotoError`; `check_site_url`, `check_job_city`, `check_blocked_cities`, `check_hook`, `has_phone`, `looks_like_phone`; `social_ledger.run_and_mark(key=, extra_files=)`; `scheduling.write_flow`.
- Produces:
  - `schedule_photo_post(request: ToolRequest, request_id: str | None) -> dict` in `tools/photo_post.py`. Payload keys: `filePath` (cover photo, required), `jobKey` (required, must match `^job-\d{8}-\d{4}$`), `jobFiles` (list of every photo path of the job; optional, defaults to `[filePath]`), `scheduledTime`, `summary`, `link`, `jobCity` (optional).
  - MCP tool `gbp_schedule_photo_post(business_key, file_path, job_key, scheduled_time, summary, link, job_files=None, job_city=None, approval_id=None)`.
  - Queue entry (the runner contract for Task 6): `{"platform": "gbp", "businessKey", "scheduledAt", "videoSha256": <sha of the original cover file>, "summary", "songKey": <jobKey>, "jobKey": <jobKey>, "mediaType": "photo", "linkLine": "Learn more: <link>", "languageCode": profile["gbpLanguage"] or "en", "businessName": profile["displayName"], "imageKey": <added at execute>}`.

Behaviour:
- A profile is required (`scheduling.invalid("no social profile ...")` if missing). `filePath` and every `jobFiles` path must exist and have an image extension (`photo_jobs.IMAGE_EXTENSIONS`), else `scheduling.invalid`.
- Dry run prepares the cover with `prepare_photo(src, default_cache_dir())` (no `fit_ratio`). Rule checks, all blocking on failure: `schedule-window`; `gbp-photo` (prepared without `PhotoError`, both sides at least 250 px, at most 5,000,000 bytes); `caption-hook`; `gbp-no-phone`; `gbp-length` (`len(summary) + 2 + len(linkLine) <= 1500`); `site-link`; `job-city`; `blocked-city` (on `summary`).
- Preview data: `photoPath` (prepared file), `photo` (width, height, bytes), `scheduledFor`, `entry`, `jobFiles`.
- Approval binding: payload plus `fileSha256` (cover) and `jobFileShas` (sorted hashes of `jobFiles`), so changing any photo after the dry run invalidates the approval.
- Execute: `media_queue.put_image` with the prepared file and its sha, `media_queue.enqueue`, wrapped in `run_and_mark(..., key=jobKey, extra_files=<other job photo hashes>)`. Result `{"entryId", "queueKey", "imageKey"}`.
- `gbp_list_social_posts` and `gbp_cancel_social_post` already cover these entries; do not add new list/cancel tools.

- [ ] **Step 1: Write the failing tests.** `SUMMARY = "Panel upgrade done right\nNew 200A panel, labeled breakers, clean wiring."`, `LINK = "https://www.rnrelectrician.com/services/electrical-panel-upgrades?utm_source=gbp&utm_medium=social&utm_campaign=job-posts"`, `_req` uses `businessKey="rnr-electrician"`, `_payload(tmp)` writes two real 1200x900 JPEGs (Pillow) named `PXL_20260425_002948011.jpg` and `PXL_20260425_003100000.jpg` and returns `{"filePath": first, "jobFiles": [first, second], "jobKey": "job-20260425-0029", "scheduledTime": SLOT, "summary": SUMMARY, "link": LINK}`.

```python
def test_dry_run_previews_prepared_photo(env, social_profile_dir):
    r = env["mod"].schedule_photo_post(_req(_payload(env["tmp"])), None)
    assert r["mode"] == "dry-run" and r["approvalId"] and _failed(r) == set()
    with Image.open(r["data"]["photoPath"]) as img:
        assert img.size == (1200, 900) and len(img.getexif()) == 0
    entry = r["data"]["entry"]
    assert entry["jobKey"] == entry["songKey"] == "job-20260425-0029" and entry["mediaType"] == "photo"
    assert entry["linkLine"] == "Learn more: " + LINK and entry["languageCode"] == "en"
    assert entry["businessName"] == "RnR Electrician"
    assert media_queue.list_entries(states=media_queue.STATES) == []   # nothing queued on a dry run


def test_execute_uploads_enqueues_and_logs_all_job_photos(env, social_profile_dir):
    p = _payload(env["tmp"])
    dry = env["mod"].schedule_photo_post(_req(p), None)
    done = env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)
    assert done["executed"] and done["data"]["result"]["imageKey"].startswith("images/rnr-electrician/")
    [entry] = media_queue.list_entries(states=("pending",), business_key="rnr-electrician", platform="gbp")
    assert entry["imageKey"] == done["data"]["result"]["imageKey"] and entry["linkLine"].endswith(LINK)
    song = social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]
    assert len(song["files"]) == 2 and song["platforms"]["gbp"]["state"] == "queued"


@pytest.mark.parametrize("change,rule", [
    ({"summary": SUMMARY + "\nCall 818-430-4020"}, "gbp-no-phone"),
    ({"summary": "Panel upgrade in Pasadena\nClean work."}, "blocked-city"),
    ({"jobCity": "Pasadena"}, "job-city"),
    ({"link": "http://www.rnrelectrician.com/"}, "site-link"),
    ({"link": "https://mariachielcuis.com/"}, "site-link"),
    ({"summary": "Hook\n" + "x" * 1500}, "gbp-length")])
def test_blocking_rules(env, social_profile_dir, change, rule):
    r = env["mod"].schedule_photo_post(_req({**_payload(env["tmp"]), **change}), None)
    assert rule in _failed(r) and not r.get("approvalId")


def test_corrupt_cover_is_a_blocking_rule_not_a_crash(env, social_profile_dir):    # Review Focus 4
    p = _payload(env["tmp"]); Path(p["filePath"]).write_bytes(b"not an image")
    r = env["mod"].schedule_photo_post(_req(p), None)
    assert "gbp-photo" in _failed(r) and not r.get("approvalId")


def test_editing_a_job_photo_after_dry_run_invalidates_approval(env, social_profile_dir):
    p = _payload(env["tmp"]); dry = env["mod"].schedule_photo_post(_req(p), None)
    Image.new("RGB", (1200, 900), "green").save(p["jobFiles"][1])
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)


@pytest.mark.parametrize("change", [{"jobKey": "Reloj"}, {"filePath": "C:/nope.jpg"}])
def test_invalid_arguments(env, social_profile_dir, change):
    with pytest.raises(AdsMcpError):
        env["mod"].schedule_photo_post(_req({**_payload(env["tmp"]), **change}), None)


def test_cancel_marks_the_job_cancelled(env, social_profile_dir):
    p = _payload(env["tmp"]); dry = env["mod"].schedule_photo_post(_req(p), None)
    entry_id = env["mod"].schedule_photo_post(_req(p, dry["approvalId"]), None)["data"]["result"]["entryId"]
    social = load_service_module("gbp", "tools.social_post")
    c = social.cancel_social_post(_req({"entryId": entry_id}), None)
    social.cancel_social_post(_req({"entryId": entry_id}, c["approvalId"]), None)
    assert social_ledger.load("rnr-electrician")["songs"]["job-20260425-0029"]["platforms"]["gbp"]["state"] == "cancelled"
```

- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/gbp/test_gbp_photo_post.py -v`. Expected: FAIL, module missing.
- [ ] **Step 3: Implement `servers/gbp/tools/photo_post.py`** and register the MCP tool (same `_social_request` / `_run_tool` pattern; docstring repeats the dry-run-first rule and says the dry run returns `photoPath` to show the user).
- [ ] **Step 4: Run** the file's tests, then the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat(gbp): schedule a photo job post through the social queue`

---

### Task 6: Runner reads the link line, language and business name from the entry

**Files:**
- Modify: `scripts/run-scheduled-social.py` (`publish_gbp_entry` only)
- Test: `tests/scripts/test_run_scheduled_social.py`

**Interfaces:**
- Consumes: the queue entry from Task 5.
- Produces: `publish_gbp_entry` uses `entry["linkLine"]` when present (and then does not call `_gbp_link_line`), `entry.get("languageCode", "es")`, and `entry.get("businessName", "El Cuis")` in the unknown-outcome message. Entries without these keys behave exactly as today.

- [ ] **Step 1: Write the failing tests**, reusing the file's `gbp_calls` fixture and its helper for queuing a due GBP entry (extend that helper with optional extra entry fields if it has none):

```python
def test_gbp_photo_entry_uses_its_own_link_line_and_language(fake_s3, social_profile_dir, monkeypatch, gbp_calls):
    _queue_due_gbp(fake_s3, businessKey="rnr-electrician", summary="Panel upgrade done right",
                   linkLine="Learn more: https://www.rnrelectrician.com/x?utm_source=gbp",
                   languageCode="en", businessName="RnR Electrician", jobKey="job-20260425-0029",
                   songKey="job-20260425-0029", mediaType="photo")
    monkeypatch.setattr(runner, "_gbp_link_line", lambda e: pytest.fail("must not look up YouTube"))
    runner.run_once(now=NOW, publishers={"gbp": runner.publish_gbp_entry})
    call = gbp_calls["create"][0]
    assert call["summary"] == ("Panel upgrade done right\n\n"
                               "Learn more: https://www.rnrelectrician.com/x?utm_source=gbp")
    assert call["language_code"] == "en" and call["call_to_action_type"] == "CALL"


def test_gbp_photo_entry_unknown_outcome_names_the_business(fake_s3, social_profile_dir, monkeypatch, gbp_calls):
    _queue_due_gbp(fake_s3, businessKey="rnr-electrician", linkLine="Learn more: https://rnrelectrician.com/",
                   languageCode="en", businessName="RnR Electrician")
    gbp_calls["raise"] = AdsMcpError(status_code=503, error_code="UPSTREAM_ERROR", message="x", retryable=True)
    runner.run_once(now=NOW, publishers={"gbp": runner.publish_gbp_entry})
    [failed] = media_queue.list_entries(states=("failed",))
    assert "check the RnR Electrician Business Profile posts" in failed["lastError"]
```

Adapt fixture and helper names to what the file already uses; the assertions are the requirement. The existing GBP tests (El Cuis website line, `language_code="es"`, "check the El Cuis Business Profile posts") must pass unchanged.

- [ ] **Step 2: Run** the file. Expected: the two new tests FAIL.
- [ ] **Step 3: Implement** the three fallbacks in `publish_gbp_entry`.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): runner takes GBP link line, language and business name from the entry`

---

### Task 7: `social_find_new_jobs` and `social_save_job_groups`

**Files:**
- Create: `servers/social/tools/jobs.py`
- Modify: `servers/social/mcp_server.py` (two tools; change the server `instructions` to "Helpers for the social scheduling skills.")
- Test: `tests/social/test_social_jobs.py`

**Interfaces:**
- Consumes: `photo_jobs.find_new_jobs`, `load_manifest`, `save_manifest`, `job_key`, `capture_time`.
- Produces:
  - `find_new_jobs(request, request_id) -> dict`: read response, `data` = the scan result, summary `"<n> job(s) with <m> photo(s) to post."`. Errors with `scheduling.invalid` when there is no profile, the profile's `media` is not `"photo-jobs"`, or the folder cannot be read.
  - `save_job_groups(request, request_id) -> dict`: payload `{"jobs": [{"title": str, "files": [paths], "jobKey": str | None}], "dropped": [paths]}`. For each job: hash the files; key = given `jobKey`, else the manifest job that already holds any of the hashes, else `job_key` of the earliest capture time. Writes/replaces those jobs in `_jobs.json` (a hash moves out of any other manifest job), appends `dropped` hashes, returns `{"manifestPath", "jobs": [{"jobKey", "title", "photoCount"}], "droppedCount"}`. Every path must be inside the profile's Ready folder, else `scheduling.invalid`. A hash that is already in the posting log under a different key is refused (`scheduling.invalid`, "already scheduled as <key>").
  - MCP tools `social_find_new_jobs(business_key, folder=None)` and `social_save_job_groups(business_key, jobs, dropped=None)`. The second one's docstring: "Call only after the user has confirmed the grouping. Writes one local file in the Ready folder; posts nothing."

- [ ] **Step 1: Write the failing tests.** Fixture `env`: `fake_s3`, `social_profile_dir`, a temp folder holding three photos `a` = `PXL_20260425_002948011.jpg`, `b` = `PXL_20260425_003100000.jpg`, `c` = `PXL_20260428_230509954.jpg`, and the RnR profile's `readyFolder` pointed at that folder (copy the fixture profiles to a temp dir, rewrite `readyFolder`, set `ADS_MCP_SOCIAL_PROFILES_DIR`). `_req` uses `businessKey="rnr-electrician"`.

```python
def test_find_new_jobs_reads_folder(env):
    r = env["mod"].find_new_jobs(_req({"folder": str(env["folder"])}), None)
    assert r["mode"] == "read"
    assert [j["jobKey"] for j in r["data"]["jobs"]] == ["job-20260425-0029", "job-20260428-2305"]


def test_find_new_jobs_rejects_video_profile(env):
    with pytest.raises(AdsMcpError, match="photo"):
        env["mod"].find_new_jobs(ToolRequest(businessKey="el-cuis", payload={"folder": str(env["folder"])}), None)


def test_save_groups_merges_two_auto_jobs_and_drops_a_photo(env):
    a, b, c = env["photos"]            # a,b 2026-04-25 (one auto job); c 2026-04-28
    r = env["mod"].save_job_groups(_req({"jobs": [{"title": "Panel upgrade", "files": [str(a), str(c)]}],
                                         "dropped": [str(b)]}), None)
    assert r["data"]["jobs"] == [{"jobKey": "job-20260425-0029", "title": "Panel upgrade", "photoCount": 2}]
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
```

- [ ] **Step 2: Run** the file. Expected: FAIL, module missing.
- [ ] **Step 3: Implement** `servers/social/tools/jobs.py` and the two MCP tools.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): tools to find photo jobs and save confirmed groups`

---

### Task 8: The RnR skill, and a live dry run

**Files:**
- Create: `.claude/skills/schedule-rnr-posts/SKILL.md`
- Modify: `docs/CREDENTIALS_AND_TROUBLESHOOTING.md` (one short section: the RnR photo flow, `_jobs.json` in the Ready folder, phone 818-430-4020, runner deploy needed for RnR GBP posts)

**Interfaces:**
- Consumes: `social_find_new_jobs`, `social_save_job_groups`, `social_next_open_slots`, `gbp_schedule_photo_post`, `gbp_list_social_posts`, `gbp_cancel_social_post`, and the read tools of Search Console, GA4 and Google Ads.

- [ ] **Step 1: Write `SKILL.md`.** Front matter: `name: schedule-rnr-posts`; description: use when the user asks to schedule RnR Electrician (business_key `rnr-electrician`) photo posts, "schedule RnR posts", or to queue job photos to Google Business Profile, Facebook or Instagram. Body, in the checklist style of `.claude/skills/schedule-social/SKILL.md`:

  - **Hard rules:** nothing queued before one batch approval; never state a fact about a job that is not visible in the photo or given by the user (city, customer, price, brand, amperage, permit); captions name only `serviceCities`; never use a `blockedCities` name; phone is 818-430-4020 and the 626 number is never used; GBP text has no phone; ads tools are read-only; a failed data tool is reported and skipped, never blocking; the Pasadena-San Marino campaign, NoHo EV Charge ad group, RnR keywords and geo targeting are never touched (CLAUDE.md).
  1. **Load context:** `servers/content-agent/brands/rnr-electrician.md`, `social/profiles/rnr-electrician.json`.
  2. **Find jobs:** `social_find_new_jobs`. None: say so and stop. List skipped videos.
  3. **Look at the photos:** Read every photo of every job. Per job propose a title, the service it shows, the cover photo, and photos to drop (blurry, near-duplicate, or showing a face, licence plate, house number or document). Jobs with `confirmed: false` are guesses: say which.
  4. **Demand data** (each skippable): Search Console last 28 days by `query` and by `page`; `analytics_get_top_pages` and `analytics_get_page_city_performance` last 28 days; `google_ads_get_search_terms_report` last 30 days. Rank jobs: services with search demand and a page ranking just off page one go first. Pick each job's link: a real `https://www.rnrelectrician.com/...` page seen in the data, else the homepage (flag it). Add `?utm_source=gbp&utm_medium=social&utm_campaign=job-posts`.
  5. **Slots:** `social_next_open_slots(business_key="rnr-electrician")`. Assign jobs to slots in ranked order. Extra jobs wait for the next run.
  6. **Write the GBP text** per job: hook first line (under 150 characters, in the words people search), 2-3 lines on what the photo shows and why it matters to a homeowner, optional service-area line using only `serviceCities`. English. No phone, no link (the tool adds the link line). Voice: professional, reliable, direct.
  7. **Dry-run** every post: `gbp_schedule_photo_post(business_key, file_path=<cover>, job_key, scheduled_time=<slot pacific>, summary, link, job_files=<all kept photos>, job_city=<only if the user gave one>)`. Read the returned `photoPath` and show it. Fix and re-run anything blocked.
  8. **Batch preview:** one block per job: slot (Pacific), job title, the cover photo, photo count, the full text plus link line, rule checks. Notes: guessed groupings, dropped photos, skipped videos, data tools that failed, Facebook and Instagram are not connected yet for RnR. Ask "Approve this batch?" and wait. The user may merge, split, retitle or drop jobs: apply, re-dry-run the changed posts, show again.
  9. **Save the grouping** after approval and before executing: `social_save_job_groups` with every approved job (title, files, jobKey) and every dropped photo.
  10. **Execute** post by post in slot order: fresh dry run with identical arguments; if anything differs or is blocked, stop and ask; else call again with that `approval_id`.
  11. **Results:** a platform error is reported and offered again next run; an unknown outcome means check the RnR Business Profile by hand before re-scheduling; a `ledgerWarning` means the post is queued but the log was not written, so do not approve it twice.
  12. **Finish:** what was queued (job, slot), failures, jobs left for the next run, and that GBP posts go out within 30 minutes of the slot.

- [ ] **Step 2: Add the troubleshooting section** to `docs/CREDENTIALS_AND_TROUBLESHOOTING.md`.

- [ ] **Step 3: Run the full suite:** `.venv/Scripts/python.exe -m pytest -q`. Expected: all pass, count higher than before the branch.

- [ ] **Step 4: Live read-only check against the real folder** (posts nothing, writes nothing):

```bash
.venv/Scripts/python.exe -c "import json; from shared import photo_jobs; from shared.social_profile import load_profile; r = photo_jobs.find_new_jobs(load_profile('rnr-electrician'), {'songs': {}}); print(len(r['jobs']), 'jobs;', sum(len(j['photos']) for j in r['jobs']), 'photos;', len(r['skipped']), 'skipped')"
```

Expected: about 33 jobs, 98 photos or fewer if there are exact duplicates, 3 skipped. Report the real numbers.

- [ ] **Step 5: Commit** `feat(social): schedule-rnr-posts skill and docs`

- [ ] **Step 6: Hand back to the user.** Do not deploy and do not queue a real post. Report: branch name, test count, the live scan numbers, and the two steps that are the user's: restart the `gbp` and `social` MCP servers so the new tools load, and deploy `scripts/run-scheduled-social.py` to EC2 before the first RnR post is due (hash check per `docs/CREDENTIALS_AND_TROUBLESHOOTING.md`). Until the runner is deployed, an RnR GBP entry would be published with the El Cuis link line, so the first real batch must wait for the deploy.
