from __future__ import annotations

from datetime import date

import pytest

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.service_import import load_service_module

read = load_service_module("search-console", "tools.read")

SITE = "https://www.mariachielcuis.com/"
SC_CONFIG = {"site_url": SITE, "client_id": "id", "client_secret": "secret", "refresh_token": "rt"}
TODAY = date(2026, 11, 27)  # last day with data = 2026-11-24


class _FakeSearchAnalytics:
    def __init__(self, owner):
        self.owner = owner

    def query(self, *, siteUrl, body):
        self.owner.calls.append((siteUrl, body))
        owner = self.owner

        class _Exec:
            def execute(self_inner):
                if owner.fail_with:
                    raise owner.fail_with
                return owner.responder(body)

        return _Exec()


class _FakeService:
    def __init__(self):
        self.calls = []
        self.fail_with = None
        self.responder = lambda body: {"rows": []}

    def searchanalytics(self):
        return _FakeSearchAnalytics(self)


@pytest.fixture
def sc(monkeypatch):
    fake = _FakeService()
    monkeypatch.setattr(read, "load_platform_runtime_config", lambda **kw: SC_CONFIG)
    monkeypatch.setattr(read, "_build_client", lambda config: (fake, config["site_url"]))
    monkeypatch.setattr(read, "_today", lambda: TODAY)
    return fake


def _req(**payload):
    return ToolRequest(businessKey="el-cuis", payload=payload)


def _filters(body):
    groups = body.get("dimensionFilterGroups") or []
    return groups[0]["filters"] if groups else []


# ---------------------------------------------------------------- filters


def test_no_filters_keeps_old_body(sc):
    read.get_search_performance(_req(dateRange="LAST_28_DAYS", dimension="query"), None)
    _, body = sc.calls[0]
    assert "dimensionFilterGroups" not in body
    assert body["endDate"] == "2026-11-24"
    assert body["startDate"] == "2026-10-27"


def test_relative_exact_page_is_host_agnostic_anchored_regex(sc):
    read.get_search_performance(_req(page="/guides/mariachi-funeral-songs"), None)
    (f,) = _filters(sc.calls[0][1])
    assert f == {"dimension": "page", "operator": "includingRegex",
                 "expression": r"^https?://[^/]+/guides/mariachi\-funeral\-songs$"}


def test_trailing_star_means_prefix(sc):
    read.get_search_performance(_req(page="/mariachi/*"), None)
    (f,) = _filters(sc.calls[0][1])
    assert f["operator"] == "includingRegex"
    assert f["expression"] == r"^https?://[^/]+/mariachi/"


def test_absolute_exact_page_uses_equals(sc):
    url = "https://www.mariachielcuis.com/en/services"
    read.get_search_performance(_req(page=url), None)
    (f,) = _filters(sc.calls[0][1])
    assert f == {"dimension": "page", "operator": "equals", "expression": url}


def test_contains_match(sc):
    read.get_search_performance(_req(page="mariachi-funeral-songs", pageMatch="contains"), None)
    (f,) = _filters(sc.calls[0][1])
    assert f == {"dimension": "page", "operator": "contains", "expression": "mariachi-funeral-songs"}


def test_country_filter_and_page_filter_are_anded(sc):
    read.get_search_performance(_req(page="/services", country="USA"), None)
    body = sc.calls[0][1]
    assert body["dimensionFilterGroups"][0]["groupType"] == "and"
    filters = _filters(body)
    assert {"dimension": "country", "operator": "equals", "expression": "usa"} in filters
    assert len(filters) == 2


def test_country_all_means_no_country_filter(sc):
    read.get_search_performance(_req(country="all"), None)
    assert _filters(sc.calls[0][1]) == []


@pytest.mark.parametrize("bad", ["us", "united states", "u5a"])
def test_bad_country_rejected(sc, bad):
    with pytest.raises(AdsMcpError) as exc:
        read.get_search_performance(_req(country=bad), None)
    assert exc.value.status_code == 400
    assert sc.calls == []


def test_bad_page_match_rejected(sc):
    with pytest.raises(AdsMcpError):
        read.get_search_performance(_req(page="/x", pageMatch="fuzzy"), None)


def test_explicit_dates_override_range(sc):
    read.get_search_performance(_req(startDate="2026-09-01", endDate="2026-09-30", dateRange="LAST_7_DAYS"), None)
    body = sc.calls[0][1]
    assert (body["startDate"], body["endDate"]) == ("2026-09-01", "2026-09-30")


@pytest.mark.parametrize("payload", [
    {"startDate": "2026-09-01"},
    {"startDate": "2026-09-30", "endDate": "2026-09-01"},
    {"startDate": "09/01/2026", "endDate": "2026-09-30"},
])
def test_bad_explicit_dates_rejected(sc, payload):
    with pytest.raises(AdsMcpError):
        read.get_search_performance(_req(**payload), None)


def test_date_dimension_allowed(sc):
    sc.responder = lambda body: {"rows": [{"keys": ["2026-11-01"], "clicks": 1, "impressions": 10, "ctr": 0.1, "position": 5}]}
    out = read.get_search_performance(_req(dimension="date"), None)
    assert out["data"]["rows"][0]["date"] == "2026-11-01"


def test_filters_echoed_in_response(sc):
    out = read.get_search_performance(_req(page="/mariachi/*", country="usa"), None)
    assert out["data"]["filters"] == {"page": "/mariachi/", "pageMatch": "prefix", "country": "usa"}


# ---------------------------------------------------------------- compare periods


def _agg(clicks, impressions, position):
    return {"rows": [{"keys": [], "clicks": clicks, "impressions": impressions,
                      "ctr": clicks / impressions if impressions else 0, "position": position}]}


def _responder_by_window(before, after, us_factor=0.5):
    """Return aggregate rows depending on window start date and country filter."""
    def respond(body):
        is_us = any(f["dimension"] == "country" for f in _filters(body))
        clicks, impr, pos = before if body["startDate"] < "2026-11-01" else after
        if is_us:
            return _agg(int(clicks * us_factor), int(impr * us_factor), pos)
        return _agg(clicks, impr, pos)
    return respond


def test_compare_windows_and_deltas(sc):
    sc.responder = _responder_by_window(before=(10, 1000, 7.0), after=(30, 1000, 6.0))
    out = read.compare_periods(_req(page="/guides/mariachi-funeral-songs", changeDate="2026-11-01", days=14), None)
    data = out["data"]
    assert data["before"] == {"start": "2026-10-18", "end": "2026-10-31", "days": 14}
    assert data["after"] == {"start": "2026-11-01", "end": "2026-11-14", "days": 14}
    assert data["baselineOnly"] is False
    all_ = data["results"]["all"]
    assert all_["before"]["ctrPct"] == 1.0
    assert all_["after"]["ctrPct"] == 3.0
    assert all_["delta"]["clicks"] == 20
    assert all_["delta"]["ctrPctPoints"] == 2.0
    assert all_["delta"]["position"] == -1.0
    assert all_["delta"]["clicksPctChange"] == 200.0
    assert data["results"]["usa"]["before"]["clicks"] == 5
    assert data["tooEarly"] is False


def test_compare_ctr_is_summed_not_averaged(sc):
    # API returns ctr that disagrees with clicks/impressions; we recompute.
    sc.responder = lambda body: {"rows": [{"keys": [], "clicks": 3, "impressions": 200, "ctr": 0.9, "position": 4.0}]}
    out = read.compare_periods(_req(page="/x", changeDate="2026-11-01", days=7, countries=["all"]), None)
    assert out["data"]["results"]["all"]["before"]["ctrPct"] == 1.5


def test_compare_after_window_capped_at_data_lag(sc):
    sc.responder = _responder_by_window(before=(5, 500, 8.0), after=(5, 500, 8.0))
    out = read.compare_periods(_req(page="/x", changeDate="2026-11-15", days=28), None)
    data = out["data"]
    assert data["after"] == {"start": "2026-11-15", "end": "2026-11-24", "days": 10}
    assert data["tooEarly"] is True
    assert any("10 days" in r for r in data["tooEarlyReasons"])
    assert data["results"]["all"]["after"]["clicksPerDay"] == 0.5


def test_compare_low_impressions_too_early(sc):
    sc.responder = _responder_by_window(before=(1, 50, 9.0), after=(2, 60, 9.0))
    out = read.compare_periods(_req(page="/x", changeDate="2026-10-01", days=28), None)
    data = out["data"]
    assert data["tooEarly"] is True
    assert any("impressions" in r for r in data["tooEarlyReasons"])
    assert data["results"]["usa"]["tooEarly"] is True


def test_compare_thresholds_configurable(sc):
    sc.responder = _responder_by_window(before=(1, 50, 9.0), after=(2, 60, 9.0))
    out = read.compare_periods(_req(page="/x", changeDate="2026-10-01", days=28, minImpressions=10, countries=["all"]), None)
    assert out["data"]["tooEarly"] is False


def test_compare_future_change_date_is_baseline_only(sc):
    sc.responder = _responder_by_window(before=(42, 5063, 6.7), after=(0, 0, 0))
    out = read.compare_periods(_req(page="/guides/mariachi-funeral-songs", changeDate="2026-11-28", days=28), None)
    data = out["data"]
    assert data["baselineOnly"] is True
    assert data["after"] is None
    # before window capped to last day with data
    assert data["before"] == {"start": "2026-10-31", "end": "2026-11-24", "days": 25}
    assert data["results"]["all"]["after"] is None
    assert data["results"]["all"]["delta"] is None
    assert data["tooEarly"] is True
    # Only before-window queries were made (one per country scope).
    assert len(sc.calls) == 2


def test_compare_zero_impressions_safe(sc):
    sc.responder = lambda body: {"rows": []}
    out = read.compare_periods(_req(page="/x", changeDate="2026-10-01", days=7), None)
    r = out["data"]["results"]["all"]
    assert r["before"]["ctrPct"] == 0.0
    assert r["before"]["position"] is None
    assert r["delta"]["clicksPctChange"] is None


def test_compare_sends_page_and_country_filters(sc):
    read.compare_periods(_req(page="/services*", changeDate="2026-10-01", days=7, countries=["usa"]), None)
    for _, body in sc.calls:
        filters = _filters(body)
        assert {"dimension": "country", "operator": "equals", "expression": "usa"} in filters
        assert {"dimension": "page", "operator": "includingRegex",
                "expression": r"^https?://[^/]+/services"} in filters
        assert body.get("dimensions", []) == []


@pytest.mark.parametrize("payload", [
    {"changeDate": "2026-10-01"},                       # page missing
    {"page": "/x"},                                     # changeDate missing
    {"page": "/x", "changeDate": "2026-13-01"},
    {"page": "/x", "changeDate": "2026-10-01", "days": 0},
    {"page": "/x", "changeDate": "2026-10-01", "days": 400},
    {"page": "/x", "changeDate": "2026-10-01", "countries": ["united states"]},
    {"page": "/x", "changeDate": "2026-10-01", "countries": []},
])
def test_compare_bad_input(sc, payload):
    with pytest.raises(AdsMcpError) as exc:
        read.compare_periods(_req(**payload), None)
    assert exc.value.status_code == 400


def test_compare_change_date_with_no_before_data_rejected(sc):
    # before window would start after the last data day
    with pytest.raises(AdsMcpError):
        read.compare_periods(_req(page="/x", changeDate="2027-02-01", days=7), None)


def test_upstream_error_is_502(sc):
    sc.fail_with = RuntimeError("quota")
    with pytest.raises(AdsMcpError) as exc:
        read.compare_periods(_req(page="/x", changeDate="2026-10-01", days=7), None)
    assert exc.value.status_code == 502
