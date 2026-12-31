"""Scheduled photo job posts for Facebook (multi-photo) and Instagram (single image or carousel).

The dry run prepares the photos (upright, no metadata, resized) in the photo cache so the
user can look at them first. Execute uploads those JPEGs to S3 and enqueues one entry for
scripts/run-scheduled-social.py, and logs every photo of the job in the posting log. Nothing
here posts to Meta; the account checks are reads.

The entry holds the text as `postText` and the photos as `imageKeys`: a runner that does not
know photo entries then fails on a missing key before it calls a platform.
"""

from __future__ import annotations

from typing import Any

from shared import media_queue, scheduling, social_ledger
from shared.caption_rules import (
    check_always_hashtags,
    check_blocked_cities,
    check_hook,
    check_job_city,
    check_no_links,
    check_own_phone,
    check_site_url,
)
from shared.errors import AdsMcpError
from shared.job_post import JOB_KEY_RE, duplicate_checks, photo_path
from shared.meta_ads_client import (
    _graph_request,
    check_instagram_publish_access,
    get_instagram_user_id,
    get_page_access_token,
)
from shared.models import ToolRequest
from shared.responses import build_change, build_rule_check
from shared.runtime_config import load_meta_ads_config
from shared.social_profile import load_profile, platform_problem
from tools.instagram import RUNNER_INTERVAL_MINUTES
from tools.publish import _now
from tools.write import SERVICE_NAME

LABELS = {"facebook": "Facebook", "instagram": "Instagram"}
MAX_PHOTOS = 10
MAX_CAPTION_CHARS = 2200
MAX_HASHTAGS = 30
IG_RATIO = (0.8, 1.91)  # width/height, 4:5 to 1.91:1
IG_MAX_EDGE = 1440
IG_MIN_WIDTH = 320
IG_MAX_BYTES = 8_000_000
FB_MAX_EDGE = 2048
FB_MAX_BYTES = 10_000_000


def _rule(rule: str, passed: bool, message: str) -> dict[str, Any]:
    return build_rule_check(rule=rule, passed=passed, severity="info" if passed else "blocking", message=message)


def _photo_paths(value: Any, name: str, tool: str) -> list[str]:
    if not isinstance(value, list):
        raise scheduling.invalid(f"{name} must be a list of photo paths.", tool)
    return [photo_path(item, f"{name} entry", tool) for item in value]


def _files(payload: dict[str, Any], tool: str) -> tuple[list[str], list[str]]:
    """(photos to post, their hashes), both in post order."""
    files = _photo_paths(payload.get("files"), "files", tool)
    if not 1 <= len(files) <= MAX_PHOTOS:
        raise scheduling.invalid(f"files must list 1 to {MAX_PHOTOS} photos, got {len(files)}.", tool)
    shas = [scheduling.sha256_file(f) for f in files]
    if len(set(shas)) < len(shas):
        raise scheduling.invalid("files lists the same photo twice.", tool)
    return files, shas


def _instagram_photos(photo_prepare: Any, files: list[str]) -> list[dict[str, Any]]:
    """The cover inside Instagram's ratio limits, and the other photos padded to the cover's shape."""
    out_dir = photo_prepare.default_cache_dir()

    def shaped(path: str, ratio: float) -> dict[str, Any]:
        # Padding a photo narrower than the cover widens it, so cap its height at what fits the width limit.
        plain = photo_prepare.prepare_photo(path, out_dir, max_edge=IG_MAX_EDGE)
        max_height = int(IG_MAX_EDGE / ratio)
        edge = IG_MAX_EDGE
        if plain["width"] / plain["height"] < ratio and plain["height"] > max_height:
            edge = max(plain["width"], plain["height"]) * max_height // plain["height"]
        return photo_prepare.prepare_photo(path, out_dir, max_edge=edge, fit_ratio=(ratio, ratio))

    cover = photo_prepare.prepare_photo(files[0], out_dir, max_edge=IG_MAX_EDGE, fit_ratio=IG_RATIO)
    low, high = IG_RATIO
    ratio = round(cover["width"] / cover["height"], 4)
    photos = [cover]
    for path in files[1:]:
        photo = shaped(path, ratio)
        if not low <= photo["width"] / photo["height"] <= high:
            # Whole-pixel rounding at the very edge of the range; aim slightly inside it.
            photo = shaped(path, min(max(ratio, low + 0.01), high - 0.01))
        photos.append(photo)
    return photos


def _prepare(platform: str, files: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(prepared photos in post order, "photos" rule check). No photos when any of them fails."""
    try:
        import shared.photo_prepare as photo_prepare  # lazy: the server must start without Pillow
    except ImportError as exc:
        return [], _rule("photos", False, f"Photos need Pillow, which this server cannot import: {exc}. "
                                          "Install servers/meta-ads/requirements.txt and restart the server.")
    try:
        if platform == "instagram":
            photos = _instagram_photos(photo_prepare, files)
        else:
            photos = [photo_prepare.prepare_photo(f, photo_prepare.default_cache_dir(), max_edge=FB_MAX_EDGE)
                      for f in files]
    except photo_prepare.PhotoError as exc:
        return [], _rule("photos", False, str(exc))

    min_width, max_bytes = (IG_MIN_WIDTH, IG_MAX_BYTES) if platform == "instagram" else (1, FB_MAX_BYTES)
    ok = all(p["width"] >= min_width and p["bytes"] <= max_bytes for p in photos)
    sizes = "; ".join(f"{i}: {p['width']}x{p['height']}, {p['bytes']} bytes" for i, p in enumerate(photos, 1))
    limits = f"at most {max_bytes} bytes" + (f" and at least {min_width} px wide" if min_width > 1 else "")
    return photos, _rule("photos", ok, f"Prepared photos: {sizes}." + (
        "" if ok else f" {LABELS[platform]} needs each photo to be {limits}."))


def _page(config: dict[str, Any], page_id: str, tool: str) -> dict[str, Any]:
    """The configured Page's name and linked Instagram account."""
    return _graph_request(config, "GET", page_id, params={"fields": "name,instagram_business_account"}, tool=tool)


def _facebook_check(config: dict[str, Any], page_id: str, tool: str) -> dict[str, Any]:
    try:
        token = get_page_access_token(config, page_id=page_id, tool=tool)
        name = _page(config, page_id, tool).get("name") if token else None
    except AdsMcpError as exc:
        return _rule("facebook-page", False, exc.message)
    return _rule("facebook-page", bool(token), f"Posts to the configured Page {name} ({page_id})." if token else
                 f"Meta returned no Page access token for {page_id}.")


def _instagram_check(config: dict[str, Any], page_id: str, tool: str) -> tuple[str | None, dict[str, Any]]:
    """(Instagram user id or None, "instagram-linked" rule check).

    One token can post to every client's account, so a stored instagram_user_id must be the
    account linked to the configured Page.
    """
    try:
        ig_user_id = get_instagram_user_id(config, page_id=page_id, tool=tool)
        page = _page(config, page_id, tool) if ig_user_id else {}
    except AdsMcpError as exc:
        return None, _rule("instagram-linked", False,
                           f"Could not look up the Page's Instagram account: {exc.message}")
    if not ig_user_id:
        return None, _rule("instagram-linked", False,
                           "No Instagram professional account is linked to the configured Page "
                           "(or the token lacks instagram_basic).")
    linked = (page.get("instagram_business_account") or {}).get("id")
    if str(linked) != ig_user_id:
        return ig_user_id, _rule("instagram-linked", False,
                                 f"Instagram account {ig_user_id} is not the one linked to the configured Page "
                                 f"{page.get('name')} ({page_id}), which has {linked or 'none'}. Check "
                                 "instagram_user_id and page_id in the client's Meta config.")
    ok, message, _ = check_instagram_publish_access(config, ig_user_id=ig_user_id, tool=tool)
    return ig_user_id, _rule("instagram-linked", ok, f"{message} Linked to Page {page.get('name')} ({page_id}).")


def _length_check(platform: str, published: str) -> dict[str, Any]:
    problems = []
    if len(published) > MAX_CAPTION_CHARS:
        problems.append(f"it is {len(published)} characters; the limit is {MAX_CAPTION_CHARS}")
    hashtags = sum(1 for word in published.split() if word.startswith("#"))
    if platform == "instagram" and hashtags > MAX_HASHTAGS:
        problems.append(f"it has {hashtags} hashtags; Instagram allows {MAX_HASHTAGS}")
    return _rule("caption-length", not problems, f"Post text is over the limit: {'; '.join(problems)}." if problems else
                 f"Post text is {len(published)} characters.")


def schedule_photo_post(request: ToolRequest, request_id: str | None) -> dict:
    tool = "schedule_photo_post"
    payload = request.payload
    profile = load_profile(request.businessKey)
    if profile is None:
        raise scheduling.invalid(f"no social profile for business '{request.businessKey}'.", tool)
    platform = scheduling.required(payload, "platform", tool)
    if platform not in LABELS:
        raise scheduling.invalid(f"platform must be one of {list(LABELS)}, got {platform!r}.", tool)
    label = LABELS[platform]
    problem = platform_problem(profile, platform, "photo-jobs")
    if problem:
        raise scheduling.invalid(problem, tool)
    if not profile.get("displayName"):
        raise scheduling.invalid(f"the social profile for {request.businessKey} has no displayName.", tool)
    job_key = str(scheduling.required(payload, "jobKey", tool))
    if not JOB_KEY_RE.fullmatch(job_key):
        raise scheduling.invalid(f"jobKey must look like job-YYYYMMDD-HHMM, got {job_key!r}.", tool)
    caption = str(scheduling.required(payload, "caption", tool)).strip()
    link = str(payload.get("link") or "").strip()
    if link and platform == "instagram":
        raise scheduling.invalid("Instagram captions carry no link.", tool)
    when = scheduling.parse_schedule_time(scheduling.required(payload, "scheduledTime", tool), tool)
    files, shas = _files(payload, tool)
    listed = _photo_paths(payload.get("jobFiles") or files, "jobFiles", tool)
    job_files = [*files, *(f for f in listed if f not in files)]  # posted photos are always part of the job
    job_shas = sorted({*shas, *(scheduling.sha256_file(f) for f in job_files)})

    published = f"{caption}\n\n{link}" if link else caption
    photos, photos_check = _prepare(platform, files)
    config = load_meta_ads_config(business_key=request.businessKey, tool=tool, organic=True)
    page_id = str(config["page_id"])
    if platform == "facebook":
        account = {"pageId": page_id}
        account_check = _facebook_check(config, page_id, tool)
    else:
        ig_user_id, account_check = _instagram_check(config, page_id, tool)
        account = {"igUserId": ig_user_id}

    rule_checks = [
        scheduling.schedule_window_check(when, _now()),
        photos_check,
        account_check,
        check_hook(profile, caption),
        _length_check(platform, published),
        check_no_links(caption),
        check_own_phone(profile, published),
        check_blocked_cities(profile, published),
        check_job_city(profile, payload.get("jobCity")),
    ]
    if platform == "instagram":
        rule_checks.append(check_always_hashtags(profile, caption))
    elif link:
        rule_checks.append(check_site_url(profile, link))
    rule_checks.extend(duplicate_checks(request.businessKey, job_key, set(job_shas), platform=platform, label=label))

    entry = {
        "platform": platform, "businessKey": request.businessKey,
        "scheduledAt": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "videoSha256": shas[0], "postText": published,
        "songKey": job_key, "jobKey": job_key, "mediaType": "photo", "businessName": profile["displayName"],
        **account,
    }
    photo_files = [p["path"] for p in photos]
    changes = [build_change(field=f"{platform}_photo_post", label=f"Scheduled {label} photo post", before=None,
                            after={**entry, "photoPaths": photo_files, "jobFiles": job_files},
                            resource_type="queue_entry")]

    def execute() -> dict[str, Any]:
        def enqueue() -> dict[str, Any]:
            keys = [media_queue.put_image(business_key=request.businessKey, file_path=p["path"], sha256=p["sha256"])
                    for p in photos]
            queue_key = media_queue.enqueue({**entry, "imageKeys": keys})
            return {"entryId": queue_key.rsplit("-", 1)[-1].removesuffix(".json"), "queueKey": queue_key,
                    "imageKeys": keys}

        return social_ledger.run_and_mark(
            request.businessKey, enabled=True, file_path=files[0], sha256=shas[0], platform=platform,
            scheduled_at=entry["scheduledAt"], call=enqueue, ref_of=lambda r: r["entryId"], key=job_key,
            extra_files=tuple(s for s in job_shas if s != shas[0]))

    described = scheduling.describe_time(when)
    return scheduling.write_flow(
        request, request_id, service=SERVICE_NAME, tool=tool, rule_checks=rule_checks, changes=changes,
        preview={"photoPaths": photo_files,
                 "photos": [{k: p[k] for k in ("width", "height", "bytes", "padded")} for p in photos],
                 "publishedText": published, "scheduledFor": described, "entry": entry, "jobFiles": job_files},
        dry_summary=(f"Would post {len(files)} photo(s) to {label} at {described} (up to "
                     f"{RUNNER_INTERVAL_MINUTES} minutes later). Photo previews: "
                     f"{', '.join(photo_files) or 'not available'}."),
        done_summary=f"Queued a {label} photo post for {described}.",
        execute=execute, bound={**payload, "fileShas": shas, "jobFileShas": job_shas},
    )
