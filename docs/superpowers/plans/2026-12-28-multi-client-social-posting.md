# Multi-Client Social Posting (Facebook, Instagram, videos) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Any client whose profile lists Facebook or Instagram can schedule photo jobs (multi-photo post, carousel) and videos (Reels) there, through one generic skill, with no client-specific code.

**Architecture:** The profile in `social/profiles/<key>.json` is the switch: three small helpers in `shared/social_profile.py` answer "does this client post this media to this platform", and every schedule tool asks them. A new `meta-ads` write tool prepares photos, stores them in S3 and enqueues a `facebook` or `instagram` photo entry; the EC2 runner publishes it through a new Graph publisher module. The job scan also returns videos, which go to the existing Reel tools under a capture-time key.

**Tech Stack:** Python 3.12, FastMCP, boto3 (S3), Pillow, requests (Meta Graph API v23.0), pytest. Run tests with `python -m pytest` (system Python; the `.venv` has no pytest; `pytest.ini` sets `-q`).

**Spec:** `docs/superpowers/specs/2026-12-28-multi-client-social-posting-design.md`. Meta access is described in `docs/META_CLIENT_ONBOARDING_RUNBOOK.md` (Organic Posting Access), which is newer than spec section 6 and wins where they differ.

**Not in this plan:** connecting RnR to Meta, changing `social/profiles/rnr-electrician.json`, deploying, and the first live posts. See "After this plan (needs the user)" at the end.

## Global Constraints

- El Cuis must not change. Do not edit `social/profiles/el-cuis.json` or `.claude/skills/schedule-social/SKILL.md`. An `el-cuis` call and an `el-cuis` queue entry behave exactly as today. The suite has 727 passing tests before Task 1; run the full suite at the end of every task and keep every existing test green without changing its assertions.
- Shared modules (`shared/`, `scripts/run-scheduled-social.py`) change only additively. Each task that touches one carries a test that pins El Cuis behaviour.
- No new code branches on a business key. Behaviour comes from the profile. Tests for new behaviour use the fixture client `demo-client`, not `rnr-electrician` or `el-cuis`.
- A platform the client does not list is refused by the tool and never queued.
- Every write tool: no `approval_id` = dry run; with it = execute, via `shared/scheduling.write_flow`. Rule failures are blocking.
- New queue entries hold their text in `postText` and their photos in `imageKeys`. They never carry `caption`, `summary`, `videoKey` or `imageKey`, so a runner that does not know them fails before it calls a platform.
- A post whose final publish call may have gone through is never retried. It fails as unknown outcome and the posting log stays `queued`.
- Photos: at most 10 per post, cover first. Prepared photos carry no metadata. Padding colour is white (what `prepare_photo` already uses).
- Instagram limits (Meta docs, checked 2026-12-28): JPEG only, at most 8 MB, width/height from 4:5 (0.8) to 1.91:1, width 320 to 1440 px, caption at most 2,200 characters and 30 hashtags, carousel images are cropped to the first image's shape. Facebook Page photos: at most 10 MB.
- RnR phone is `818-430-4020`. `626-922-0091` (El Cuis) never appears in non-El-Cuis fixtures or content, except as the wrong number in a test that expects a block.
- No credentials in code. No Google Ads or Meta Ads campaign writes. No live Meta call in any test: Graph calls are faked.
- Skill and doc text: plain English, short sentences, no em dashes.
- Commit after each task on the current branch `feat/social-multi-client`. Do not deploy.

## Review Focus

1. EC2 runs an older runner than the tools: a photo entry must fail before any platform call, not post. (Task 5 pins the entry keys; Task 6 runs the old Reel path on a photo entry.)
2. Meta loses the response of the final publish call (timeout after send): the entry fails as unknown outcome, the log stays `queued`, nothing is retried. (Tasks 4 and 6)
3. A tall phone photo (3:4) as Instagram cover with wide photos behind it: the cover is padded to 4:5 and every other photo to that same shape. (Task 5)
4. Videos with camera names (`PXL_20260425_004000000.mp4`): `social_ledger.song_key` gives every video of one day the same key (`pxl20260425`), so a second video would look already posted. They must be logged under their own key. (Task 8)
5. Pillow is missing where the local `meta-ads` server runs: the server still starts (El Cuis tools keep working) and a photo dry run returns a blocking rule, not a traceback. (Task 5)

## File Structure

| File | Responsibility |
|---|---|
| `shared/social_profile.py` (modify) | Profile switch helpers: media kinds, video platforms, platform refusal reason |
| `shared/runtime_config.py` (modify) | `load_meta_ads_config(organic=True)` for posting without an ad account |
| `shared/caption_rules.py` (modify) | Three new rule checks for job captions |
| `shared/job_post.py` (create) | Key patterns, photo path check, duplicate checks, shared by the GBP and Meta photo tools and the Reel tools |
| `shared/meta_photo_publish.py` (create) | Graph calls that publish photos to Instagram and to a Facebook Page |
| `servers/meta-ads/tools/photo_post.py` (create) | `meta_ads_schedule_photo_post` |
| `scripts/run-scheduled-social.py` (modify) | Publishers for photo entries |
| `shared/photo_jobs.py`, `servers/social/tools/*.py`, `scripts/social-enable-platform.py` (modify) | Videos in the job scan, platform start snapshots for jobs |
| `servers/meta-ads/tools/instagram.py`, `publish.py` (modify) | Profile checks and `postKey` on the video tools |
| `.claude/skills/schedule-posts/SKILL.md` (create), `docs/SOCIAL_CLIENT_ONBOARDING.md` (create) | The generic skill and the onboarding checklist |

---

### Task 1: The profile switch and the organic Meta config

**Files:**
- Modify: `shared/social_profile.py`, `shared/runtime_config.py` (`load_meta_ads_config`), `tests/conftest.py`, `tests/shared/test_live_social_profiles.py`
- Create: `tests/fixtures/social_profiles/demo-client.json`, `tests/shared/test_social_profile.py`
- Test: `tests/shared/test_social_profile.py`, `tests/shared/test_runtime_config_manifest.py`

**Interfaces:**
- Produces:
  - `social_profile.MEDIA_KINDS = ("videos", "photo-jobs")`
  - `social_profile.media_kinds(profile: dict) -> tuple[str, ...]`: `media` missing gives `("videos",)`; a string gives a one-item tuple; a list keeps its order. A value outside `MEDIA_KINDS` raises `ValueError("media ...")`.
  - `social_profile.video_platforms(profile: dict) -> list[str]`: `[]` when `"videos"` is not a media kind; else the profile's `platforms`, kept only if in `videoPlatforms` when that key is present.
  - `social_profile.platform_problem(profile: dict | None, platform: str, media: str) -> str | None`: `None` means allowed (also for `profile is None`, so businesses without a profile behave as today). Otherwise the first matching reason, each naming the business key:
    1. `media == "photo-jobs"` and not a media kind: "... does not post photo jobs."
    2. `media == "videos"` and not a media kind: "... posts photo jobs, not videos."
    3. platform not in `platforms`: "<platform> is not in platforms of the social profile ..." (the word `platforms` in lower case; the tests match on it)
    4. `media == "videos"` and platform not in `video_platforms(profile)`: "... does not post videos to <platform> (videoPlatforms)."
    5. `media == "videos"`, `"photo-jobs"` is also a media kind, and platform is not `facebook` or `instagram`: "videos of a photo-job client can go to facebook and instagram only." (Their videos are keyed by capture time, which only the Meta video tools support, Task 8.)
  - `runtime_config.load_meta_ads_config(*, business_key, tool=None, organic: bool = False)`: `organic=True` requires only `("access_token", "page_id")`. The default is unchanged.
  - Fixture `demo_profile` in `tests/conftest.py`: `demo_profile(**overrides) -> dict` copies `demo-client.json` into the `social_profile_dir` with the overrides applied and returns the profile.

- [ ] **Step 1: Write `tests/fixtures/social_profiles/demo-client.json`**

```json
{
  "businessKey": "demo-client",
  "displayName": "Demo Plumbing",
  "websiteDomain": "demoplumbing.example",
  "serviceCities": ["Springfield", "Shelbyville"],
  "blockedCities": ["Capital City"],
  "readyFolder": "unused",
  "baselineCutoff": "2000-01-01T00:00:00Z",
  "phone": "555-010-0199",
  "language": "en",
  "hookMaxChars": 150,
  "alwaysHashtags": ["#plumber", "#demoplumbing"],
  "media": ["photo-jobs", "videos"],
  "videoPlatforms": ["facebook", "instagram"],
  "jobGapMinutes": 120,
  "gbpLanguage": "en",
  "slots": {"weekdayDays": ["Mon", "Wed", "Fri"], "weekdayWindow": ["17:00", "20:00"], "weekdayDefault": "18:00",
            "weekend": ["10:00"], "weekendDays": ["Sat"], "horizonDays": 28, "minLeadMinutes": 60},
  "platforms": ["gbp", "facebook", "instagram"]
}
```

- [ ] **Step 2: Write the failing tests.** In `tests/shared/test_social_profile.py`, with `EL_CUIS` loaded from the live `social/profiles/el-cuis.json`, and `RNR`, `DEMO` from `tests/fixtures/social_profiles/`:

```python
def test_el_cuis_is_unchanged_by_the_switch():                       # El Cuis pin
    assert social_profile.media_kinds(EL_CUIS) == ("videos",)
    assert social_profile.video_platforms(EL_CUIS) == EL_CUIS["platforms"]
    assert all(social_profile.platform_problem(EL_CUIS, p, "videos") is None for p in EL_CUIS["platforms"])


def test_media_kinds_forms():
    assert social_profile.media_kinds({"media": "photo-jobs"}) == ("photo-jobs",)
    assert social_profile.media_kinds(DEMO) == ("photo-jobs", "videos")
    with pytest.raises(ValueError, match="media"):
        social_profile.media_kinds({"media": ["stories"]})


def test_video_platforms():
    assert social_profile.video_platforms(RNR) == []
    assert social_profile.video_platforms({**DEMO, "videoPlatforms": ["instagram", "tiktok"]}) == ["instagram"]


@pytest.mark.parametrize("profile,platform,media,word", [
    (DEMO, "tiktok", "videos", "platforms"),
    (DEMO, "gbp", "videos", "videoPlatforms"),
    (RNR, "gbp", "videos", "photo jobs, not videos"),
    (EL_CUIS, "facebook", "photo-jobs", "does not post photo jobs"),
    ({**DEMO, "platforms": ["tiktok"], "videoPlatforms": ["tiktok"]}, "tiktok", "videos", "facebook and instagram only")])
def test_platform_problem_names_the_reason(profile, platform, media, word):
    assert word in social_profile.platform_problem(profile, platform, media)


def test_platform_problem_allows():
    assert social_profile.platform_problem(DEMO, "facebook", "videos") is None
    assert social_profile.platform_problem(DEMO, "instagram", "photo-jobs") is None
    assert social_profile.platform_problem(RNR, "gbp", "photo-jobs") is None
    assert social_profile.platform_problem(None, "tiktok", "videos") is None
```

In `tests/shared/test_runtime_config_manifest.py`:

```python
def test_meta_organic_config_needs_no_ad_account(monkeypatch):
    monkeypatch.setenv("ADS_MCP_META_ADS_CONFIGS_JSON",
                       json.dumps({"demo-client": {"access_token": "t", "page_id": "1"}}))
    assert load_meta_ads_config(business_key="demo-client", organic=True)["page_id"] == "1"
    with pytest.raises(AdsMcpError):                                  # the default call is as strict as before
        load_meta_ads_config(business_key="demo-client")
```

In `tests/shared/test_live_social_profiles.py`, add to `test_live_profile_is_well_formed`:

```python
    kinds = social_profile.media_kinds(profile)                       # raises on an unknown kind
    assert set(profile.get("videoPlatforms", [])) <= set(profile["platforms"])
    assert "videoPlatforms" not in profile or "videos" in kinds
```

- [ ] **Step 3: Run** `python -m pytest tests/shared/test_social_profile.py tests/shared/test_runtime_config_manifest.py`. Expected: FAIL (`media_kinds` missing; unexpected keyword `organic`).
- [ ] **Step 4: Implement** the three helpers, the `organic` keyword and the `demo_profile` fixture.
- [ ] **Step 5: Run** `python -m pytest`. Expected: all pass, 727 plus the new tests.
- [ ] **Step 6: Commit** `feat(social): profile switch helpers and organic Meta config`

---

### Task 2: Every schedule tool and scan asks the profile

**Files:**
- Modify: `servers/meta-ads/tools/instagram.py` (`schedule_instagram_reel`), `servers/meta-ads/tools/publish.py` (`schedule_page_video`, `schedule_page_reel`, `list_scheduled_page_videos`), `servers/tiktok/tools/schedule.py` (`schedule_inbox_video`), `servers/youtube/tools/schedule.py` (`schedule_video`), `servers/gbp/tools/social_post.py` (`schedule_social_post`), `servers/gbp/tools/photo_post.py` (`schedule_photo_post`), `servers/social/tools/jobs.py` (`_photo_profile`), `servers/social/tools/read.py` (`find_new_videos`)
- Test: `tests/meta_ads/test_instagram.py`, `tests/meta_ads/test_publish.py`, `tests/tiktok/test_schedule.py`, `tests/youtube/test_youtube_schedule.py`, `tests/gbp/test_gbp_social_post.py`, `tests/gbp/test_gbp_photo_post.py`, `tests/social/test_social_jobs.py`, `tests/social/test_social_read.py`

**Interfaces:**
- Consumes: `social_profile.platform_problem`, `social_profile.media_kinds`, `load_meta_ads_config(organic=True)`, fixture `demo_profile`.
- Produces: in each schedule function, right after the profile is loaded and before any file, frame or network work: `problem = platform_problem(profile, <platform>, <media>)`; if set, raise the module's invalid-request error with that text (`scheduling.invalid` or `_invalid`). Platform and media per tool: Instagram Reel `("instagram", "videos")`; Page Reel and Page video `("facebook", "videos")`; TikTok `("tiktok", "videos")`; YouTube `("youtube", "videos")`; GBP video `("gbp", "videos")`; GBP photo `("gbp", "photo-jobs")`.

Details:
- `gbp/social_post.py`: the helper replaces the `profile.get("media") == "photo-jobs"` line. When the profile posts photo jobs, append " Photo jobs use gbp_schedule_photo_post." to the message (the existing test matches that tool name).
- `social/tools/jobs.py`: `_photo_profile` passes when `"photo-jobs" in media_kinds(profile)`. Today it compares `media` to the string, which would refuse a profile that lists both kinds.
- `social/tools/read.py`: `find_new_videos` raises `scheduling.invalid("... posts photo jobs; its videos come from social_find_new_jobs.")` when `"photo-jobs"` is a media kind.
- The Meta posting tools in `instagram.py` and `publish.py` (not `upload_ad_video`) call `load_meta_ads_config(..., organic=True)`.
- The frozen El Cuis test profile lists three platforms. In `tests/youtube/test_youtube_schedule.py` and `tests/gbp/test_gbp_social_post.py`, override the fixture so the profile lists the platform under test, as the live profile does. Change no test body:

```python
@pytest.fixture
def social_profile_dir(social_profile_dir):
    path = social_profile_dir / "el-cuis.json"
    profile = json.loads(path.read_text(encoding="utf-8"))
    profile["platforms"].append("youtube")            # "gbp" in the GBP module
    path.write_text(json.dumps(profile), encoding="utf-8")
    return social_profile_dir
```

- [ ] **Step 1: Write the failing tests.** Each uses `ToolRequest(businessKey="demo-client", ...)` with the module's existing payload helper:

```python
# tests/meta_ads/test_instagram.py
def test_reel_refused_when_instagram_is_not_listed(ig_env, demo_profile, tmp_path):
    demo_profile(platforms=["gbp", "facebook"], videoPlatforms=["facebook"])
    with pytest.raises(AdsMcpError, match="platforms") as exc:
        instagram.schedule_instagram_reel(ToolRequest(businessKey="demo-client", payload=_payload(tmp_path)), None)
    assert exc.value.error_code == "REQUEST_INVALID" and ig_env["s3"].objects == {}


# tests/meta_ads/test_publish.py
@pytest.mark.parametrize("tool", ["schedule_page_reel", "schedule_page_video"])
def test_page_tools_refused_when_facebook_is_not_listed(tool, reel_env, demo_profile, fixed_now, tmp_path):
    demo_profile(platforms=["gbp", "instagram"], videoPlatforms=["instagram"])
    with pytest.raises(AdsMcpError, match="platforms"):
        getattr(publish, tool)(ToolRequest(businessKey="demo-client", payload=_sched(tmp_path)), None)
    assert reel_env["calls"] == []


# tests/tiktok/test_schedule.py and tests/youtube/test_youtube_schedule.py (same shape, module's own helpers)
def test_refused_when_platform_is_not_listed(..., demo_profile, ...):
    demo_profile()
    with pytest.raises(AdsMcpError, match="platforms"): ...
    # and: nothing in S3, no upload


# tests/gbp/test_gbp_social_post.py
def test_video_refused_when_gbp_is_not_a_video_platform(gbp_env, demo_profile):
    demo_profile()
    with pytest.raises(AdsMcpError, match="videoPlatforms"):
        gbp_env["mod"].schedule_social_post(
            ToolRequest(businessKey="demo-client", dryRun=True, payload=_payload(gbp_env["tmp"])), None)
    assert gbp_env["frames"] == []


# tests/gbp/test_gbp_photo_post.py
def test_photo_post_refused_when_gbp_is_not_listed(env, demo_profile):
    demo_profile(platforms=["facebook", "instagram"])
    with pytest.raises(AdsMcpError, match="platforms"):
        env["mod"].schedule_photo_post(ToolRequest(businessKey="demo-client", payload=_payload(env["tmp"])), None)


def test_photo_post_refused_for_a_video_client(env):                 # the el-cuis fixture posts videos only
    with pytest.raises(AdsMcpError, match="does not post photo jobs"):
        env["mod"].schedule_photo_post(ToolRequest(businessKey="el-cuis", payload=_payload(env["tmp"])), None)


# tests/social/test_social_jobs.py
def test_find_new_jobs_accepts_a_client_with_both_media(env, demo_profile):
    demo_profile(readyFolder=str(env["folder"]))
    assert len(env["mod"].find_new_jobs(_req(key="demo-client"), None)["data"]["jobs"]) == 2


# tests/social/test_social_read.py
def test_find_new_videos_refuses_a_photo_job_client(read, demo_profile, tmp_path):
    demo_profile(readyFolder=str(tmp_path))
    with pytest.raises(AdsMcpError, match="social_find_new_jobs"):
        read.find_new_videos(ToolRequest(businessKey="demo-client", payload={}), None)
```

Adapt fixture and helper names to each file. The assertions are the requirement.

- [ ] **Step 2: Run** the eight test files. Expected: the new tests FAIL (no error raised).
- [ ] **Step 3: Implement** the checks, the two `media_kinds` fixes, `organic=True` and the two fixture overrides.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass. Every pre-existing El Cuis test in these files passes with its body unchanged; that is the El Cuis pin for this task.
- [ ] **Step 5: Commit** `feat(social): schedule tools refuse a platform or media the profile does not list`

---

### Task 3: Job caption rules and shared job-post checks

**Files:**
- Modify: `shared/caption_rules.py` (add three functions; change nothing existing), `servers/gbp/tools/photo_post.py` (use the shared helpers; delete its private copies)
- Create: `shared/job_post.py`
- Test: `tests/shared/test_caption_rules.py`, `tests/shared/test_job_post.py` (new)

**Interfaces:**
- Produces in `caption_rules`:
  - `check_own_phone(profile: dict, text: str | None) -> dict`: rule `"phone-own"`. Passes when every phone-like run in the text (`_PHONE_LIKE_RE`) is the profile's `phone` (last 10 digits), or there is none. A profile with no `phone` fails on any number.
  - `check_no_links(text: str | None) -> dict`: rule `"caption-no-link"`. Fails when the text holds `http://`, `https://` or `www.` (any case).
  - `check_always_hashtags(profile: dict, text: str | None) -> dict`: rule `"profile-hashtags"`. Passes when every `alwaysHashtags` entry is in the text (case ignored) and the last non-empty line holds only hashtags.
- Produces in `shared/job_post.py`:
  - `JOB_KEY_RE = re.compile(r"job-\d{8}-\d{4}")`, `POST_KEY_RE = re.compile(r"(job|video)-\d{8}-\d{4}")`
  - `photo_path(value: Any, name: str, tool: str) -> str`: moved unchanged from `gbp/tools/photo_post._photo_path`.
  - `duplicate_checks(business_key: str, key: str, shas: set[str], *, platform: str, label: str) -> list[dict]`: the `"job-not-queued"` and `"job-key"` rules, moved from `gbp/tools/photo_post._duplicate_checks` with `PLATFORM` and the word "GBP" replaced by the two keyword arguments. The GBP tool calls it with `platform="gbp", label="GBP"`, so its messages stay byte for byte the same.

- [ ] **Step 1: Write the failing tests.** `DEMO = {"phone": "555-010-0199", "alwaysHashtags": ["#plumber", "#demoplumbing"]}`.

```python
@pytest.mark.parametrize("text,ok", [
    ("Call 555-010-0199 today", True), ("No number here", True), ("Call (555) 010.0199", True),
    ("Call 555-010-0199 or 626-922-0091", False), ("Call 626-922-0091", False)])
def test_check_own_phone(text, ok):
    assert caption_rules.check_own_phone(DEMO, text)["passed"] is ok


def test_check_own_phone_without_a_profile_phone_blocks_any_number():
    assert not caption_rules.check_own_phone({}, "Call 555-010-0199")["passed"]


@pytest.mark.parametrize("text,ok", [("Clean work.", True), ("See https://x.example/a", False),
                                     ("see WWW.x.example", False), ("HTTP://x.example", False)])
def test_check_no_links(text, ok):
    assert caption_rules.check_no_links(text)["passed"] is ok


@pytest.mark.parametrize("text,ok", [
    ("Hook\n\n#Plumber #demoplumbing #pipes", True), ("Hook #plumber", False),
    ("Hook\n#plumber #demoplumbing\nCall us", False), (None, False)])
def test_check_always_hashtags(text, ok):
    assert caption_rules.check_always_hashtags(DEMO, text)["passed"] is ok
```

`tests/shared/test_job_post.py` (uses `fake_s3`; `KEY = "job-20260425-0029"`):

```python
def test_duplicate_checks_are_per_platform(fake_s3):                 # posted to Google, still open elsewhere
    social_ledger.mark("demo-client", song_key=KEY, sha256="a", platform="gbp", state="queued",
                       scheduled_at="2027-01-02T02:00:00Z", ref="e1")
    fb = job_post.duplicate_checks("demo-client", KEY, {"a"}, platform="facebook", label="Facebook")
    gbp = job_post.duplicate_checks("demo-client", KEY, {"a"}, platform="gbp", label="GBP")
    assert [(c["rule"], c["passed"]) for c in fb] == [("job-not-queued", True), ("job-key", True)]
    assert not gbp[0]["passed"] and "e1" in gbp[0]["message"]


def test_duplicate_checks_see_a_pending_queue_entry(fake_s3):
    media_queue.enqueue({"platform": "instagram", "businessKey": "demo-client",
                         "scheduledAt": "2027-01-02T02:00:00Z", "videoSha256": "a", "jobKey": KEY})
    assert not job_post.duplicate_checks("demo-client", KEY, {"a"}, platform="instagram", label="Instagram")[0]["passed"]
    assert job_post.duplicate_checks("demo-client", KEY, {"a"}, platform="facebook", label="Facebook")[0]["passed"]


def test_duplicate_checks_flag_a_photo_logged_under_another_key(fake_s3):
    social_ledger.mark("demo-client", song_key="job-20260101-0000", sha256="a", platform="gbp", state="failed",
                       scheduled_at=None, ref=None)
    key_check = job_post.duplicate_checks("demo-client", KEY, {"a"}, platform="facebook", label="Facebook")[1]
    assert not key_check["passed"] and "job-20260101-0000" in key_check["message"]


def test_post_key_pattern():
    assert job_post.POST_KEY_RE.fullmatch("video-20260425-0040") and job_post.POST_KEY_RE.fullmatch(KEY)
    assert not job_post.POST_KEY_RE.fullmatch("Reloj") and not job_post.JOB_KEY_RE.fullmatch("video-20260425-0040")
```

- [ ] **Step 2: Run** both files. Expected: FAIL (functions and module missing).
- [ ] **Step 3: Implement** the three checks (with the module's `_check`), create `shared/job_post.py`, and point the GBP photo tool at it.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass. `tests/gbp/test_gbp_photo_post.py` and `tests/social/test_photo_job_flow.py` pass unchanged; they pin the move.
- [ ] **Step 5: Commit** `feat(social): job caption rules and shared job-post checks`

---

### Task 4: Graph publishers for photos

**Files:**
- Create: `shared/meta_photo_publish.py`
- Test: `tests/shared/test_meta_photo_publish.py`

**Interfaces:**
- Consumes: `shared.meta_ads_client._graph_request` (it sends `data` as form fields and JSON-encodes lists, dicts and booleans).
- Produces:
  - `class OutcomeUnknown(Exception)`: the post may be live; the caller must not retry.
  - `publish_instagram_photos(config: dict, *, ig_user_id: str, image_urls: list[str], caption: str, sleep=time.sleep, poll_seconds: int = 5, timeout_seconds: int = 120) -> dict` returning `{"containerId": str, "mediaId": str | None, "childIds": list[str]}`.
  - `publish_facebook_photos(config: dict, *, page_id: str, access_token: str, image_urls: list[str], message: str) -> dict` returning `{"postId": str, "photoIds": list[str]}`.
  - Both raise `ValueError` for fewer than 1 or more than 10 URLs.

Graph calls (Meta docs: Instagram Content Publishing, `IG User/media`, `Page/photos`):
- Instagram, one photo: `POST {ig}/media` with `image_url`, `caption`. Two or more: one `POST {ig}/media` per photo with `image_url`, `is_carousel_item=True` and no caption, then `POST {ig}/media` with `media_type="CAROUSEL"`, `children="<id>,<id>,..."`, `caption`.
- Then poll `GET {container}` with `fields=status_code,status` until `FINISHED`. `ERROR` or `EXPIRED`, or the timeout, raise `AdsMcpError(retryable=False)` (nothing was published).
- Then `POST {ig}/media_publish` with `creation_id`. If that call raises: read the container status once; `PUBLISHED` returns the result with `mediaId: None`; anything else raises `OutcomeUnknown`.
- Facebook: one `POST {page}/photos` per photo with `url`, `published=False`, then `POST {page}/feed` with `message` and `attached_media=[{"media_fbid": "<id>"}, ...]`. All with the Page access token. A feed error with `retryable=True` (network error or a transient Meta error) raises `OutcomeUnknown`; any other error is re-raised.
- Errors before the final call are re-raised as they are. A retry then makes new containers or unpublished photos, which Meta drops after about 24 hours.

- [ ] **Step 1: Write the failing tests.** Fixture `graph` replaces `meta_photo_publish._graph_request` with a recorder. It appends `(method, path, data or params, access_token)` to `graph.calls`. Its reply is `graph.replies[(method, path)]` when set (an exception is raised, a list is popped from the front), else `{"id": f"id{n}", "status_code": "FINISHED"}` where `n` is the call number. `CFG = {"access_token": "tok"}`; `URLS = ["https://s3.test/a.jpg", "https://s3.test/b.jpg", "https://s3.test/c.jpg"]`; `NO_SLEEP = lambda s: None`.

```python
def test_instagram_single_photo_is_not_a_carousel(graph):
    r = meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi", sleep=NO_SLEEP)
    assert graph.calls[0] == ("POST", "17/media", {"image_url": URLS[0], "caption": "Hi"}, None)
    assert graph.calls[-1] == ("POST", "17/media_publish", {"creation_id": "id1"}, None)
    assert r == {"containerId": "id1", "mediaId": "id3", "childIds": []}


def test_instagram_carousel_calls_in_order(graph):
    r = meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS, caption="Hi", sleep=NO_SLEEP)
    assert [c[2] for c in graph.calls[:3]] == [{"image_url": u, "is_carousel_item": True} for u in URLS]
    assert graph.calls[3] == ("POST", "17/media", {"media_type": "CAROUSEL", "children": "id1,id2,id3", "caption": "Hi"}, None)
    assert graph.calls[-1][2] == {"creation_id": "id4"} and r["childIds"] == ["id1", "id2", "id3"]


def test_instagram_failed_container_is_a_definite_error(graph):
    graph.replies[("GET", "id1")] = {"status_code": "ERROR", "status": "bad image"}
    with pytest.raises(AdsMcpError) as exc:
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi", sleep=NO_SLEEP)
    assert exc.value.retryable is False and ("POST", "17/media_publish") not in [c[:2] for c in graph.calls]


@pytest.mark.parametrize("after,unknown", [("PUBLISHED", False), ("FINISHED", True)])
def test_instagram_lost_publish_response(graph, after, unknown):     # Review Focus 2
    graph.replies[("GET", "id1")] = [{"status_code": "FINISHED"}, {"status_code": after}]
    graph.replies[("POST", "17/media_publish")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                              message="timeout", retryable=True)
    call = lambda: meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1],
                                                               caption="Hi", sleep=NO_SLEEP)
    if unknown:
        with pytest.raises(meta_photo_publish.OutcomeUnknown):
            call()
    else:
        assert call()["mediaId"] is None


def test_facebook_uploads_unpublished_then_one_feed_post(graph):
    r = meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="page-tok",
                                                   image_urls=URLS[:2], message="Hi")
    assert graph.calls[:2] == [("POST", "999/photos", {"url": u, "published": False}, "page-tok") for u in URLS[:2]]
    assert graph.calls[2] == ("POST", "999/feed", {"message": "Hi", "attached_media": [
        {"media_fbid": "id1"}, {"media_fbid": "id2"}]}, "page-tok")
    assert r == {"postId": "id3", "photoIds": ["id1", "id2"]}


@pytest.mark.parametrize("retryable", [True, False])
def test_facebook_feed_error(graph, retryable):                      # Review Focus 2
    graph.replies[("POST", "999/feed")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                      message="x", retryable=retryable)
    with pytest.raises(meta_photo_publish.OutcomeUnknown if retryable else AdsMcpError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS[:1], message="Hi")


def test_facebook_photo_upload_error_posts_nothing(graph):
    graph.replies[("POST", "999/photos")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                        message="x", retryable=True)
    with pytest.raises(AdsMcpError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS, message="Hi")
    assert ("POST", "999/feed") not in [c[:2] for c in graph.calls]


@pytest.mark.parametrize("urls", [[], ["u"] * 11])
def test_photo_count_limits(graph, urls):
    with pytest.raises(ValueError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=urls, message="Hi")
    with pytest.raises(ValueError):
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=urls, caption="Hi")
```

- [ ] **Step 2: Run** `python -m pytest tests/shared/test_meta_photo_publish.py`. Expected: FAIL, module missing.
- [ ] **Step 3: Implement `shared/meta_photo_publish.py`.** Do not change `shared/instagram_publish.py`.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): Graph publishers for Instagram and Facebook photo posts`

---

### Task 5: `meta_ads_schedule_photo_post`

**Files:**
- Create: `servers/meta-ads/tools/photo_post.py`
- Modify: `servers/meta-ads/mcp_server.py` (register the tool after `meta_ads_schedule_instagram_reel`; extend the `meta_ads_list_scheduled_social` and `meta_ads_cancel_scheduled_social` docstrings to say they cover every queued post of the business), `servers/meta-ads/requirements.txt` (add `Pillow>=10.0.0`)
- Test: `tests/meta_ads/test_photo_post.py`

**Interfaces:**
- Consumes: `social_profile.platform_problem`; `job_post.JOB_KEY_RE`, `photo_path`, `duplicate_checks`; `caption_rules.check_hook`, `check_site_url`, `check_job_city`, `check_blocked_cities`, `check_own_phone`, `check_no_links`, `check_always_hashtags`; `photo_prepare.prepare_photo`, `default_cache_dir`, `PhotoError`; `meta_ads_client.get_page_access_token`, `get_instagram_user_id`, `check_instagram_publish_access`; `load_meta_ads_config(organic=True)`; `media_queue.put_image`, `enqueue`; `social_ledger.run_and_mark(key=, extra_files=)`; `scheduling.write_flow`.
- Produces:
  - `schedule_photo_post(request: ToolRequest, request_id: str | None) -> dict`. Payload keys: `platform` (`"facebook"` or `"instagram"`), `jobKey`, `files` (list of photo paths, cover first), `scheduledTime`, `caption`, `link` (optional, Facebook only), `jobCity` (optional), `jobFiles` (optional: every photo of the job, for the posting log; defaults to `files`).
  - MCP tool `meta_ads_schedule_photo_post(business_key, platform, job_key, files, scheduled_time, caption, link=None, job_city=None, job_files=None, approval_id=None)`. Docstring: dry run first; the dry run returns `photoPaths` to show the user; a timer publishes up to 30 minutes after the slot.
  - Queue entry (the runner contract for Task 6): `{"platform", "businessKey", "scheduledAt", "videoSha256": <sha of the original files[0]>, "postText": <published text>, "songKey": <jobKey>, "jobKey": <jobKey>, "mediaType": "photo", "businessName": profile["displayName"], "pageId": str` (Facebook) or `"igUserId": str` (Instagram)`, "imageKeys": [str, ...]` (added at execute, in post order)`}`.
  - Constants: `MAX_PHOTOS = 10`, `MAX_CAPTION_CHARS = 2200`, `MAX_HASHTAGS = 30`, `IG_RATIO = (0.8, 1.91)`, `IG_MAX_EDGE = 1440`, `IG_MIN_WIDTH = 320`, `IG_MAX_BYTES = 8_000_000`, `FB_MAX_EDGE = 2048`, `FB_MAX_BYTES = 10_000_000`.

Behaviour:
- Request errors (`scheduling.invalid`): no profile; `platform` not one of the two; `platform_problem(profile, platform, "photo-jobs")`; profile without `displayName`; `jobKey` not matching `JOB_KEY_RE`; `files` empty, longer than 10, not a list, a path that fails `photo_path`, or the same content twice; `link` given for Instagram ("Instagram captions carry no link").
- Published text: Facebook with a link is `caption + "\n\n" + link` (the bare URL, no words added, so no language is assumed); otherwise the caption.
- Photos: import the photo module inside the function, not at module top, written as `import shared.photo_prepare as photo_prepare` (the `from shared import ...` form would not see the test's missing-module patch). An `ImportError` fails the `photos` rule with a message that names Pillow. Facebook: `prepare_photo(src, default_cache_dir(), max_edge=FB_MAX_EDGE)`. Instagram: prepare the cover with `max_edge=IG_MAX_EDGE, fit_ratio=IG_RATIO`, take `r = round(width / height, 4)`, and prepare every other photo with `fit_ratio=(r, r)`.
- Rule checks, all blocking on failure:
  - `schedule-window`
  - `photos`: Pillow imports; every photo prepares without `PhotoError`; Instagram: width at least 320 and at most 8,000,000 bytes each; Facebook: at most 10,000,000 bytes each. The message lists each prepared size.
  - `facebook-page` (Facebook): `get_page_access_token(config, page_id=config["page_id"])` succeeds. `instagram-linked` (Instagram): same logic and messages as `schedule_instagram_reel`.
  - `caption-hook`; `caption-length` (published text at most 2,200 characters; Instagram also at most 30 hashtags); `caption-no-link` (on the caption, both platforms; a link goes in `link`); `phone-own` (on the caption); `blocked-city` (on the published text); `job-city`.
  - Instagram: `profile-hashtags`. Facebook with a link: `site-link`.
  - `job-not-queued` and `job-key` from `duplicate_checks(business_key, job_key, <all job shas>, platform=platform, label="Facebook" | "Instagram")`.
- Preview data: `photoPaths` (prepared files, post order), `photos` (width, height, bytes, padded per photo), `publishedText`, `scheduledFor`, `entry`, `jobFiles`.
- Approval binding: payload plus `fileShas` (hash of each file, in order) and `jobFileShas` (sorted).
- Execute: `put_image` for each prepared photo under its own hash, `enqueue({**entry, "imageKeys": keys})`, wrapped in `run_and_mark(..., file_path=files[0], sha256=<cover sha>, platform=platform, key=job_key, extra_files=<every other job sha>)`. Result `{"entryId", "queueKey", "imageKeys"}`.
- No Graph call posts anything here. The two account checks are reads.

- [ ] **Step 1: Write the failing tests.** Fixture `env`: `fake_s3`, `demo_profile()`, in-memory approval store, `LOCALAPPDATA` in `tmp_path`, `mod = load_service_module("meta-ads", "tools.photo_post")`, `mod._now` patched to `NOW`, and on `mod`: `load_meta_ads_config` returning `{"access_token": "tok", "page_id": "999"}`, `get_page_access_token` returning `"page-tok"`, `get_instagram_user_id` returning `"178"`, `check_instagram_publish_access` returning `(True, "ok", "demo")`. `_payload(tmp, platform, **extra)` saves `a.jpg` 1200x900, `b.jpg` 900x1200 and `c.jpg` 1600x900 (Pillow) and returns `{"platform": platform, "jobKey": "job-20260425-0029", "files": [a, b, c], "scheduledTime": SLOT, "caption": CAPTIONS[platform], **({"link": LINK} if platform == "facebook" else {}), **extra}`. `TEXT = "Leaky valve replaced\nNew shutoff valve, no more drips.\nCall 555-010-0199"`; `CAPTIONS = {"facebook": TEXT, "instagram": TEXT + "\n\n#plumber #demoplumbing"}`; `LINK = "https://www.demoplumbing.example/valves?utm_source=facebook&utm_medium=social&utm_campaign=job-posts"`. `_req(payload, approval_id=None)` uses `businessKey="demo-client"`.

```python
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
```

- [ ] **Step 2: Run** `python -m pytest tests/meta_ads/test_photo_post.py`. Expected: FAIL, module missing.
- [ ] **Step 3: Implement** `servers/meta-ads/tools/photo_post.py` and register the MCP tool with `_write_request` and `_run_tool`.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(meta-ads): schedule a photo job post to Facebook or Instagram`

---

### Task 6: The runner publishes photo entries

**Files:**
- Modify: `scripts/run-scheduled-social.py`
- Test: `tests/scripts/test_run_scheduled_social.py`

**Interfaces:**
- Consumes: the queue entry from Task 5; `meta_photo_publish.publish_instagram_photos`, `publish_facebook_photos`, `OutcomeUnknown`; `meta_ads_client.get_page_access_token`; `load_meta_ads_config(organic=True)`.
- Produces:
  - `_publish_instagram_reel_entry(entry)`: today's body of `publish_instagram_entry`, unchanged except `organic=True` on the config load.
  - `publish_instagram_entry(entry)`: calls `publish_instagram_photo_entry` when `entry.get("mediaType") == "photo"`, else `_publish_instagram_reel_entry`.
  - `publish_instagram_photo_entry(entry) -> dict` and `publish_facebook_entry(entry) -> dict`: presign each `imageKeys` item (`expires=VIDEO_URL_TTL_SECONDS`) and call the Task 4 publisher with `entry["postText"]`. `OutcomeUnknown` becomes the runner's `UnknownOutcome` with "<reason>; check the <businessName> Instagram account before re-scheduling this post" (Facebook: "... Facebook Page ...").
  - `publish_facebook_entry` raises `AdsMcpError(retryable=False)` before any Graph call when `mediaType` is not `"photo"` ("Facebook queue entries must be photo posts") or when `str(entry["pageId"]) != str(config["page_id"])` ("... is not the configured Page ...").
  - `PUBLISHERS: dict[str, Publisher]`, module level, used by `main()`: today's four plus `"facebook": publish_facebook_entry`.
  - `_handle_processing`: add `"facebook": "the Facebook Page"` to the stale-claim names.

- [ ] **Step 1: Write the failing tests.**

```python
def _enqueue_photo(platform: str, **extra) -> str:
    account = {"pageId": "999"} if platform == "facebook" else {"igUserId": "178"}
    return media_queue.enqueue({
        "platform": platform, "businessKey": "demo-client", "scheduledAt": (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "videoSha256": "x", "postText": "Leaky valve replaced", "songKey": "job-20260425-0029",
        "jobKey": "job-20260425-0029", "mediaType": "photo", "businessName": "Demo Plumbing",
        "imageKeys": ["images/demo-client/a.jpg", "images/demo-client/b.jpg"], **account, **extra})


@pytest.fixture
def photo_calls(monkeypatch):
    calls = {"instagram": [], "facebook": [], "outcome": None}

    def fake(platform):
        def publish(config, **kw):
            calls[platform].append(kw)
            if calls["outcome"]:
                raise calls["outcome"]
            return {"postId": "p1"}
        return publish

    monkeypatch.setattr(runner, "load_meta_ads_config", lambda **kw: {"access_token": "tok", "page_id": "999"})
    monkeypatch.setattr(runner, "get_page_access_token", lambda config, *, page_id, tool=None: "page-tok")
    monkeypatch.setattr(runner, "publish_instagram_photos", fake("instagram"))
    monkeypatch.setattr(runner, "publish_facebook_photos", fake("facebook"))
    monkeypatch.setattr(runner, "publish_reel", lambda *a, **k: pytest.fail("a photo entry must not use the Reel path"))
    monkeypatch.setattr(media_queue, "presigned_get", lambda key, **kw: f"https://s3.test/{key}")
    return calls


URLS = ["https://s3.test/images/demo-client/a.jpg", "https://s3.test/images/demo-client/b.jpg"]


def test_instagram_photo_entry_is_published_as_photos(fake_s3, photo_calls):
    _enqueue_photo("instagram")
    assert runner.run_once(now=NOW, publishers=runner.PUBLISHERS)["published"] == 1
    assert photo_calls["instagram"] == [{"ig_user_id": "178", "image_urls": URLS, "caption": "Leaky valve replaced"}]


def test_facebook_photo_entry_is_published_with_the_page_token(fake_s3, photo_calls):
    _enqueue_photo("facebook")
    assert runner.run_once(now=NOW, publishers=runner.PUBLISHERS)["published"] == 1
    assert photo_calls["facebook"] == [{"page_id": "999", "access_token": "page-tok", "image_urls": URLS,
                                        "message": "Leaky valve replaced"}]


@pytest.mark.parametrize("extra,text", [({"pageId": "123"}, "configured Page"), ({"mediaType": "video"}, "photo posts")])
def test_facebook_entry_for_another_page_or_media_fails_before_posting(fake_s3, photo_calls, extra, text):
    _enqueue_photo("facebook", **extra)
    runner.run_once(now=NOW, publishers=runner.PUBLISHERS)
    assert photo_calls["facebook"] == [] and text in _states(fake_s3)["failed"][0]["lastError"]


@pytest.mark.parametrize("platform,place", [("instagram", "Demo Plumbing Instagram account"),
                                            ("facebook", "Demo Plumbing Facebook Page")])
def test_unknown_outcome_keeps_the_log_queued(fake_s3, demo_profile, photo_calls, platform, place):   # Review Focus 2
    demo_profile()
    social_ledger.mark("demo-client", song_key="job-20260425-0029", sha256="x", platform=platform, state="queued",
                       scheduled_at="2026-11-12T20:25:00Z", ref="e")
    _enqueue_photo(platform)
    photo_calls["outcome"] = runner.OutcomeUnknown("lost response")
    runner.run_once(now=NOW, publishers=runner.PUBLISHERS)
    [failed] = _states(fake_s3)["failed"]
    assert place in failed["lastError"] and failed["attempts"] == 1
    assert social_ledger.load("demo-client")["songs"]["job-20260425-0029"]["platforms"][platform]["state"] == "queued"


def test_older_runner_fails_closed_on_a_photo_entry(fake_s3, photo_calls):      # Review Focus 1
    entry = {"businessKey": "demo-client", "postText": "x", "mediaType": "photo", "igUserId": "178",
             "imageKeys": ["images/demo-client/a.jpg"]}
    with pytest.raises(KeyError, match="videoKey"):                  # the Reel path is what an old runner runs
        runner._publish_instagram_reel_entry(entry)


def test_publishers_cover_five_platforms():
    assert set(runner.PUBLISHERS) == {"instagram", "tiktok", "youtube", "gbp", "facebook"}
```

`test_publish_instagram_entry_uses_presigned_url` and every other existing test stay unchanged. They pin the El Cuis Reel, TikTok, YouTube and GBP paths.

- [ ] **Step 2: Run** `python -m pytest tests/scripts/test_run_scheduled_social.py`. Expected: the new tests FAIL (`PUBLISHERS` missing).
- [ ] **Step 3: Implement** the dispatcher, the two publishers and `PUBLISHERS`.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(social): runner publishes Facebook and Instagram photo posts`

---

### Task 7: Videos in the job scan, and platform start snapshots for jobs

**Files:**
- Modify: `shared/photo_jobs.py` (`find_new_jobs`), `servers/social/tools/jobs.py` (`find_new_jobs`, `_photo`, `_read_groups`), `servers/social/mcp_server.py` (docstrings of `social_find_new_jobs` and `social_save_job_groups`), `scripts/social-enable-platform.py`
- Test: `tests/shared/test_photo_jobs.py`, `tests/social/test_social_jobs.py`, `tests/scripts/test_social_enable_platform.py`

**Interfaces:**
- Consumes: `social_profile.media_kinds`, `video_platforms`; `social_scan.INSTAGRAM_MAX_BYTES`.
- Produces:
  - `photo_jobs.video_key(captured: datetime) -> str`: `"video-YYYYMMDD-HHMM"` in UTC.
  - `find_new_jobs(...)` result gains `"videos": [...]` (always present). Each item: `{"videoKey": str, "file": str, "sha256": str, "capturedAt": iso str, "captureSource": str, "bytes": int, "missingPlatforms": [str], "instagramTooLarge": bool, "nearJobKey": str | None}`, oldest first.
  - `enable_platform(..., backfill: bool = False)` and CLI flag `--backfill`: the snapshot's `excludeSongs` is `[]`, so earlier jobs and videos are offered to the new platform. The default is unchanged.

Scan rules:
1. Videos are items only when `"videos"` is a media kind of the profile. Otherwise they stay in `skipped` with today's reason, and `videos` is `[]`.
2. Top-level `.mp4` and `.mov` files only. Same content twice counts once. A hash in the manifest's `dropped` is hidden. A capture time (`capture_time`) before `baselineCutoff` adds to `baselineCount`.
3. Key: the posting-log record that holds the hash, else `video_key(captured)`, moved forward a minute at a time while another video or record has that key.
4. `missingPlatforms` = `video_platforms(profile)` minus platforms `queued` in a log record that holds the hash, minus platforms of queue entries with that `videoSha256`, minus platforms whose `platformStarts[...]["excludeSongs"]` holds the key. A video with nothing missing is left out.
5. `nearJobKey`: the job with a photo taken within `jobGapMinutes` of the video (the closest one), else `None`.
6. Jobs: a platform whose `platformStarts[...]["excludeSongs"]` holds the job key is no longer in that job's `missingPlatforms`.

Tools:
- `social_find_new_jobs` summary becomes `"<n> job(s) with <m> photo(s) and <v> video(s) to post."`.
- `social_save_job_groups`: a `dropped` path may also be a `.mp4` or `.mov` file directly in the Ready folder. Job `files` stay images only.

- [ ] **Step 1: Write the failing tests.** In `tests/shared/test_photo_jobs.py`, with `BOTH = {**PROFILE, "platforms": ["gbp", "facebook", "instagram"], "media": ["photo-jobs", "videos"], "videoPlatforms": ["facebook", "instagram"]}` and `_video(folder, name, data=b"v")` writing bytes:

```python
def test_videos_are_items_for_a_client_that_posts_videos(tmp_path):
    _photo(tmp_path, "PXL_20260425_002948011.jpg")
    _video(tmp_path, "PXL_20260425_004000000.mp4", b"v1"); _video(tmp_path, "PXL_20260601_120000000.mov", b"v2")
    r = photo_jobs.find_new_jobs(BOTH, EMPTY, folder=str(tmp_path))
    assert [(v["videoKey"], v["missingPlatforms"], v["nearJobKey"], v["instagramTooLarge"]) for v in r["videos"]] == [
        ("video-20260425-0040", ["facebook", "instagram"], "job-20260425-0029", False),
        ("video-20260601-1200", ["facebook", "instagram"], None, False)]
    assert r["skipped"] == [] and r["jobs"][0]["missingPlatforms"] == ["gbp", "facebook", "instagram"]
    assert photo_jobs.find_new_jobs(PROFILE, EMPTY, folder=str(tmp_path))["videos"] == []     # photo-only profile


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
```

In `tests/social/test_social_jobs.py`:

```python
def test_a_video_can_be_dropped_and_the_summary_counts_videos(env, demo_profile):
    demo_profile(readyFolder=str(env["folder"]))
    clip = env["folder"] / "PXL_20260425_004000000.mp4"; clip.write_bytes(b"v")
    r = env["mod"].find_new_jobs(_req(key="demo-client"), None)
    assert "1 video(s)" in r["summary"] and len(r["data"]["videos"]) == 1
    env["mod"].save_job_groups(_req({"jobs": [], "dropped": [str(clip)]}, key="demo-client"), None)
    assert env["mod"].find_new_jobs(_req(key="demo-client"), None)["data"]["videos"] == []
```

In `tests/scripts/test_social_enable_platform.py` (reuse the file's setup for the ledger and profile path):

```python
def test_backfill_leaves_the_snapshot_empty(fake_s3, social_profile_dir):
    # same arrangement as test_enable_platform_snapshots_ledger_and_pending_queue
    updated = mod.enable_platform(path, "el-cuis", "youtube", now=NOW, backfill=True)
    assert updated["platformStarts"]["youtube"]["excludeSongs"] == [] and "youtube" in updated["platforms"]
```

- [ ] **Step 2: Run** the three files. Expected: the new tests FAIL (`KeyError: 'videos'`; unexpected keyword `backfill`).
- [ ] **Step 3: Implement.** `shared/social_scan.py` is not touched.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass. The existing scan tests (photo-only profile: videos stay `skipped`) and the three existing enable-platform tests pin today's behaviour.
- [ ] **Step 5: Commit** `feat(social): job scan returns videos and honours platform start snapshots`

---

### Task 8: Video tools log under the capture-time key

**Files:**
- Modify: `shared/job_post.py`, `servers/meta-ads/tools/instagram.py` (`schedule_instagram_reel`), `servers/meta-ads/tools/publish.py` (`schedule_page_reel`, `schedule_page_video`, `_mark_facebook`), `servers/meta-ads/mcp_server.py` (three tools gain `post_key`)
- Test: `tests/shared/test_job_post.py`, `tests/meta_ads/test_instagram.py`, `tests/meta_ads/test_publish.py`

**Interfaces:**
- Consumes: `videoKey` from Task 7; `job_post.POST_KEY_RE`, `duplicate_checks`; `caption_rules.check_blocked_cities`; `social_ledger.run_and_mark(key=)`.
- Produces:
  - `job_post.post_key(profile: dict | None, payload: dict, tool: str) -> str | None`: returns `payload["postKey"]` after checking it against `POST_KEY_RE`. Raises `scheduling.invalid` when the profile posts photo jobs and `postKey` is missing ("postKey is required for this business: pass the videoKey from social_find_new_jobs"), or when `postKey` is given and the profile is missing or does not post photo jobs ("postKey is not used for this business").
  - MCP parameter `post_key: str | None = None` on `meta_ads_schedule_instagram_reel`, `meta_ads_schedule_page_reel`, `meta_ads_schedule_page_video` (payload key `postKey`). Description: "The videoKey from social_find_new_jobs. Only for clients that post photo jobs."
  - With a key, each of the three tools: adds `duplicate_checks(business_key, key, {sha}, platform=..., label="Instagram" | "Facebook")` to its rule checks and logs under `key` (`run_and_mark(..., key=key)`).
  - For any profile with a non-empty `blockedCities`, the three tools add `check_blocked_cities(profile, <caption or description>)`.
  - Queue entries and Graph requests keep today's shape. Without `postKey` nothing changes.

Spec section 3 also asks that video tools never fall back to El Cuis text. The Meta video tools have no such fallback: the caption comes from the call and its rules from the profile. The only El Cuis text is in the runner's GBP video path, which already refuses any other business without a `linkLine`, and Task 2 keeps the GBP video tool closed to clients that do not list `gbp` in `videoPlatforms`. Nothing more to build.

- [ ] **Step 1: Write the failing tests.** `VIDEO_CAPTION = "Drain cleared in Springfield\nCall 555-010-0199\nhttps://demoplumbing.example/\n\n#plumber #demoplumbing"` (it passes `check_caption` for the demo profile).

```python
# tests/shared/test_job_post.py
def test_post_key_is_required_only_for_photo_job_clients():
    demo, songs = {"media": ["photo-jobs", "videos"]}, {"platforms": ["instagram"]}
    assert job_post.post_key(demo, {"postKey": "video-20260425-0040"}, "t") == "video-20260425-0040"
    assert job_post.post_key(songs, {}, "t") is None and job_post.post_key(None, {}, "t") is None
    for profile, payload in ((demo, {}), (demo, {"postKey": "Reloj"}), (songs, {"postKey": "video-20260425-0040"})):
        with pytest.raises(AdsMcpError):
            job_post.post_key(profile, payload, "t")


# tests/meta_ads/test_instagram.py
def _demo_payload(tmp_path, **extra):
    f = tmp_path / "PXL_20260425_004000000.mp4"; f.write_bytes(b"clip")
    return {"filePath": str(f), "scheduledTime": "2026-11-12T18:00:00", "caption": VIDEO_CAPTION,
            "postKey": "video-20260425-0040", **extra}


def test_video_is_logged_under_its_post_key_and_not_offered_twice(ig_env, demo_profile, tmp_path):   # Review Focus 4
    demo_profile()
    req = lambda approval=None: ToolRequest(businessKey="demo-client", approvalId=approval, payload=_demo_payload(tmp_path))
    dry = instagram.schedule_instagram_reel(req(), None)
    assert all(c["passed"] for c in dry["ruleChecks"])
    instagram.schedule_instagram_reel(req(dry["approvalId"]), None)
    assert list(social_ledger.load("demo-client")["songs"]) == ["video-20260425-0040"]
    again = instagram.schedule_instagram_reel(req(), None)
    assert not next(c for c in again["ruleChecks"] if c["rule"] == "job-not-queued")["passed"]


def test_post_key_is_required_for_a_photo_job_client(ig_env, demo_profile, tmp_path):
    demo_profile()
    payload = _demo_payload(tmp_path); del payload["postKey"]
    with pytest.raises(AdsMcpError, match="postKey"):
        instagram.schedule_instagram_reel(ToolRequest(businessKey="demo-client", payload=payload), None)


def test_blocked_city_blocks_a_reel(ig_env, demo_profile, tmp_path):
    demo_profile()
    payload = _demo_payload(tmp_path, caption=VIDEO_CAPTION.replace("Springfield", "Springfield and Capital City"))
    r = instagram.schedule_instagram_reel(ToolRequest(businessKey="demo-client", payload=payload), None)
    assert not next(c for c in r["ruleChecks"] if c["rule"] == "blocked-city")["passed"]


def test_el_cuis_reel_rules_and_log_key_are_unchanged(ig_env, social_profile_dir, tmp_path):        # El Cuis pin
    payload = _payload(tmp_path, caption=GOOD)
    dry = instagram.schedule_instagram_reel(_req(payload), None)
    assert [c["rule"] for c in dry["ruleChecks"]] == ["instagram-linked", "schedule-window", "caption-hook",
                                                      "caption-https-link", "caption-hashtags", "caption-city", "phone"]
    instagram.schedule_instagram_reel(_req(payload, dry["approvalId"]), None)
    assert list(social_ledger.load("el-cuis")["songs"]) == ["reel"]
    with pytest.raises(AdsMcpError, match="postKey"):
        instagram.schedule_instagram_reel(_req({**payload, "postKey": "video-20260425-0040"}), None)
```

In `tests/meta_ads/test_publish.py`, the same four tests for `schedule_page_reel` (and the log-key and refusal tests for `schedule_page_video`), with `description` in place of `caption`, the file's `reel_env` and `fixed_now` fixtures, and the El Cuis rule list `["page-is-configured", "schedule-window", "caption-hook", "caption-https-link", "caption-hashtags", "caption-city", "phone"]`.

- [ ] **Step 2: Run** the three files. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `_mark_facebook` gains `key: str | None = None` and passes it on.
- [ ] **Step 4: Run** `python -m pytest`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(meta-ads): video posts of photo-job clients are logged under their own key`

---

### Task 9: The generic skill, the onboarding checklist, and a cross-tool test

**Files:**
- Create: `.claude/skills/schedule-posts/SKILL.md`, `docs/SOCIAL_CLIENT_ONBOARDING.md`, `tests/social/test_multi_client_flow.py`
- Modify: `.claude/skills/schedule-rnr-posts/SKILL.md` (replace the body with a pointer), `docs/CREDENTIALS_AND_TROUBLESHOOTING.md` (section 10), `CLAUDE.md` (one row in the Docs table)
- Do not touch: `.claude/skills/schedule-social/SKILL.md`

**Interfaces:**
- Consumes: every tool from Tasks 2 to 8, plus `social_next_open_slots`, `social_get_posting_log`, `social_save_job_groups`, `gbp_schedule_photo_post`, `meta_ads_list_scheduled_social`, `meta_ads_cancel_scheduled_social`, `meta_ads_list_scheduled_page_videos`, and the read tools of Search Console, GA4 and Google Ads.

- [ ] **Step 1: Write the cross-tool test** `tests/social/test_multi_client_flow.py`, modelled on `tests/social/test_photo_job_flow.py`. Arrange: `demo_profile(readyFolder=<tmp Ready>)`; two 1200x900 JPEGs `PXL_20260425_002948011.jpg` and `PXL_20260425_003100000.jpg` and one `PXL_20260425_004000000.mp4` in the folder; the Meta tool module patched as in Task 5; the GBP tool with `_now` patched.

```python
def test_one_job_goes_to_three_platforms_with_only_this_clients_text(...):
    scan = lambda: social.find_new_jobs(_req(), None)["data"]
    [job] = scan()["jobs"]
    assert job["missingPlatforms"] == ["gbp", "facebook", "instagram"] and len(scan()["videos"]) == 1
    _execute(gbp.schedule_photo_post, {"filePath": files[0], "jobFiles": files, "jobKey": job["jobKey"],
                                       "scheduledTime": SLOT, "summary": GBP_TEXT, "link": GBP_LINK})
    for platform in ("facebook", "instagram"):
        _execute(meta.schedule_photo_post, {"platform": platform, "jobKey": job["jobKey"], "files": files,
                                            "scheduledTime": SLOT, "caption": CAPTIONS[platform],
                                            **({"link": LINK} if platform == "facebook" else {})})
    after = scan()
    assert after["jobs"] == [] and after["videos"][0]["missingPlatforms"] == ["facebook", "instagram"]
    entries = media_queue.list_entries(states=("pending",), business_key="demo-client")
    assert sorted(e["platform"] for e in entries) == ["facebook", "gbp", "instagram"]
    assert len({e["scheduledAt"] for e in entries}) == 1                       # one slot for the job
    blob = json.dumps(entries)
    assert not any(other in blob for other in ("mariachielcuis", "626-922-0091", "rnrelectrician", "818-430-4020"))

    counts = runner.run_once(now=DUE, publishers={**fake_publishers})          # record entries, post nothing
    assert counts["published"] == 3 and counts["failed"] == 0
```

`_execute(fn, payload)` is a dry run followed by the same call with the `approvalId`, asserting `executed`.

- [ ] **Step 2: Run** `python -m pytest tests/social/test_multi_client_flow.py`. Expected: PASS if Tasks 1 to 8 are right. A failure here is a defect in an earlier task: fix it there, with a test in that task's file.

- [ ] **Step 3: Write `.claude/skills/schedule-posts/SKILL.md`.** Front matter: `name: schedule-posts`; description: "Use when the user asks to schedule social posts for a client other than El Cuis, names a business key (for example `schedule-posts rnr-electrician`), or asks to queue job photos or videos to Google Business Profile, Facebook or Instagram. Reads the client's profile, finds new photo jobs and videos in the Ready folder, writes captions from what the media shows, assigns slots, and queues posts after one batch approval." Body, in the checklist style of the current `schedule-rnr-posts` skill. Carry over its steps and rules, with these changes:

  - **Argument.** The business key. If none is given, ask. El Cuis (`el-cuis`) still uses `schedule-social`.
  - **Hard rules.** Keep every hard rule of `schedule-rnr-posts`, worded for any client:
    - Nothing is queued before one batch approval.
    - Use only the platforms in the profile's `platforms`. Videos go only to `videoPlatforms`. Never call a schedule tool for a platform the profile does not list, even if asked. Say it is not set up for this client.
    - One post first on a newly connected platform. Queue exactly one post on that platform and stop until the user has seen it there.
    - Before the first execute on a platform, ask the user to confirm the deploy checklist in `docs/SOCIAL_CLIENT_ONBOARDING.md`.
    - Never state a fact that is not visible in the media and that the user did not give.
    - Captions name only `serviceCities`. Never use a `blockedCities` name.
    - Use only the phone in the profile. Write in the profile's `language`. If `language`, `displayName` or `phone` is missing, stop and say which.
    - Ads tools are read-only. Follow the client's protected rules in CLAUDE.md.
    - A failed data tool is reported and skipped.
  - **1. Load context.** Read `social/profiles/<key>.json` and `servers/content-agent/brands/<key>.md`. If either is missing, stop and point to the onboarding checklist. Note `platforms`, `media`, `videoPlatforms`, `language`.
  - **2. Failed posts, then scan.** `meta_ads_list_scheduled_social(business_key, states=["failed"])` lists failed queue entries for every platform. Handle them as in the RnR skill, per platform. Then `social_find_new_jobs(business_key, previews=true)`. It returns `jobs` and `videos`. Nothing in either: say so and stop.
  - **3. Look at the media.** Photos as in the RnR skill. Also choose the photo order for Facebook and Instagram, cover first, at most 10. Photos past 10 are logged with the job and not shown. For a video, ask the user what it shows unless the file name or the user already says. If `instagramTooLarge` is true, leave Instagram out for that video and say so.
  - **4. Demand data.** As in the RnR skill, with the client's own site. UTM source is the platform: `gbp`, `facebook` or `instagram`.
  - **5. Slots.** `social_next_open_slots`. One job takes one slot for all its platforms. A job that is already queued on one platform and is offered for the others takes a new open slot. A video takes its own slot. Do not put a video on the same day as the job in its `nearJobKey`.
  - **6. Write the text, per platform.**
    - Google: as in the RnR skill. No phone, no link in the text.
    - Facebook photo post: hook, 2 or 3 lines, the phone if wanted. No link in the text. Pass the page as `link`. The tool adds it as the last line.
    - Instagram photo post: hook, 2 or 3 lines, the phone if wanted, no link, and the last line is hashtags that include every `alwaysHashtags` entry.
    - Reels (Facebook and Instagram): one caption with the hook, a service city, the phone, an https link to the client's site and hashtags. The video tools require all of these.
  - **7. Dry-run every post on every missing platform.**
    - Google photo: `gbp_schedule_photo_post(...)` as in the RnR skill.
    - Facebook or Instagram photo: `meta_ads_schedule_photo_post(business_key, platform, job_key, files=<photos to show, cover first>, scheduled_time, caption, link=<Facebook only>, job_city=<only if the user gave it>, job_files=<all kept photos>)`. Read every image in `photoPaths` and show them. For Instagram, say when photos were padded.
    - Reels: `meta_ads_schedule_instagram_reel(business_key, file_path, scheduled_time, caption, post_key=<videoKey>)` and `meta_ads_schedule_page_reel(business_key, scheduled_time, description=<caption>, file_path=<file>, post_key=<videoKey>)`.
    - List the blocking rules of each tool. Never change a key, a photo list or a caption only to get past a rule. Show the message and ask.
  - **8. Batch preview, 9. Save the grouping, 10. Execute.** As in the RnR skill. One block per job or video, with one text per platform. Dropped videos go in `dropped` too.
  - **11. Results.** As in the RnR skill. An unknown outcome names the place to check: the Business Profile, the Facebook Page or the Instagram account.
  - **12. Finish.** Queue posts go out within 30 minutes of the slot. Facebook Reels are held by Facebook and go out at the slot.
  - **Cancelling.** Queue posts (Google, Instagram, Facebook photo posts): `meta_ads_cancel_scheduled_social` or `gbp_cancel_social_post`, dry run first. A scheduled Facebook Reel is listed by `meta_ads_list_scheduled_page_videos`; there is no cancel tool for it, so the user removes it in Meta Business Suite.

- [ ] **Step 4: Replace the body of `.claude/skills/schedule-rnr-posts/SKILL.md`** (keep its front matter) with: "RnR Electrician uses the generic skill. Run `schedule-posts` with the business key `rnr-electrician` and follow it. RnR rules that the generic skill does not know: the phone is 818-430-4020 and the 626 number is never used; never touch the Pasadena-San Marino campaign, the NoHo EV Charge ad group, the RnR keywords or geo targeting (CLAUDE.md)."

- [ ] **Step 5: Write `docs/SOCIAL_CLIENT_ONBOARDING.md`.** Sections:
  1. **What you need.** `clients/<key>.json` with each platform enabled and its ids. One secret per platform at `/ads-mcp/<key>/<platform>/config`. For Facebook and Instagram follow `docs/META_CLIENT_ONBOARDING_RUNBOOK.md` (Organic Posting Access); the Meta secret needs `access_token`, `page_id`, and `app_secret`, `instagram_user_id`, `api_version` when known. No ad account is needed for posting.
  2. **The profile.** A table of every key of `social/profiles/<key>.json` with its meaning and an example: `businessKey`, `displayName`, `websiteDomain`, `phone`, `language`, `serviceCities`, `blockedCities`, `alwaysHashtags`, `hookMaxChars`, `readyFolder`, `baselineCutoff`, `platforms`, `media`, `videoPlatforms`, `jobGapMinutes`, `gbpLanguage`, `slots`, `platformStarts`. State the rules: a platform not in `platforms` is refused; `media` is `"videos"`, `"photo-jobs"` or both; a client that posts photo jobs can post videos to Facebook and Instagram only.
  3. **The brand file.** `servers/content-agent/brands/<key>.md`: voice, key messages, rules.
  4. **Adding a platform to a client that already posts.** `python scripts/social-enable-platform.py --business-key <key> --platform <platform> --dry-run`, then without `--dry-run`. Without `--backfill`, posts already scheduled are never offered to the new platform. With `--backfill` they are offered again in new slots.
  5. **Deploy checklist before the first post on a platform.** The repo tree on EC2 matches the commit (hash check, CREDENTIALS doc section 5), including `scripts/run-scheduled-social.py`, `shared/` and the profile. The client file on EC2 has the platform enabled. EC2 can read the secret. A read call works (`meta_ads_get_organic_insights` for Meta). Then one test post per platform, and wait until the owner sees it.
  6. **What happens if EC2 is behind.** A photo entry fails with an error and posts nothing. A Facebook entry fails with "no publisher for platform 'facebook'". An Instagram photo entry fails with `KeyError: 'videoKey'` and stays logged as queued.

- [ ] **Step 6: Update the docs.** In `docs/CREDENTIALS_AND_TROUBLESHOOTING.md` section 10: the flow now runs through `.claude/skills/schedule-posts/SKILL.md`; Facebook and Instagram stay off for RnR until the steps in `docs/META_CLIENT_ONBOARDING_RUNBOOK.md` are done; the local `meta-ads` server needs Pillow for photo posts; link to `docs/SOCIAL_CLIENT_ONBOARDING.md`. In `CLAUDE.md`, add the Docs table row: `docs/SOCIAL_CLIENT_ONBOARDING.md` | "Adding a client to social posting: client file, secrets, profile keys, brand file, deploy checklist".

- [ ] **Step 7: Check the text.** Run `grep -n "—" .claude/skills/schedule-posts/SKILL.md .claude/skills/schedule-rnr-posts/SKILL.md docs/SOCIAL_CLIENT_ONBOARDING.md`. Expected: no output. Run `git diff --stat main -- social/profiles/el-cuis.json .claude/skills/schedule-social/SKILL.md shared/social_scan.py shared/instagram_publish.py`. Expected: no output.

- [ ] **Step 8: Run** `python -m pytest`. Expected: all pass, more than 727 tests.

- [ ] **Step 9: Live read-only check of the scan** (posts nothing, writes nothing; the live RnR profile is still photo-only, so videos stay skipped):

```bash
python -c "from shared import photo_jobs; from shared.social_profile import load_profile; r = photo_jobs.find_new_jobs(load_profile('rnr-electrician'), {'songs': {}}); print(len(r['jobs']), 'jobs;', len(r['videos']), 'videos;', len(r['skipped']), 'skipped')"
```

Expected: about 33 jobs, 0 videos, 3 skipped. Report the real numbers.

- [ ] **Step 10: Commit** `feat(social): generic schedule-posts skill and client onboarding checklist`

- [ ] **Step 11: Hand back.** Do not deploy and do not queue a post. Report the branch, the test count, the scan numbers, and the section below.

---

## After this plan (needs the user)

None of this is a task for an implementer. Each write below needs a dry-run plan and the user's approval first (CLAUDE.md rules 7, 8 and 10).

1. **Deploy the code first.** El Cuis has posts queued. Deploy between runner ticks and away from an El Cuis slot (Tue and Thu 7 PM, weekends 10 AM and 5 PM Pacific): `bash scripts/deploy.sh`. Then compare hashes as in CREDENTIALS doc section 5 for `scripts/run-scheduled-social.py`, `shared/runtime_config.py` and `shared/meta_photo_publish.py`. Check the next El Cuis post goes out.
2. **The user connects RnR in Meta.** In Meta Business Settings, add the RnR Page (id 61563439975837) and @rnr_sparky, make @rnr_sparky a professional account linked to the Page, and assign both to the agency System User with content permissions. Steps are in `docs/META_CLIENT_ONBOARDING_RUNBOOK.md`, Organic Posting Access.
3. **Verify, read-only.** Run where the El Cuis Meta secret is readable (on EC2: `cd /opt/ads-mcp && .venv/bin/python -c "..."`). It prints the Page name, the linked Instagram id and `True`; it prints no token:

```bash
python -c "from shared.runtime_config import load_meta_ads_config as L; from shared.meta_ads_client import _graph_request as G, get_page_access_token as T; c = L(business_key='el-cuis', organic=True); print(G(c, 'GET', '61563439975837', params={'fields': 'name,instagram_business_account'})); print(bool(T(c, page_id='61563439975837')))"
```

   If the Page id from the Facebook URL is not the Graph Page id, list the Pages the token sees with `G(c, 'GET', 'me/accounts', params={'fields': 'id,name,instagram_business_account'})` and use the id shown there.
4. **Store the RnR Meta secret.** The user creates `/ads-mcp/rnr-electrician/meta-ads/config` in Secrets Manager (us-east-1) from a file outside the repo, with `access_token`, `app_id`, `app_secret`, `api_version` (same values as the El Cuis secret) and RnR's `page_id` and `instagram_user_id`: `aws secretsmanager create-secret --name /ads-mcp/rnr-electrician/meta-ads/config --secret-string file://<path outside the repo>`. Delete the file afterwards.
5. **Enable Meta for RnR.** In `clients/rnr-electrician.json` set `"meta-ads": { "enabled": true }`. Commit it.
6. **Switch the profile on.** `python scripts/social-enable-platform.py --business-key rnr-electrician --platform facebook --backfill --dry-run`, then without `--dry-run`, then the same for `instagram`. `--backfill` is what the spec asks for: jobs already posted to Google are offered to Facebook and Instagram. Then edit `social/profiles/rnr-electrician.json` by hand: `"media": ["photo-jobs", "videos"]`, `"videoPlatforms": ["facebook", "instagram"]`, `"language": "en"`. Run `python -m pytest tests/shared/test_live_social_profiles.py`. Commit.
7. **Local servers.** Check Pillow in the Python that runs the local `meta-ads` server (`python -c "import PIL; print(PIL.__version__)"`). Reconnect `meta-ads`, `social` and `gbp` (`/mcp`).
8. **Deploy again** (profile and client file), hash check, then prove the link with a read: `meta_ads_get_organic_insights(business_key="rnr-electrician")`.
9. **First posts, one at a time.** Run `schedule-posts rnr-electrician`. Queue one Facebook photo post and wait until the user sees it on the Page. Then one Instagram photo post. Then one Reel on each. Only then a normal batch. Record the result in `docs/META_CLIENT_ONBOARDING_RUNBOOK.md` (Known client accounts) and CREDENTIALS doc section 10.
