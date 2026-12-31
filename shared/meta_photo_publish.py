"""Publish photo posts to Instagram and a Facebook Page with the Graph API.

Instagram: one container per post (a carousel adds one child container per photo),
poll status_code until FINISHED, then POST /{ig}/media_publish.
Facebook: upload each photo unpublished, then one POST /{page}/feed that attaches them.
Meta fetches every photo from its URL (a presigned S3 URL).

Errors before the final publish call are safe to retry: nothing is live yet, and
Meta drops unused containers and unpublished photos after about 24 hours. When the
final call may have gone through, OutcomeUnknown is raised instead.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from shared.errors import AdsMcpError
from shared.meta_ads_client import _graph_request

FAILED_STATUSES = {"ERROR", "EXPIRED"}
MAX_PHOTOS = 10


class OutcomeUnknown(Exception):
    """The post may be live. The caller must not retry it."""


def _check_count(image_urls: list[str]) -> None:
    if not 1 <= len(image_urls) <= MAX_PHOTOS:
        raise ValueError(f"A photo post needs 1 to {MAX_PHOTOS} photos, got {len(image_urls)}.")


def _container_status(config: dict[str, Any], container_id: str, *, tool: str) -> dict[str, Any]:
    return _graph_request(config, "GET", container_id, params={"fields": "status_code,status"}, tool=tool)


def _refused(exc: Exception) -> bool:
    """True only when Meta answered below HTTP 500 with a final error, so nothing was posted."""
    if not isinstance(exc, AdsMcpError) or exc.retryable:
        return False
    status = exc.details.get("httpStatus")
    return status is not None and status < 500


def publish_instagram_photos(
    config: dict[str, Any], *, ig_user_id: str, image_urls: list[str], caption: str,
    sleep: Callable[[float], None] = time.sleep, poll_seconds: int = 5, timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Publish one photo, or a carousel of 2 to 10. mediaId is None if only the status confirmed it."""
    _check_count(image_urls)
    tool = "publish_instagram_photos"

    def create(data: dict[str, Any]) -> str:
        return str(_graph_request(config, "POST", f"{ig_user_id}/media", data=data, tool=tool).get("id"))

    child_ids: list[str] = []
    if len(image_urls) == 1:
        container_id = create({"image_url": image_urls[0], "caption": caption})
    else:
        child_ids = [create({"image_url": url, "is_carousel_item": True}) for url in image_urls]
        container_id = create({"media_type": "CAROUSEL", "children": ",".join(child_ids), "caption": caption})

    status = None
    for _ in range(max(1, timeout_seconds // poll_seconds)):
        row = _container_status(config, container_id, tool=tool)
        status = row.get("status_code")
        if status == "FINISHED":
            break
        if status in FAILED_STATUSES:
            reason = f": {row['status']}" if row.get("status") else ""
            raise AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", tool=tool, retryable=False,
                              message=f"Instagram could not process the photos (container status {status}){reason}.",
                              details={"containerId": container_id, "containerStatus": status, "status": row.get("status")})
        sleep(poll_seconds)
    else:
        raise AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", tool=tool, retryable=False,
                          message=f"Instagram did not finish processing the photos within {timeout_seconds}s.",
                          details={"containerId": container_id, "containerStatus": status})

    result: dict[str, Any] = {"containerId": container_id, "mediaId": None, "childIds": child_ids}
    try:
        published = _graph_request(config, "POST", f"{ig_user_id}/media_publish",
                                   data={"creation_id": container_id}, tool=tool)
    except Exception as exc:
        # The publish may have gone through even though the response was lost.
        try:
            after = _container_status(config, container_id, tool=tool).get("status_code")
        except Exception:
            after = None
        if after == "PUBLISHED":
            return result
        raise OutcomeUnknown(
            f"Instagram media_publish failed ({exc}) and container {container_id} has status {after}. "
            "Check Instagram before rescheduling."
        ) from exc
    if published.get("id"):
        result["mediaId"] = str(published["id"])
    return result


def publish_facebook_photos(
    config: dict[str, Any], *, page_id: str, access_token: str, image_urls: list[str], message: str,
) -> dict[str, Any]:
    """Publish one Page post with 1 to 10 photos. access_token is the Page token."""
    _check_count(image_urls)
    tool = "publish_facebook_photos"

    photo_ids = [
        str(_graph_request(config, "POST", f"{page_id}/photos", data={"url": url, "published": False},
                           access_token=access_token, tool=tool).get("id"))
        for url in image_urls
    ]
    try:
        post = _graph_request(config, "POST", f"{page_id}/feed", access_token=access_token, tool=tool, data={
            "message": message, "attached_media": [{"media_fbid": photo_id} for photo_id in photo_ids],
        })
    except Exception as exc:
        if _refused(exc):
            raise
        raise OutcomeUnknown(
            f"Facebook feed post failed ({exc}). Check the Page before rescheduling."
        ) from exc
    return {"postId": str(post.get("id")), "photoIds": photo_ids}
