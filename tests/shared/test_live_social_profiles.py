"""The live profiles in social/profiles must stay loadable and well-formed.

Other tests use a frozen copy (tests/fixtures/social_profiles), so this is the only
check on the real files.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shared import social_ledger, social_profile

LIVE_DIR = Path(__file__).resolve().parents[2] / "social" / "profiles"


@pytest.mark.parametrize("path", sorted(LIVE_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_live_profile_is_well_formed(path):
    profile = json.loads(path.read_text(encoding="utf-8"))

    assert profile["businessKey"] == path.stem
    assert profile["platforms"] and set(profile["platforms"]) <= set(social_ledger.PLATFORMS)
    assert profile["phone"] and profile["serviceCities"] and profile["slots"]
    for platform in profile.get("platformStarts", {}):
        assert platform in profile["platforms"]
    kinds = social_profile.media_kinds(profile)                       # raises on an unknown kind
    assert set(profile.get("videoPlatforms", [])) <= set(profile["platforms"])
    assert "videoPlatforms" not in profile or "videos" in kinds


def test_rnr_live_profile_writes_english():
    profile = json.loads((LIVE_DIR / "rnr-electrician.json").read_text(encoding="utf-8"))

    assert profile.get("language") == "en"


def test_rnr_live_profile_posts_photos_everywhere_and_videos_to_meta_only():
    profile = json.loads((LIVE_DIR / "rnr-electrician.json").read_text(encoding="utf-8"))

    assert profile["platforms"] == ["gbp", "facebook", "instagram"]
    allowed = {kind: [p for p in social_ledger.PLATFORMS if social_profile.platform_problem(profile, p, kind) is None]
               for kind in ("photo-jobs", "videos")}
    assert set(allowed["photo-jobs"]) == {"gbp", "facebook", "instagram"}
    assert set(allowed["videos"]) == {"facebook", "instagram"}
