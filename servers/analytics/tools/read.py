"""GA4 Analytics read tools — real Google Analytics Data API implementation."""

from __future__ import annotations

from typing import Any

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from datetime import date

from google.analytics.data_v1beta.types import (
    DateRange,
    Dimension,
    Filter,
    FilterExpression,
    Metric,
    RunReportRequest,
    OrderBy,
)
from google.oauth2.credentials import Credentials

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from shared.responses import build_success_response
from shared.runtime_config import load_platform_runtime_config


def _build_client(config: dict[str, Any]) -> tuple[BetaAnalyticsDataClient, str]:
    """Build an authenticated GA4 client and return (client, property_id)."""
    creds = Credentials(
        token=None,
        refresh_token=config["refresh_token"],
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    client = BetaAnalyticsDataClient(credentials=creds)
    property_id = str(config["property_id"])
    return client, property_id


_DATE_RANGE_MAP = {
    "LAST_7_DAYS": "7daysAgo",
    "LAST_14_DAYS": "14daysAgo",
    "LAST_28_DAYS": "28daysAgo",
    "LAST_30_DAYS": "30daysAgo",
    "THIS_MONTH": "30daysAgo",  # approximate
    "LAST_90_DAYS": "90daysAgo",
}


def _resolve_date_range(date_range: str) -> tuple[str, str]:
    start = _DATE_RANGE_MAP.get(date_range.upper(), "30daysAgo")
    return start, "today"


def get_traffic_overview(req: ToolRequest, request_id: str | None) -> dict:
    """Return GA4 session/user/conversion data broken down by channel."""
    config = load_platform_runtime_config(
        platform="analytics",
        business_key=req.businessKey,
        required_keys=("property_id", "client_id", "client_secret", "refresh_token"),
        tool="get_traffic_overview",
    )

    date_range_str = (req.payload or {}).get("dateRange", "LAST_30_DAYS")
    start_date, end_date = _resolve_date_range(date_range_str)

    try:
        client, property_id = _build_client(config)
        response = client.run_report(
            RunReportRequest(
                property=f"properties/{property_id}",
                dimensions=[
                    Dimension(name="sessionDefaultChannelGroup"),
                ],
                metrics=[
                    Metric(name="sessions"),
                    Metric(name="totalUsers"),
                    Metric(name="bounceRate"),
                    Metric(name="conversions"),
                    Metric(name="averageSessionDuration"),
                ],
                date_ranges=[DateRange(start_date=start_date, end_date=end_date)],
                order_bys=[
                    OrderBy(
                        metric=OrderBy.MetricOrderBy(metric_name="sessions"),
                        desc=True,
                    )
                ],
                limit=20,
            )
        )
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="GA4 API request failed.",
            tool="get_traffic_overview",
            details={"reason": str(exc)},
        ) from exc

    rows = []
    for row in response.rows:
        channel = row.dimension_values[0].value
        sessions = int(row.metric_values[0].value)
        users = int(row.metric_values[1].value)
        bounce_rate = round(float(row.metric_values[2].value) * 100, 1)
        conversions = int(row.metric_values[3].value)
        avg_duration_s = round(float(row.metric_values[4].value), 1)
        rows.append({
            "channel": channel,
            "sessions": sessions,
            "users": users,
            "bounceRatePct": bounce_rate,
            "conversions": conversions,
            "avgSessionDurationSec": avg_duration_s,
        })

    totals = {
        "sessions": sum(r["sessions"] for r in rows),
        "users": sum(r["users"] for r in rows),
        "conversions": sum(r["conversions"] for r in rows),
    }

    return build_success_response(
        service="analytics",
        tool="get_traffic_overview",
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=f"GA4 traffic overview: {totals['sessions']} sessions, {totals['conversions']} conversions ({date_range_str}).",
        data={
            "dateRange": date_range_str,
            "propertyId": config["property_id"],
            "totals": totals,
            "byChannel": rows,
        },
        freshness={"state": "live"},
    )


def get_top_pages(req: ToolRequest, request_id: str | None) -> dict:
    """Return top landing pages by sessions."""
    config = load_platform_runtime_config(
        platform="analytics",
        business_key=req.businessKey,
        required_keys=("property_id", "client_id", "client_secret", "refresh_token"),
        tool="get_top_pages",
    )

    date_range_str = (req.payload or {}).get("dateRange", "LAST_30_DAYS")
    limit = int((req.payload or {}).get("limit", 10))
    start_date, end_date = _resolve_date_range(date_range_str)

    try:
        client, property_id = _build_client(config)
        response = client.run_report(
            RunReportRequest(
                property=f"properties/{property_id}",
                dimensions=[Dimension(name="pagePath")],
                metrics=[
                    Metric(name="sessions"),
                    Metric(name="conversions"),
                    Metric(name="bounceRate"),
                ],
                date_ranges=[DateRange(start_date=start_date, end_date=end_date)],
                order_bys=[
                    OrderBy(
                        metric=OrderBy.MetricOrderBy(metric_name="sessions"),
                        desc=True,
                    )
                ],
                limit=limit,
            )
        )
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="GA4 API request failed.",
            tool="get_top_pages",
            details={"reason": str(exc)},
        ) from exc

    rows = []
    for row in response.rows:
        rows.append({
            "page": row.dimension_values[0].value,
            "sessions": int(row.metric_values[0].value),
            "conversions": int(row.metric_values[1].value),
            "bounceRatePct": round(float(row.metric_values[2].value) * 100, 1),
        })

    return build_success_response(
        service="analytics",
        tool="get_top_pages",
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=f"Top {len(rows)} pages by sessions ({date_range_str}).",
        data={"dateRange": date_range_str, "pages": rows},
        freshness={"state": "live"},
    )


# Los Angeles plus the confirmed service cities (see the SEO CTR program spec).
LA_AREA_CITIES: tuple[str, ...] = (
    "Los Angeles",
    "Beverly Hills",
    "Whittier",
    "Downey",
    "Pasadena",
    "La Habra",
    "Altadena",
    "West Hollywood",
    "Hollywood",
    "Santa Monica",
    "Compton",
)
_PAGE_DIMENSIONS = ("landingPage", "pagePath")
_PAGE_MATCH_TYPES = {
    "exact": Filter.StringFilter.MatchType.EXACT,
    "prefix": Filter.StringFilter.MatchType.BEGINS_WITH,
    "contains": Filter.StringFilter.MatchType.CONTAINS,
}
_PAGE_CITY_ROW_LIMIT = 10_000
_TOP_CITIES_PER_PAGE = 10


def _bad_request(tool: str, message: str) -> AdsMcpError:
    return AdsMcpError(status_code=400, error_code="REQUEST_INVALID", message=message, tool=tool)


def _explicit_or_preset_dates(payload: dict[str, Any], tool: str) -> tuple[str, str, str]:
    """Return (start, end, label). Explicit startDate/endDate win over dateRange."""
    start, end = payload.get("startDate"), payload.get("endDate")
    if start is None and end is None:
        label = payload.get("dateRange", "LAST_30_DAYS")
        s, e = _resolve_date_range(label)
        return s, e, label
    if start is None or end is None:
        raise _bad_request(tool, "startDate and endDate must be given together.")
    try:
        start_d, end_d = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    except ValueError as exc:
        raise _bad_request(tool, "startDate and endDate must be ISO dates (YYYY-MM-DD).") from exc
    if start_d > end_d:
        raise _bad_request(tool, "startDate must be on or before endDate.")
    return start_d.isoformat(), end_d.isoformat(), f"{start_d.isoformat()}..{end_d.isoformat()}"


def get_page_city_performance(req: ToolRequest, request_id: str | None) -> dict:
    """Sessions and conversions per page, split into LA-area cities vs everywhere else.

    Payload: startDate/endDate or dateRange; page (path; trailing '*' = prefix) with
    optional pageMatch (exact|prefix|contains); pageDimension (landingPage|pagePath,
    default landingPage); cities (overrides the LA-area list); topCities.
    """
    tool = "get_page_city_performance"
    payload = req.payload or {}

    start_date, end_date, range_label = _explicit_or_preset_dates(payload, tool)

    page_dim = payload.get("pageDimension", "landingPage")
    if page_dim not in _PAGE_DIMENSIONS:
        raise _bad_request(tool, f"pageDimension must be one of {', '.join(_PAGE_DIMENSIONS)}.")

    page = payload.get("page")
    page_match = payload.get("pageMatch")
    dimension_filter = None
    if page is not None:
        page = str(page).strip()
        if page_match is None:
            page_match = "prefix" if page.endswith("*") else "exact"
        if page_match not in _PAGE_MATCH_TYPES:
            raise _bad_request(tool, f"pageMatch must be one of {', '.join(_PAGE_MATCH_TYPES)}.")
        page = page.rstrip("*")
        if not page:
            raise _bad_request(tool, "page must not be empty.")
        dimension_filter = FilterExpression(filter=Filter(
            field_name=page_dim,
            string_filter=Filter.StringFilter(match_type=_PAGE_MATCH_TYPES[page_match], value=page),
        ))

    cities = payload.get("cities")
    if cities is None:
        cities = list(LA_AREA_CITIES)
    elif not cities or not all(isinstance(c, str) and c.strip() for c in cities):
        raise _bad_request(tool, "cities must be a non-empty list of city names.")
    la_set = {c.strip().lower() for c in cities}
    top_n = int(payload.get("topCities", _TOP_CITIES_PER_PAGE))

    config = load_platform_runtime_config(
        platform="analytics",
        business_key=req.businessKey,
        required_keys=("property_id", "client_id", "client_secret", "refresh_token"),
        tool=tool,
    )

    try:
        client, property_id = _build_client(config)
        report_kwargs: dict[str, Any] = dict(
            property=f"properties/{property_id}",
            dimensions=[Dimension(name=page_dim), Dimension(name="city")],
            metrics=[Metric(name="sessions"), Metric(name="conversions")],
            date_ranges=[DateRange(start_date=start_date, end_date=end_date)],
            order_bys=[OrderBy(metric=OrderBy.MetricOrderBy(metric_name="sessions"), desc=True)],
            limit=_PAGE_CITY_ROW_LIMIT,
        )
        if dimension_filter is not None:
            report_kwargs["dimension_filter"] = dimension_filter
        response = client.run_report(RunReportRequest(**report_kwargs))
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="GA4 API request failed.",
            tool=tool,
            details={"reason": str(exc)},
        ) from exc

    def _bucket() -> dict[str, int]:
        return {"sessions": 0, "conversions": 0}

    pages: dict[str, dict[str, Any]] = {}
    totals: dict[str, Any] = {"sessions": 0, "conversions": 0, "laArea": _bucket(), "other": _bucket()}
    for row in response.rows:
        page_value = row.dimension_values[0].value
        city = row.dimension_values[1].value
        sessions = int(float(row.metric_values[0].value))
        conversions = int(float(row.metric_values[1].value))
        in_la = city.strip().lower() in la_set
        entry = pages.setdefault(page_value, {
            "page": page_value, "sessions": 0, "conversions": 0,
            "laArea": _bucket(), "other": _bucket(), "topCities": [],
        })
        bucket_key = "laArea" if in_la else "other"
        for target in (entry, totals):
            target["sessions"] += sessions
            target["conversions"] += conversions
            target[bucket_key]["sessions"] += sessions
            target[bucket_key]["conversions"] += conversions
        entry["topCities"].append({"city": city, "sessions": sessions, "conversions": conversions, "laArea": in_la})

    page_rows = sorted(pages.values(), key=lambda p: p["sessions"], reverse=True)
    for p in page_rows:
        p["topCities"] = sorted(p["topCities"], key=lambda c: c["sessions"], reverse=True)[:top_n]

    row_count = getattr(response, "row_count", 0) or len(response.rows)
    truncated = row_count > len(response.rows)
    truncated_note = " Truncated: narrow the page filter." if truncated else ""

    return build_success_response(
        service="analytics",
        tool=tool,
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=(
            f"GA4 {len(page_rows)} pages ({range_label}): {totals['sessions']} sessions / "
            f"{totals['conversions']} conversions; LA-area {totals['laArea']['sessions']} / "
            f"{totals['laArea']['conversions']}.{truncated_note}"
        ),
        data={
            "dateRange": range_label,
            "dateStart": start_date,
            "dateEnd": end_date,
            "propertyId": config["property_id"],
            "pageDimension": page_dim,
            "pageFilter": None if page is None else {"page": page, "pageMatch": page_match},
            "laAreaCities": list(cities),
            "truncated": truncated,
            "totals": totals,
            "pages": page_rows,
        },
        freshness={"state": "live"},
    )
