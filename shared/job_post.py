"""Checks shared by the tools that schedule a job's photos or video."""

from __future__ import annotations

import os
import re
from typing import Any

from shared import media_queue, scheduling, social_ledger
from shared.caption_rules import check_blocked_cities, check_own_phone
from shared.photo_jobs import IMAGE_EXTENSIONS, entry_is_for_job, job_records
from shared.responses import build_rule_check
from shared.social_profile import media_kinds

JOB_KEY_RE = re.compile(r"job-\d{8}-\d{4}")
POST_KEY_RE = re.compile(r"(job|video)-\d{8}-\d{4}")
VIDEO_KEY_RE = re.compile(r"video-\d{8}-\d{4}")


def photo_path(value: Any, name: str, tool: str) -> str:
    path = str(value)
    if not os.path.isfile(path):
        raise scheduling.invalid(f"{name} {path} does not exist or is not a file.", tool)
    if os.path.splitext(path)[1].lower() not in IMAGE_EXTENSIONS:
        raise scheduling.invalid(f"{name} {path} must be one of {list(IMAGE_EXTENSIONS)}.", tool)
    return path


def duplicate_checks(business_key: str, key: str, shas: set[str], *, platform: str,
                     label: str) -> list[dict[str, Any]]:
    """The "job-not-queued" and "job-key" rules: this job and its files are not already posted or logged elsewhere.

    platform is the ledger and queue platform to look at; label is its name in the messages.
    """
    records = job_records(social_ledger.load(business_key)["songs"], key, shas)
    found = []
    for record_key, record in records.items():
        logged = record.get("platforms", {}).get(platform, {})
        if logged.get("state") == "queued":
            found.append(f"{record_key} is logged as queued for {logged.get('scheduledAt')} "
                         f"(entry {logged.get('ref')})")
    for entry in media_queue.list_entries(states=("pending", "processing"), business_key=business_key,
                                          platform=platform):
        if entry_is_for_job(entry, key, shas):
            found.append(f"queue entry {entry.get('id')} is {entry['_state']} for {entry.get('scheduledAt')}")
    others = [k for k in records if k != key]
    return [
        build_rule_check(rule="job-not-queued", passed=not found, severity="blocking" if found else "info",
                         message=("This job is already scheduled or posted: " + "; ".join(found) + "." if found else
                                  f"The job has no queued or posted {label} post.")),
        build_rule_check(rule="job-key", passed=not others, severity="blocking" if others else "info",
                         message=(f"photo already logged under {', '.join(others)}." if others else
                                  "No photo of the job is logged under another job.")),
    ]


def post_key(profile: dict | None, payload: dict[str, Any], tool: str) -> str | None:
    """The payload's postKey: required for a client that posts photo jobs, refused for any other."""
    key = payload.get("postKey")
    photo_jobs = profile is not None and "photo-jobs" in media_kinds(profile)
    if key is None:
        if photo_jobs:
            raise scheduling.invalid(
                "postKey is required for this business: pass the videoKey from social_find_new_jobs.", tool)
        return None
    if not photo_jobs:
        raise scheduling.invalid("postKey is not used for this business.", tool)
    if not VIDEO_KEY_RE.fullmatch(str(key)):
        raise scheduling.invalid(f"postKey {key!r} is not a videoKey (video-YYYYMMDD-HHMM).", tool)
    return str(key)


def video_checks(profile: dict | None, business_key: str, key: str | None, sha: str | None, text: str, *,
                 platform: str, label: str) -> list[dict[str, Any]]:
    """The video tools' extra rules: no blocked city in the text and, with a postKey, no other phone number
    and no duplicate post. With a postKey, `text` must be everything the tool publishes."""
    checks = []
    if profile is not None and profile.get("blockedCities"):
        checks.append(check_blocked_cities(profile, text))
    if key:
        checks.append(check_own_phone(profile, text))
        checks.extend(duplicate_checks(business_key, key, {sha}, platform=platform, label=label))
    return checks
