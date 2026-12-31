"""Graph calls for Instagram and Facebook photo posts. Every Graph call is faked."""

from __future__ import annotations

import pytest

from shared import meta_photo_publish
from shared.errors import AdsMcpError

CFG = {"access_token": "tok"}
URLS = ["https://s3.test/a.jpg", "https://s3.test/b.jpg", "https://s3.test/c.jpg"]
NO_SLEEP = lambda s: None


class Graph:
    def __init__(self):
        self.calls = []
        self.replies = {}

    def __call__(self, config, method, path, *, params=None, data=None, access_token=None, tool=None):
        self.calls.append((method, path, data or params, access_token))
        n = len(self.calls)
        if (method, path) not in self.replies:
            return {"id": f"id{n}", "status_code": "FINISHED"}
        reply = self.replies[(method, path)]
        if isinstance(reply, list):
            reply = reply.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def graph(monkeypatch):
    recorder = Graph()
    monkeypatch.setattr(meta_photo_publish, "_graph_request", recorder)
    return recorder


def upstream_error(retryable):
    return AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="x", retryable=retryable)


def test_instagram_single_photo_is_not_a_carousel(graph):
    r = meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi", sleep=NO_SLEEP)
    assert graph.calls[0] == ("POST", "17/media", {"image_url": URLS[0], "caption": "Hi"}, None)
    assert graph.calls[-1] == ("POST", "17/media_publish", {"creation_id": "id1"}, None)
    assert r == {"containerId": "id1", "mediaId": "id3", "childIds": []}


def test_instagram_carousel_calls_in_order(graph):
    r = meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS, caption="Hi", sleep=NO_SLEEP)
    assert [c[2] for c in graph.calls[:3]] == [{"image_url": u, "is_carousel_item": True} for u in URLS]
    assert graph.calls[3] == ("POST", "17/media", {"media_type": "CAROUSEL", "children": "id1,id2,id3", "caption": "Hi"}, None)
    assert graph.calls[-1][2] == {"creation_id": "id4"} and r["childIds"] == ["id1", "id2", "id3"]


def test_instagram_waits_until_the_container_is_finished(graph):
    graph.replies[("GET", "id1")] = [{"status_code": "IN_PROGRESS"}, {"status_code": "FINISHED"}]
    slept = []
    meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi",
                                                sleep=slept.append)
    assert slept == [5]
    assert graph.calls[1] == ("GET", "id1", {"fields": "status_code,status"}, None)
    assert graph.calls[-1][:2] == ("POST", "17/media_publish")


def test_instagram_failed_container_is_a_definite_error(graph):
    graph.replies[("GET", "id1")] = {"status_code": "ERROR", "status": "bad image"}
    with pytest.raises(AdsMcpError) as exc:
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi", sleep=NO_SLEEP)
    assert exc.value.retryable is False and ("POST", "17/media_publish") not in [c[:2] for c in graph.calls]


def test_instagram_container_timeout_is_a_definite_error(graph):
    graph.replies[("GET", "id1")] = {"status_code": "IN_PROGRESS"}
    with pytest.raises(AdsMcpError) as exc:
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi",
                                                    sleep=NO_SLEEP, poll_seconds=5, timeout_seconds=15)
    assert exc.value.retryable is False and ("POST", "17/media_publish") not in [c[:2] for c in graph.calls]


@pytest.mark.parametrize("after,unknown", [("PUBLISHED", False), ("FINISHED", True)])
def test_instagram_lost_publish_response(graph, after, unknown):     # Review Focus 2
    graph.replies[("GET", "id1")] = [{"status_code": "FINISHED"}, {"status_code": after}]
    graph.replies[("POST", "17/media_publish")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                              message="timeout", retryable=True)
    call = lambda: meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1],
                                                               caption="Hi", sleep=NO_SLEEP)
    if unknown:
        with pytest.raises(meta_photo_publish.OutcomeUnknown):
            call()
    else:
        assert call()["mediaId"] is None


@pytest.mark.parametrize("retryable", [True, False])
def test_instagram_publish_and_status_read_both_fail(graph, retryable):
    graph.replies[("GET", "id1")] = [{"status_code": "FINISHED"}, upstream_error(True)]
    graph.replies[("POST", "17/media_publish")] = upstream_error(retryable)
    with pytest.raises(meta_photo_publish.OutcomeUnknown):
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=URLS[:1], caption="Hi", sleep=NO_SLEEP)
    assert [c[:2] for c in graph.calls].count(("POST", "17/media_publish")) == 1


def test_facebook_uploads_unpublished_then_one_feed_post(graph):
    r = meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="page-tok",
                                                   image_urls=URLS[:2], message="Hi")
    assert graph.calls[:2] == [("POST", "999/photos", {"url": u, "published": False}, "page-tok") for u in URLS[:2]]
    assert graph.calls[2] == ("POST", "999/feed", {"message": "Hi", "attached_media": [
        {"media_fbid": "id1"}, {"media_fbid": "id2"}]}, "page-tok")
    assert r == {"postId": "id3", "photoIds": ["id1", "id2"]}


@pytest.mark.parametrize("retryable", [True, False])
def test_facebook_feed_error(graph, retryable):                      # Review Focus 2
    graph.replies[("POST", "999/feed")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                      message="x", retryable=retryable,
                                                      details={} if retryable else {"httpStatus": 400})
    with pytest.raises(meta_photo_publish.OutcomeUnknown if retryable else AdsMcpError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS[:1], message="Hi")


@pytest.mark.parametrize("error", [
    AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="x", details={"httpStatus": 500}),
    AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="x"),
    RuntimeError("x"),
], ids=["http-500", "no-http-status", "unexpected-exception"])
def test_facebook_feed_error_that_may_have_posted_is_unknown(graph, error):
    graph.replies[("POST", "999/feed")] = error
    with pytest.raises(meta_photo_publish.OutcomeUnknown):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS[:1], message="Hi")


def test_facebook_feed_refusal_is_reraised_as_it_is(graph):
    error = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="x", details={"httpStatus": 400})
    graph.replies[("POST", "999/feed")] = error
    with pytest.raises(AdsMcpError) as exc:
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS[:1], message="Hi")
    assert exc.value is error


def test_facebook_photo_upload_error_posts_nothing(graph):
    graph.replies[("POST", "999/photos")] = AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR",
                                                        message="x", retryable=True)
    with pytest.raises(AdsMcpError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=URLS, message="Hi")
    assert ("POST", "999/feed") not in [c[:2] for c in graph.calls]


@pytest.mark.parametrize("urls", [[], ["u"] * 11])
def test_photo_count_limits(graph, urls):
    with pytest.raises(ValueError):
        meta_photo_publish.publish_facebook_photos(CFG, page_id="999", access_token="t", image_urls=urls, message="Hi")
    with pytest.raises(ValueError):
        meta_photo_publish.publish_instagram_photos(CFG, ig_user_id="17", image_urls=urls, caption="Hi")
    assert graph.calls == []
