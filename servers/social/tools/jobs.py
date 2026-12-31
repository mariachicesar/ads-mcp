"""Photo-job helpers for the social scheduling skills: find jobs, save confirmed groups.

Saving writes the Ready folder's manifest only; the queue and the posting log are never written.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from typing import Any

from shared import photo_jobs, scheduling, social_ledger
from shared.models import ToolRequest
from shared.responses import build_success_response
from shared.social_profile import media_kinds
from tools.read import SERVICE_NAME, _live_queue, _profile

PREVIEW_MAX_EDGE = 768
_JOB_KEY = re.compile(r"job-\d{8}-\d{4}")


def _photo_profile(business_key: str, tool: str) -> dict[str, Any]:
    profile = _profile(business_key, tool)
    if "photo-jobs" not in media_kinds(profile):
        raise scheduling.invalid(f"business {business_key!r} does not post photo jobs.", tool)
    return profile


def _add_previews(photos: list[dict[str, Any]]) -> None:
    """Give each photo a small local copy to look at; one that cannot be made is reported, never raised."""
    try:
        from shared import photo_prepare  # lazy: the server must start without Pillow
    except ImportError as exc:
        for photo in photos:
            photo.update(preview=None, previewError=f"Previews need Pillow: {exc}")
        return
    folder = os.path.join(photo_prepare.default_cache_dir(), "previews")
    for photo in photos:
        try:
            photo["preview"] = photo_prepare.prepare_photo(photo["file"], folder, max_edge=PREVIEW_MAX_EDGE)["path"]
        except photo_prepare.PhotoError as exc:
            photo.update(preview=None, previewError=str(exc))


def find_new_jobs(request: ToolRequest, request_id: str | None) -> dict:
    tool = "social_find_new_jobs"
    profile = _photo_profile(request.businessKey, tool)
    ledger = social_ledger.load(request.businessKey)
    queued = [e for e in _live_queue(request.businessKey) if not e.get("_invalid")]
    try:
        result = photo_jobs.find_new_jobs(profile, ledger, folder=request.payload.get("folder"), queue_entries=queued)
    except (OSError, ValueError) as exc:  # ValueError: the manifest is not valid JSON
        raise scheduling.invalid(f"Cannot read the folder: {exc}", tool) from exc
    photos = [photo for job in result["jobs"] for photo in job["photos"]]
    if request.payload.get("previews"):
        _add_previews(photos)
    return build_success_response(
        service=SERVICE_NAME, tool=tool, mode="read", business_key=request.businessKey, request_id=request_id,
        summary=f"{len(result['jobs'])} job(s) with {len(photos)} photo(s) and {len(result['videos'])} video(s) "
                "to post.",
        data=result,
    )


def _resolved(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _file(path: Any, folder: str, tool: str, extensions: tuple[str, ...] = photo_jobs.IMAGE_EXTENSIONS,
          kind: str = "image") -> tuple[str, datetime]:
    """Check one path and return (content hash, capture time)."""
    if not isinstance(path, str) or not path.strip():
        raise scheduling.invalid("every file must be a path.", tool)
    root, real = _resolved(folder), _resolved(path)
    if os.path.dirname(real) != root:  # the scan does not look into subfolders
        raise scheduling.invalid(f"{path} is not directly in the Ready folder {folder}.", tool)
    if not os.path.isfile(path) or not path.lower().endswith(extensions):
        raise scheduling.invalid(f"{path} is not an existing {kind} file.", tool)
    return scheduling.sha256_file(path), photo_jobs.capture_time(path)[0]


def _read_groups(payload: dict[str, Any], folder: str, tool: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate the request; each photo may appear in only one job or in the dropped list.

    Jobs hold photos only; the dropped list may also hold videos.
    """
    seen: set[str] = set()
    groups: list[dict[str, Any]] = []
    for job in payload.get("jobs") or []:
        title = str(job.get("title") or "").strip()
        if not title:
            raise scheduling.invalid("every job needs a title.", tool)
        if not job.get("files"):
            raise scheduling.invalid(f"job {title!r} has no files.", tool)
        given = job.get("jobKey")
        if given and not (isinstance(given, str) and _JOB_KEY.fullmatch(given)):
            raise scheduling.invalid(f"jobKey {given!r} is not of the form job-YYYYMMDD-HHMM.", tool)
        if given and any(g["given"] == given for g in groups):
            raise scheduling.invalid(f"jobKey {given} is used by more than one job.", tool)
        photos = dict(_file(path, folder, tool) for path in job["files"])  # identical copies count once
        if seen & photos.keys():
            raise scheduling.invalid(f"job {title!r} has a photo that is in more than one group.", tool)
        seen |= photos.keys()
        groups.append({"title": title, "given": given, "shas": sorted(photos, key=photos.get),
                       "earliest": min(photos.values())})
    droppable = photo_jobs.IMAGE_EXTENSIONS + photo_jobs.VIDEO_EXTENSIONS
    dropped = list(dict.fromkeys(_file(path, folder, tool, droppable, "image or video")[0]
                                 for path in payload.get("dropped") or []))
    if seen & set(dropped):
        raise scheduling.invalid("a photo is in more than one group: a job and the dropped list.", tool)
    return groups, dropped


def _assign_keys(groups: list[dict[str, Any]], manifest_jobs: dict[str, Any], records: dict[str, Any]) -> None:
    """Set each group's key: the given one, else the job already holding its photos, else a new one."""
    claimed = {g["given"] for g in groups if g["given"]}
    for group in groups:
        key = group["given"]
        if not key:
            shas = set(group["shas"])
            held = [k for sha in group["shas"] for k, job in manifest_jobs.items()
                    if sha in job.get("shas", ()) and k not in claimed]
            if held:
                # When merging jobs, keep the key that has already been scheduled.
                key = next((k for k in held if k in records), held[0])
            else:
                minute = group["earliest"]
                key = photo_jobs.job_key(minute)
                while (key in claimed or key in manifest_jobs
                       or (key in records and not shas & set(records[key].get("files", ())))):
                    minute += timedelta(minutes=1)
                    key = photo_jobs.job_key(minute)
            claimed.add(key)
        group["key"] = key


def _check_keys(groups: list[dict[str, Any]], manifest_jobs: dict[str, Any], records: dict[str, Any],
                tool: str) -> None:
    """Refuse keys that would take over another job or post a logged photo again."""
    for group in groups:
        key, shas = group["key"], set(group["shas"])
        if group["given"] and (key in manifest_jobs or key in records):
            held = {*manifest_jobs.get(key, {}).get("shas", ()), *records.get(key, {}).get("files", ())}
            if not shas & held:
                raise scheduling.invalid(f"jobKey {key} belongs to another job.", tool)
        for sha in group["shas"]:
            logged = [k for k, record in records.items() if sha in record.get("files", ())]
            if logged and key not in logged:
                raise scheduling.invalid(f"a photo in job {group['title']!r} is already scheduled as {logged[0]}.", tool)


def save_job_groups(request: ToolRequest, request_id: str | None) -> dict:
    tool = "social_save_job_groups"
    folder = _photo_profile(request.businessKey, tool)["readyFolder"]
    records = social_ledger.load(request.businessKey)["songs"]
    try:
        groups, dropped = _read_groups(request.payload, folder, tool)
        manifest = photo_jobs.load_manifest(folder)
    except (OSError, ValueError) as exc:
        raise scheduling.invalid(f"Cannot read the folder: {exc}", tool) from exc
    manifest_jobs = manifest.setdefault("jobs", {})
    _assign_keys(groups, manifest_jobs, records)

    _check_keys(groups, manifest_jobs, records, tool)

    grouped = {sha for group in groups for sha in group["shas"]}
    moved = grouped | set(dropped)
    for key, job in list(manifest_jobs.items()):
        job["shas"] = [sha for sha in job.get("shas", ()) if sha not in moved]
        if not job["shas"]:
            del manifest_jobs[key]
    for group in groups:
        manifest_jobs[group["key"]] = {"title": group["title"], "shas": group["shas"]}
    manifest["dropped"] = list(dict.fromkeys(
        [sha for sha in manifest.get("dropped", ()) if sha not in grouped] + dropped))

    try:
        path = photo_jobs.save_manifest(folder, manifest)
    except OSError as exc:
        raise scheduling.invalid(f"Cannot write the manifest: {exc}", tool) from exc
    saved = [{"jobKey": g["key"], "title": g["title"], "photoCount": len(g["shas"])} for g in groups]
    return build_success_response(
        service=SERVICE_NAME, tool=tool, mode="execute", business_key=request.businessKey, request_id=request_id,
        summary=f"Saved {len(saved)} job(s) and dropped {len(dropped)} photo(s).", executed=True,
        data={"manifestPath": path, "jobs": saved, "droppedCount": len(dropped)},
    )
