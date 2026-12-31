import pytest

from shared import job_post, media_queue, social_ledger
from shared.errors import AdsMcpError
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)

KEY = "job-20260425-0029"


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


def test_post_key_is_required_only_for_photo_job_clients():
    demo, songs = {"media": ["photo-jobs", "videos"]}, {"platforms": ["instagram"]}
    assert job_post.post_key(demo, {"postKey": "video-20260425-0040"}, "t") == "video-20260425-0040"
    assert job_post.post_key(songs, {}, "t") is None and job_post.post_key(None, {}, "t") is None
    for profile, payload in ((demo, {}), (demo, {"postKey": "Reloj"}), (songs, {"postKey": "video-20260425-0040"}),
                             (None, {"postKey": "video-20260425-0040"})):
        with pytest.raises(AdsMcpError):
            job_post.post_key(profile, payload, "t")
