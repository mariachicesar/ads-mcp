from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.analytics.data_v1beta.types import Filter

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.service_import import load_service_module

read = load_service_module("analytics", "tools.read")

GA4_CONFIG = {"property_id": "554624356", "client_id": "id", "client_secret": "secret", "refresh_token": "rt"}


def _row(page, city, sessions, conversions):
    return SimpleNamespace(
        dimension_values=[SimpleNamespace(value=page), SimpleNamespace(value=city)],
        metric_values=[SimpleNamespace(value=str(sessions)), SimpleNamespace(value=str(conversions))],
    )


class _FakeData:
    def __init__(self):
        self.requests = []
        self.rows = []
        self.fail_with = None

    def run_report(self, request):
        self.requests.append(request)
        if self.fail_with:
            raise self.fail_with
        return SimpleNamespace(rows=list(self.rows), row_count=len(self.rows))


@pytest.fixture
def ga(monkeypatch):
    fake = _FakeData()
    monkeypatch.setattr(read, "load_platform_runtime_config", lambda **kw: GA4_CONFIG)
    monkeypatch.setattr(read, "_build_client", lambda config: (fake, config["property_id"]))
    return fake


def _req(**payload):
    return ToolRequest(businessKey="el-cuis", payload=payload)


def test_rollup_la_area_vs_other(ga):
    ga.rows = [
        _row("/book", "Los Angeles", 100, 10),
        _row("/book", "Whittier", 20, 3),
        _row("/book", "Mexico City", 50, 0),
        _row("/guides/mariachi-funeral-songs", "Guadalajara", 60, 0),
        _row("/guides/mariachi-funeral-songs", "Downey", 5, 0),
        _row("/book", "(not set)", 4, 1),
    ]
    out = read.get_page_city_performance(_req(startDate="2026-08-26", endDate="2026-11-24"), None)
    pages = {p["page"]: p for p in out["data"]["pages"]}
    book = pages["/book"]
    assert book["sessions"] == 174 and book["conversions"] == 14
    assert book["laArea"] == {"sessions": 120, "conversions": 13}
    assert book["other"] == {"sessions": 54, "conversions": 1}
    assert book["topCities"][0] == {"city": "Los Angeles", "sessions": 100, "conversions": 10, "laArea": True}
    funeral = pages["/guides/mariachi-funeral-songs"]
    assert funeral["laArea"]["sessions"] == 5
    # pages sorted by total sessions, desc
    assert [p["page"] for p in out["data"]["pages"]] == ["/book", "/guides/mariachi-funeral-songs"]
    assert out["data"]["totals"]["laArea"] == {"sessions": 125, "conversions": 13}


def test_request_shape_defaults(ga):
    read.get_page_city_performance(_req(startDate="2026-08-26", endDate="2026-11-24"), None)
    (req,) = ga.requests
    assert req.property == "properties/554624356"
    assert [d.name for d in req.dimensions] == ["landingPage", "city"]
    assert [m.name for m in req.metrics] == ["sessions", "conversions"]
    assert (req.date_ranges[0].start_date, req.date_ranges[0].end_date) == ("2026-08-26", "2026-11-24")
    assert not req.dimension_filter.filter.field_name  # no page filter


@pytest.mark.parametrize("page,match,expected_type,expected_value", [
    ("/book", None, Filter.StringFilter.MatchType.EXACT, "/book"),
    ("/mariachi/*", None, Filter.StringFilter.MatchType.BEGINS_WITH, "/mariachi/"),
    ("mariachi-funeral-songs", "contains", Filter.StringFilter.MatchType.CONTAINS, "mariachi-funeral-songs"),
])
def test_page_filter(ga, page, match, expected_type, expected_value):
    payload = {"page": page}
    if match:
        payload["pageMatch"] = match
    read.get_page_city_performance(_req(**payload), None)
    f = ga.requests[0].dimension_filter.filter
    assert f.field_name == "landingPage"
    assert f.string_filter.match_type == expected_type
    assert f.string_filter.value == expected_value


def test_page_path_dimension_option(ga):
    read.get_page_city_performance(_req(pageDimension="pagePath", page="/book"), None)
    req = ga.requests[0]
    assert req.dimensions[0].name == "pagePath"
    assert req.dimension_filter.filter.field_name == "pagePath"


def test_custom_cities_case_insensitive(ga):
    ga.rows = [_row("/book", "los angeles", 10, 1), _row("/book", "Whittier", 5, 0)]
    out = read.get_page_city_performance(_req(cities=["Los Angeles"]), None)
    book = out["data"]["pages"][0]
    assert book["laArea"] == {"sessions": 10, "conversions": 1}
    assert out["data"]["laAreaCities"] == ["Los Angeles"]


def test_default_city_list_covers_confirmed_service_cities():
    for city in ("Los Angeles", "Beverly Hills", "Whittier", "Downey", "Pasadena", "La Habra",
                 "Altadena", "West Hollywood", "Hollywood", "Santa Monica", "Compton"):
        assert city in read.LA_AREA_CITIES


def test_date_range_preset(ga):
    read.get_page_city_performance(_req(dateRange="LAST_90_DAYS"), None)
    dr = ga.requests[0].date_ranges[0]
    assert (dr.start_date, dr.end_date) == ("90daysAgo", "today")


@pytest.mark.parametrize("payload", [
    {"startDate": "2026-08-26"},
    {"startDate": "2026-11-24", "endDate": "2026-08-26"},
    {"pageDimension": "pageTitle"},
    {"page": "/x", "pageMatch": "fuzzy"},
    {"cities": []},
])
def test_bad_input(ga, payload):
    with pytest.raises(AdsMcpError) as exc:
        read.get_page_city_performance(_req(**payload), None)
    assert exc.value.status_code == 400
    assert ga.requests == []


def test_upstream_error_is_502(ga):
    ga.fail_with = RuntimeError("quota")
    with pytest.raises(AdsMcpError) as exc:
        read.get_page_city_performance(_req(), None)
    assert exc.value.status_code == 502
