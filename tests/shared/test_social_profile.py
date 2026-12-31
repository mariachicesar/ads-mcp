"""Which client posts which media to which platform, read from the social profile."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shared import social_profile

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "social_profiles"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


EL_CUIS = _read(ROOT / "social" / "profiles" / "el-cuis.json")
RNR = _read(FIXTURES / "rnr-electrician.json")
DEMO = _read(FIXTURES / "demo-client.json")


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
    problem = social_profile.platform_problem(profile, platform, media)
    assert word in problem
    assert profile["businessKey"] in problem


def test_platform_problem_allows():
    assert social_profile.platform_problem(DEMO, "facebook", "videos") is None
    assert social_profile.platform_problem(DEMO, "instagram", "photo-jobs") is None
    assert social_profile.platform_problem(RNR, "gbp", "photo-jobs") is None
    assert social_profile.platform_problem(None, "tiktok", "videos") is None


def test_demo_profile_fixture_writes_the_overrides(demo_profile):
    written = demo_profile(platforms=["gbp"])

    assert written == {**DEMO, "platforms": ["gbp"]}
    assert social_profile.load_profile("demo-client") == written


def test_platform_problem_rejects_unknown_media():
    for profile in (DEMO, None):
        with pytest.raises(ValueError, match="media"):
            social_profile.platform_problem(profile, "facebook", "video")
