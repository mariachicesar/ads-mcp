"""Find the photo jobs and videos in a business's Ready folder that still need posting.

A job is one visit's worth of photos. Membership comes from the folder's manifest
first, then from the posting log (by content hash); the remaining photos are
grouped by the gap between capture times and stay unconfirmed until the manifest
records them. A client that also posts videos gets each video as its own item.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from shared import scheduling
from shared.social_profile import media_kinds, platform_problem
from shared.social_scan import INSTAGRAM_MAX_BYTES

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
UNSUPPORTED_IMAGE_EXTENSIONS = (".heic", ".heif", ".webp", ".jfif", ".tif", ".tiff", ".bmp", ".gif")
VIDEO_EXTENSIONS = (".mp4", ".mov")
MANIFEST_NAME = "_jobs.json"

_PIXEL_NAME = re.compile(r"^PXL_(\d{8}_\d{6})")
_CAMERA_ZONE = ZoneInfo("America/Los_Angeles")
_EXIF_IFD = 0x8769
_DATE_TIME_ORIGINAL = 36867


def _exif_time(path: str) -> datetime | None:
    try:
        from PIL import Image

        with Image.open(path) as image:
            value = image.getexif().get_ifd(_EXIF_IFD).get(_DATE_TIME_ORIGINAL)
        local = datetime.strptime(value, "%Y:%m:%d %H:%M:%S").replace(tzinfo=_CAMERA_ZONE)
        return local.astimezone(timezone.utc)
    except Exception:  # not an image, no tag, bad value or no Pillow: use the file time
        return None


def capture_time(path: str) -> tuple[datetime, str]:
    """Return (aware UTC capture time, source): "name", "exif" or "mtime"."""
    match = _PIXEL_NAME.match(os.path.basename(path))
    if match:
        try:
            return datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc), "name"
        except ValueError:
            pass
    taken = _exif_time(path)
    if taken:
        return taken, "exif"
    return datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc), "mtime"


def job_key(earliest: datetime) -> str:
    return earliest.astimezone(timezone.utc).strftime("job-%Y%m%d-%H%M")


def video_key(captured: datetime) -> str:
    return captured.astimezone(timezone.utc).strftime("video-%Y%m%d-%H%M")


def _free_key(make: Any, moment: datetime, is_taken: Any) -> str:
    """The key for this minute, or for the first later minute whose key is free."""
    while is_taken(make(moment)):
        moment += timedelta(minutes=1)
    return make(moment)


def load_manifest(folder: str) -> dict[str, Any]:
    try:
        with open(os.path.join(folder, MANIFEST_NAME), encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {"jobs": {}, "dropped": []}


def save_manifest(folder: str, manifest: dict[str, Any]) -> str:
    path = os.path.join(folder, MANIFEST_NAME)
    # Write beside it and swap, so an interrupted write cannot truncate the manifest.
    fd, temp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return path


def job_records(records: dict[str, Any], key: str, shas: set[str]) -> dict[str, dict[str, Any]]:
    """The posting-log records about a job: its own key, and any that holds one of its photos."""
    return {k: record for k, record in records.items() if k == key or shas & set(record.get("files", ()))}


def entry_is_for_job(entry: dict[str, Any], key: str, shas: set[str]) -> bool:
    """True if a queue entry posts this job or one of its photos."""
    return entry.get("jobKey") == key or entry.get("videoSha256") in shas


def _queued_platforms(records: dict[str, Any], queue_entries: list[dict[str, Any]] | tuple, key: str,
                      shas: set[str]) -> set[str]:
    """Platforms already holding this job or video, by the posting log or a live queue entry."""
    # The manifest key and the log key can differ, so look at every record that holds these files.
    queued = {p for record in job_records(records, key, shas).values()
              for p, state in record.get("platforms", {}).items() if state.get("state") == "queued"}
    return queued | {e.get("platform") for e in queue_entries if entry_is_for_job(e, key, shas)}


def find_new_jobs(profile: dict[str, Any], ledger: dict[str, Any], *, folder: str | None = None,
                  queue_entries: list[dict[str, Any]] | tuple = ()) -> dict[str, Any]:
    """Scan the Ready folder.

    queue_entries are the business's pending/processing S3 queue entries; a platform with an entry
    for the job (by jobKey or photo hash) or the video (by hash) counts as queued even if the
    posting log missed it.
    """
    folder = folder or profile["readyFolder"]
    cutoff = datetime.fromisoformat(profile["baselineCutoff"].replace("Z", "+00:00"))
    gap = timedelta(minutes=profile.get("jobGapMinutes", 120))
    records = ledger.get("songs", {})
    manifest = load_manifest(folder)
    dropped = set(manifest.get("dropped", ()))
    manifest_jobs = manifest.get("jobs", {})
    sha_to_manifest = {sha: key for key, job in manifest_jobs.items() for sha in job.get("shas", ())}
    sha_to_record = {sha: key for key, record in records.items() for sha in record.get("files", ())}
    # A platform switched on later never gets what was already scheduled then (no backfill).
    excluded = {p: set(v.get("excludeSongs", ())) for p, v in profile.get("platformStarts", {}).items()}
    # Only photo-job clients are scanned here, so a profile without `media` posts no videos.
    posts_videos = "videos" in media_kinds({"media": "photo-jobs", **profile})

    skipped: list[dict[str, str]] = []
    photos: dict[str, tuple[datetime, dict[str, Any]]] = {}  # sha -> (captured, photo)
    clips: dict[str, tuple[datetime, dict[str, Any]]] = {}  # sha -> (captured, video)
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        is_video = name.lower().endswith(VIDEO_EXTENSIONS)
        if is_video and not posts_videos:
            skipped.append({"file": path, "reason": "videos are not part of the photo flow yet"})
        elif name.lower().endswith(UNSUPPORTED_IMAGE_EXTENSIONS):
            skipped.append({"file": path, "reason": "image type not supported; export as JPG or PNG"})
        if name.lower().endswith(IMAGE_EXTENSIONS):
            found = photos
        elif is_video and posts_videos:
            found = clips
        else:
            continue
        sha = scheduling.sha256_file(path)
        if sha in found or sha in dropped:
            continue
        captured, source = capture_time(path)
        found[sha] = (captured, {"file": path, "sha256": sha, "capturedAt": captured.isoformat(),
                                 "captureSource": source, "bytes": os.path.getsize(path)})

    jobs: dict[str, dict[str, Any]] = {}

    def add(key: str, title: str | None, confirmed: bool, photo: dict[str, Any]) -> None:
        job = jobs.setdefault(key, {"jobKey": key, "title": title, "confirmed": confirmed, "photos": []})
        job["photos"].append(photo)

    baseline_count = 0
    loose: list[tuple[datetime, dict[str, Any]]] = []
    # Oldest first, so every job's photos and the jobs themselves come out in capture order.
    for captured, photo in sorted(photos.values(), key=lambda item: item[0]):
        sha = photo["sha256"]
        if sha in sha_to_manifest:
            key = sha_to_manifest[sha]
            add(key, manifest_jobs[key].get("title"), True, photo)
        elif sha in sha_to_record:
            add(sha_to_record[sha], None, True, photo)
        elif captured < cutoff:
            baseline_count += 1
        else:
            loose.append((captured, photo))

    # A new group never takes an existing job's key: that would merge unreviewed photos into it.
    taken = set(manifest_jobs) | set(records)
    previous: datetime | None = None
    key = ""
    for captured, photo in loose:
        if previous is None or captured - previous > gap:
            key = _free_key(job_key, captured, taken.__contains__)
            taken.add(key)
        previous = captured
        add(key, None, False, photo)

    result: list[dict[str, Any]] = []
    for key, job in sorted(jobs.items(), key=lambda item: min(p["capturedAt"] for p in item[1]["photos"])):
        shas = {p["sha256"] for p in job["photos"]}
        queued = _queued_platforms(records, queue_entries, key, shas)
        missing = [p for p in profile["platforms"] if p not in queued and key not in excluded.get(p, ())]
        if missing:
            job["photos"].sort(key=lambda p: p["capturedAt"])
            result.append({**job, "missingPlatforms": missing})
    # Only where the schedule tools accept this client's videos.
    accepts_videos = [p for p in profile["platforms"] if platform_problem(profile, p, "videos") is None]
    videos: list[dict[str, Any]] = []
    video_keys = set(records)
    for captured, clip in sorted(clips.values(), key=lambda item: item[0]):
        if captured < cutoff:
            baseline_count += 1
            continue
        sha = clip["sha256"]
        key = sha_to_record.get(sha) or _free_key(video_key, captured, video_keys.__contains__)
        video_keys.add(key)
        queued = _queued_platforms(records, queue_entries, key, {sha})
        missing = [p for p in accepts_videos if p not in queued and key not in excluded.get(p, ())]
        if not missing:
            continue
        # The job photographed closest to the video, if any photo is within the job gap.
        near = min(((abs(photos[p["sha256"]][0] - captured), near_key) for near_key, job in jobs.items()
                    for p in job["photos"]), default=None)
        videos.append({"videoKey": key, **clip, "missingPlatforms": missing,
                       "instagramTooLarge": clip["bytes"] > INSTAGRAM_MAX_BYTES,
                       "nearJobKey": near[1] if near and near[0] <= gap else None})
    return {"jobs": result, "videos": videos, "skipped": skipped, "baselineCount": baseline_count}
