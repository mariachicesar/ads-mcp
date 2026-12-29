"""Scheduled Google Business Profile posts for photo jobs, through the S3 media queue.

The photo sibling of social_post.py. The dry run prepares the cover photo (upright,
no metadata, resized) in the photo cache so the user can look at it first. Execute
uploads that JPEG and enqueues a "gbp" entry for scripts/run-scheduled-social.py,
and logs every photo of the job in the posting log. Nothing here calls Google.
"""

from __future__ import annotations

import os
import re
from typing import Any

from shared import media_queue, photo_prepare, scheduling, social_ledger
from shared.caption_rules import check_blocked_cities, check_hook, check_job_city, check_site_url
from shared.models import ToolRequest
from shared.photo_jobs import IMAGE_EXTENSIONS
from shared.responses import build_change, build_rule_check
from shared.social_profile import load_profile
from tools.social_post import MAX_POST_CHARS, PLATFORM, RUNNER_INTERVAL_MINUTES, SERVICE_NAME, _now, _phone_check

JOB_KEY_RE = re.compile(r"job-\d{8}-\d{4}")
MIN_PHOTO_SIDE = 250
MAX_PHOTO_BYTES = 5_000_000


def _photo_path(value: Any, name: str, tool: str) -> str:
    path = str(value)
    if not os.path.isfile(path):
        raise scheduling.invalid(f"{name} {path} does not exist or is not a file.", tool)
    if os.path.splitext(path)[1].lower() not in IMAGE_EXTENSIONS:
        raise scheduling.invalid(f"{name} {path} must be one of {list(IMAGE_EXTENSIONS)}.", tool)
    return path


def _job_files(payload: dict[str, Any], cover: str, tool: str) -> list[str]:
    """Every photo of the job; the cover is one of them whether or not it is listed."""
    listed = payload.get("jobFiles") or [cover]
    if not isinstance(listed, list):
        raise scheduling.invalid("jobFiles must be a list of photo paths.", tool)
    files = [_photo_path(f, "jobFiles entry", tool) for f in listed]
    return files if cover in files else [cover, *files]


def _cover(path: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """(prepared photo or None, gbp-photo rule check)."""
    def check(passed: bool, message: str) -> dict[str, Any]:
        return build_rule_check(rule="gbp-photo", passed=passed, severity="info" if passed else "blocking",
                                message=message)

    try:
        photo = photo_prepare.prepare_photo(path, photo_prepare.default_cache_dir())
    except photo_prepare.PhotoError as exc:
        return None, check(False, str(exc))
    ok = min(photo["width"], photo["height"]) >= MIN_PHOTO_SIDE and photo["bytes"] <= MAX_PHOTO_BYTES
    size = f"{photo['width']}x{photo['height']}, {photo['bytes']} bytes"
    return photo, check(ok, f"GBP photo is {size}: {photo['path']}" if ok else
                        f"GBP photo is {size}; it needs at least {MIN_PHOTO_SIDE} px on each side and at most "
                        f"{MAX_PHOTO_BYTES} bytes.")


def _length_check(summary: str, link_line: str) -> dict[str, Any]:
    total = len(summary) + 2 + len(link_line)  # the runner joins them with a blank line
    ok = total <= MAX_POST_CHARS
    return build_rule_check(
        rule="gbp-length", passed=ok, severity="info" if ok else "blocking",
        message=(f"The post with its link line is {total} characters; GBP allows {MAX_POST_CHARS}."
                 + ("" if ok else f" Shorten the text by {total - MAX_POST_CHARS} characters.")),
    )


def schedule_photo_post(request: ToolRequest, request_id: str | None) -> dict:
    tool = "gbp_schedule_photo_post"
    payload = request.payload
    profile = load_profile(request.businessKey)
    if profile is None:
        raise scheduling.invalid(f"no social profile for business '{request.businessKey}'.", tool)
    job_key = str(scheduling.required(payload, "jobKey", tool))
    if not JOB_KEY_RE.fullmatch(job_key):
        raise scheduling.invalid(f"jobKey must look like job-YYYYMMDD-HHMM, got {job_key!r}.", tool)
    summary = str(scheduling.required(payload, "summary", tool)).strip()
    link = str(scheduling.required(payload, "link", tool)).strip()
    when = scheduling.parse_schedule_time(scheduling.required(payload, "scheduledTime", tool), tool)
    cover = _photo_path(scheduling.required(payload, "filePath", tool), "filePath", tool)
    job_files = _job_files(payload, cover, tool)

    sha = scheduling.sha256_file(cover)
    job_shas = sorted(scheduling.sha256_file(f) for f in job_files)
    photo, photo_check = _cover(cover)
    photo_path = photo["path"] if photo else None
    photo_info = {k: photo[k] for k in ("width", "height", "bytes")} if photo else None
    link_line = f"Learn more: {link}"

    rule_checks = [
        scheduling.schedule_window_check(when, _now()),
        photo_check,
        check_hook(profile, summary),
        _phone_check(profile, summary),
        _length_check(summary, link_line),
        check_site_url(profile, link),
        check_job_city(profile, payload.get("jobCity")),
        check_blocked_cities(profile, summary),
    ]

    entry = {
        "platform": PLATFORM, "businessKey": request.businessKey,
        "scheduledAt": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "videoSha256": sha, "summary": summary,
        "songKey": job_key, "jobKey": job_key, "mediaType": "photo", "linkLine": link_line,
        "languageCode": profile.get("gbpLanguage") or "en", "businessName": profile["displayName"],
    }
    changes = [build_change(field="gbp_photo_post", label="Scheduled Google Business Profile photo post",
                            before=None, after={**entry, "photoPath": photo_path, "jobFiles": job_files},
                            resource_type="queue_entry")]

    def execute() -> dict[str, Any]:
        def enqueue() -> dict[str, Any]:
            image_key = media_queue.put_image(business_key=request.businessKey, file_path=photo_path,
                                              sha256=photo["sha256"])
            queue_key = media_queue.enqueue({**entry, "imageKey": image_key})
            return {"entryId": queue_key.rsplit("-", 1)[-1].removesuffix(".json"), "queueKey": queue_key,
                    "imageKey": image_key}

        return social_ledger.run_and_mark(
            request.businessKey, enabled=True, file_path=cover, sha256=sha, platform=PLATFORM,
            scheduled_at=entry["scheduledAt"], call=enqueue, ref_of=lambda r: r["entryId"], key=job_key,
            extra_files=tuple(s for s in job_shas if s != sha))

    described = scheduling.describe_time(when)
    return scheduling.write_flow(
        request, request_id, service=SERVICE_NAME, tool=tool, rule_checks=rule_checks, changes=changes,
        preview={"photoPath": photo_path, "photo": photo_info, "scheduledFor": described, "entry": entry,
                 "jobFiles": job_files},
        dry_summary=(f"Would post to Google Business Profile at {described} (up to {RUNNER_INTERVAL_MINUTES} "
                     f"minutes later) with one photo and a Call button. Photo preview: "
                     f"{photo_path or 'not available'}."),
        done_summary=f"Queued a Google Business Profile photo post for {described}.",
        execute=execute, bound={**payload, "fileSha256": sha, "jobFileShas": job_shas},
    )
