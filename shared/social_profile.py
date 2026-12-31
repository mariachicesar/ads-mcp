from __future__ import annotations

import json
import os
import re
from pathlib import Path

_DEFAULT_DIR = Path(__file__).resolve().parent.parent / "social" / "profiles"
MEDIA_KINDS = ("videos", "photo-jobs")


def _profiles_dir() -> Path:
    override = os.environ.get("ADS_MCP_SOCIAL_PROFILES_DIR")
    return Path(override) if override else _DEFAULT_DIR


def load_profile(business_key: str) -> dict | None:
    """Load a social profile by business key; None if missing."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", business_key or ""):
        return None
    path = _profiles_dir() / f"{business_key}.json"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def media_kinds(profile: dict) -> tuple[str, ...]:
    """What this client posts. A profile without `media` posts videos."""
    media = profile.get("media", "videos")
    kinds = tuple(media) if isinstance(media, list) else (media,)
    unknown = [kind for kind in kinds if kind not in MEDIA_KINDS]
    if unknown:
        raise ValueError(f"media must be one of {MEDIA_KINDS}, got {unknown}")
    return kinds


def video_platforms(profile: dict) -> list[str]:
    """Where this client's videos go: `platforms`, narrowed by `videoPlatforms`."""
    if "videos" not in media_kinds(profile):
        return []
    platforms = profile["platforms"]
    allowed = profile.get("videoPlatforms", platforms)
    return [platform for platform in platforms if platform in allowed]


def platform_problem(profile: dict | None, platform: str, media: str) -> str | None:
    """Why this client may not post this media to this platform; None when it may.

    A business without a profile is not restricted.
    """
    if media not in MEDIA_KINDS:
        raise ValueError(f"media must be one of {MEDIA_KINDS}, got {media!r}")
    if profile is None:
        return None
    key = profile.get("businessKey")
    kinds = media_kinds(profile)
    if media == "photo-jobs" and media not in kinds:
        return f"{key} does not post photo jobs."
    if media == "videos" and media not in kinds:
        return f"{key} posts photo jobs, not videos."
    if platform not in profile["platforms"]:
        return f"{platform} is not in platforms of the social profile for {key}."
    if media == "videos":
        if platform not in video_platforms(profile):
            return f"{key} does not post videos to {platform} (videoPlatforms)."
        # Videos of a photo-job client are keyed by capture time; only the Meta video tools support that.
        if "photo-jobs" in kinds and platform not in ("facebook", "instagram"):
            return f"{key}: videos of a photo-job client can go to facebook and instagram only."
    return None
