"""Search Console read tools — real Google Search Console API implementation."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from shared.responses import build_success_response
from shared.runtime_config import load_platform_runtime_config

# Search Console data lags ~3 days; the last day treated as available is today - 3.
DATA_LAG_DAYS = 3
DIMENSIONS = ("query", "page", "country", "device", "date")
PAGE_MATCHES = ("exact", "prefix", "contains")
_COUNTRY_RE = re.compile(r"^[a-z]{3}$")
_REQUIRED_KEYS = ("site_url", "client_id", "client_secret", "refresh_token")

DEFAULT_COMPARE_DAYS = 28
MAX_COMPARE_DAYS = 180
DEFAULT_MIN_AFTER_DAYS = 14
DEFAULT_MIN_IMPRESSIONS = 100


def _build_client(config: dict[str, Any]):
    """Build an authenticated Search Console service client."""
    creds = Credentials(
        token=None,
        refresh_token=config["refresh_token"],
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    service = build("searchconsole", "v1", credentials=creds, cache_discovery=False)
    return service, config["site_url"]


def _today() -> date:
    return date.today()


def _last_data_day() -> date:
    return _today() - timedelta(days=DATA_LAG_DAYS)


def _bad_request(tool: str, message: str) -> AdsMcpError:
    return AdsMcpError(status_code=400, error_code="REQUEST_INVALID", message=message, tool=tool)


def _date_range_to_dates(date_range: str) -> tuple[str, str]:
    days = {
        "LAST_7_DAYS": 7,
        "LAST_28_DAYS": 28,
        "LAST_30_DAYS": 30,
        "LAST_90_DAYS": 90,
    }.get(date_range.upper(), 30)
    end = _last_data_day()
    start = end - timedelta(days=days)
    return start.isoformat(), end.isoformat()


def _parse_date(value: Any, field: str, tool: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise _bad_request(tool, f"{field} must be an ISO date (YYYY-MM-DD), got '{value}'.") from exc


def _resolve_dates(payload: dict[str, Any], tool: str) -> tuple[str, str]:
    start, end = payload.get("startDate"), payload.get("endDate")
    if start is None and end is None:
        return _date_range_to_dates(payload.get("dateRange", "LAST_30_DAYS"))
    if start is None or end is None:
        raise _bad_request(tool, "startDate and endDate must be given together.")
    start_d = _parse_date(start, "startDate", tool)
    end_d = _parse_date(end, "endDate", tool)
    if start_d > end_d:
        raise _bad_request(tool, "startDate must be on or before endDate.")
    return start_d.isoformat(), end_d.isoformat()


def _normalize_page(page: Any, page_match: Any, tool: str) -> tuple[str, str]:
    """Return (page without trailing '*', match type)."""
    page = str(page or "").strip()
    if not page or page == "*":
        raise _bad_request(tool, "page must be a URL, path, or path prefix ending in '*'.")
    if page_match is None:
        page_match = "prefix" if page.endswith("*") else "exact"
    if page_match not in PAGE_MATCHES:
        raise _bad_request(tool, f"pageMatch must be one of {', '.join(PAGE_MATCHES)}.")
    return page.rstrip("*"), page_match


def _page_filter(page: str, page_match: str) -> dict[str, str]:
    """Build a Search Console page filter.

    Relative paths match on any host (www, non-www, http, https), which keeps a
    page's numbers together while duplicate hosts are still indexed.
    """
    if page_match == "contains":
        return {"dimension": "page", "operator": "contains", "expression": page}
    absolute = page.startswith(("http://", "https://"))
    if absolute and page_match == "exact":
        return {"dimension": "page", "operator": "equals", "expression": page}
    if absolute:
        pattern = "^" + re.escape(page)
    else:
        path = page if page.startswith("/") else "/" + page
        pattern = r"^https?://[^/]+" + re.escape(path)
    if page_match == "exact":
        pattern += "$"
    return {"dimension": "page", "operator": "includingRegex", "expression": pattern}


def _normalize_country(country: Any, tool: str) -> str | None:
    """Return a lowercase ISO-3166 alpha-3 code, or None for all countries."""
    if country is None:
        return None
    code = str(country).strip().lower()
    if code in ("", "all"):
        return None
    if not _COUNTRY_RE.match(code):
        raise _bad_request(tool, f"country must be an ISO-3 code like 'usa' or 'mex', or 'all'; got '{country}'.")
    return code


def _filter_groups(page_filter: dict[str, str] | None, country: str | None) -> list[dict[str, Any]]:
    filters = []
    if page_filter:
        filters.append(page_filter)
    if country:
        filters.append({"dimension": "country", "operator": "equals", "expression": country})
    return [{"groupType": "and", "filters": filters}] if filters else []


def _client(config: dict[str, Any], tool: str):
    try:
        return _build_client(config)
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="Could not build the Search Console client.",
            tool=tool,
            details={"reason": str(exc)},
        ) from exc


def _execute(service, site_url: str, body: dict[str, Any], tool: str) -> dict[str, Any]:
    try:
        return service.searchanalytics().query(siteUrl=site_url, body=body).execute()
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="Search Console API request failed.",
            tool=tool,
            details={"reason": str(exc)},
        ) from exc


def get_search_performance(req: ToolRequest, request_id: str | None) -> dict:
    """Return top queries/pages from Search Console with impressions, clicks, CTR, position.

    Optional payload filters: page (+ pageMatch), country, startDate/endDate.
    """
    tool = "get_search_performance"
    config = load_platform_runtime_config(
        platform="search-console",
        business_key=req.businessKey,
        required_keys=_REQUIRED_KEYS,
        tool=tool,
    )

    payload = req.payload or {}
    date_range_str = payload.get("dateRange", "LAST_30_DAYS")
    dimension = payload.get("dimension", "query")
    limit = int(payload.get("limit", 25))

    if dimension not in DIMENSIONS:
        raise _bad_request(tool, f"Invalid dimension '{dimension}'. Must be one of {', '.join(DIMENSIONS)}.")

    page = page_match = None
    page_filter = None
    if payload.get("page") is not None:
        page, page_match = _normalize_page(payload["page"], payload.get("pageMatch"), tool)
        page_filter = _page_filter(page, page_match)
    country = _normalize_country(payload.get("country"), tool)
    start_date, end_date = _resolve_dates(payload, tool)

    body: dict[str, Any] = {
        "startDate": start_date,
        "endDate": end_date,
        "dimensions": [dimension],
        "rowLimit": limit,
        "startRow": 0,
    }
    groups = _filter_groups(page_filter, country)
    if groups:
        body["dimensionFilterGroups"] = groups

    service, site_url = _client(config, tool)
    response = _execute(service, site_url, body, tool)

    rows = []
    for row in response.get("rows", []):
        rows.append({
            dimension: row["keys"][0],
            "clicks": row.get("clicks", 0),
            "impressions": row.get("impressions", 0),
            "ctrPct": round(row.get("ctr", 0) * 100, 2),
            "position": round(row.get("position", 0), 1),
        })

    totals = {
        "clicks": sum(r["clicks"] for r in rows),
        "impressions": sum(r["impressions"] for r in rows),
    }
    filters = {"page": page, "pageMatch": page_match, "country": country}
    filter_note = ", ".join(f"{k}={v}" for k, v in filters.items() if v and k != "pageMatch")

    return build_success_response(
        service="search-console",
        tool=tool,
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=(
            f"Search Console: {totals['clicks']} clicks, {totals['impressions']} impressions "
            f"({start_date}..{end_date}, by {dimension}{'; ' + filter_note if filter_note else ''})."
        ),
        data={
            "dateRange": date_range_str,
            "dimension": dimension,
            "siteUrl": config["site_url"],
            "dateStart": start_date,
            "dateEnd": end_date,
            "filters": filters,
            "totals": totals,
            "rows": rows,
        },
        freshness={"state": "live"},
    )


# ---------------------------------------------------------------- compare periods


def _window(start: date, end: date) -> dict[str, Any]:
    return {"start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days + 1}


def _aggregate(service, site_url: str, window: dict[str, Any], page_filter: dict[str, str],
               country: str | None, tool: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "startDate": window["start"],
        "endDate": window["end"],
        "dimensions": [],
        "rowLimit": 1,
        "dimensionFilterGroups": _filter_groups(page_filter, country),
    }
    rows = _execute(service, site_url, body, tool).get("rows", [])
    clicks = sum(r.get("clicks", 0) for r in rows)
    impressions = sum(r.get("impressions", 0) for r in rows)
    position = None
    if impressions:
        # Impression-weighted, in case the API ever returns more than one row.
        position = round(sum(r.get("position", 0) * r.get("impressions", 0) for r in rows) / impressions, 1)
    days = window["days"]
    return {
        "clicks": clicks,
        "impressions": impressions,
        "ctrPct": round(clicks / impressions * 100, 2) if impressions else 0.0,
        "position": position,
        "clicksPerDay": round(clicks / days, 2),
        "impressionsPerDay": round(impressions / days, 1),
    }


def _pct_change(before: float, after: float) -> float | None:
    if not before:
        return None
    return round((after - before) / before * 100, 1)


def _delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    position = None
    if before["position"] is not None and after["position"] is not None:
        position = round(after["position"] - before["position"], 1)
    return {
        "clicks": after["clicks"] - before["clicks"],
        "impressions": after["impressions"] - before["impressions"],
        "clicksPctChange": _pct_change(before["clicks"], after["clicks"]),
        "impressionsPctChange": _pct_change(before["impressions"], after["impressions"]),
        "clicksPerDayPctChange": _pct_change(before["clicksPerDay"], after["clicksPerDay"]),
        "ctrPctPoints": round(after["ctrPct"] - before["ctrPct"], 2),
        "position": position,  # negative = moved up
    }


def _int_param(payload: dict[str, Any], key: str, default: int, lo: int, hi: int, tool: str) -> int:
    raw = payload.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise _bad_request(tool, f"{key} must be an integer.") from exc
    if not lo <= value <= hi:
        raise _bad_request(tool, f"{key} must be between {lo} and {hi}.")
    return value


def compare_periods(req: ToolRequest, request_id: str | None) -> dict:
    """Compare a page (or page prefix) N days before vs after a change date.

    Payload: page (required), pageMatch, changeDate (required, YYYY-MM-DD, first day
    the change was live), days (default 28), countries (default ["usa", "all"]),
    minAfterDays (default 14), minImpressions (default 100).

    When changeDate has no data after it yet, returns the before window only
    (baselineOnly=true) — use that to record a baseline before editing a page.
    """
    tool = "compare_periods"
    payload = req.payload or {}

    if payload.get("page") is None:
        raise _bad_request(tool, "page is required.")
    page, page_match = _normalize_page(payload["page"], payload.get("pageMatch"), tool)
    if payload.get("changeDate") is None:
        raise _bad_request(tool, "changeDate is required (YYYY-MM-DD, first day the change was live).")
    change = _parse_date(payload["changeDate"], "changeDate", tool)
    days = _int_param(payload, "days", DEFAULT_COMPARE_DAYS, 1, MAX_COMPARE_DAYS, tool)
    min_after_days = _int_param(payload, "minAfterDays", DEFAULT_MIN_AFTER_DAYS, 1, MAX_COMPARE_DAYS, tool)
    min_impressions = _int_param(payload, "minImpressions", DEFAULT_MIN_IMPRESSIONS, 0, 10_000_000, tool)

    raw_countries = payload.get("countries", ["usa", "all"])
    if isinstance(raw_countries, str):
        raw_countries = [raw_countries]
    if not raw_countries:
        raise _bad_request(tool, "countries must list at least one ISO-3 code or 'all'.")
    scopes: list[tuple[str, str | None]] = []
    for c in raw_countries:
        code = _normalize_country(c, tool)
        label = code or "all"
        if label not in (s[0] for s in scopes):
            scopes.append((label, code))

    last_day = _last_data_day()
    before_start = change - timedelta(days=days)
    before_end = min(change - timedelta(days=1), last_day)
    if before_start > before_end:
        raise _bad_request(
            tool,
            f"No Search Console data before {change.isoformat()} yet (last day with data is {last_day.isoformat()}).",
        )
    before = _window(before_start, before_end)
    after = None
    if change <= last_day:
        after = _window(change, min(change + timedelta(days=days - 1), last_day))
    baseline_only = after is None

    config = load_platform_runtime_config(
        platform="search-console",
        business_key=req.businessKey,
        required_keys=_REQUIRED_KEYS,
        tool=tool,
    )
    service, site_url = _client(config, tool)
    page_filter = _page_filter(page, page_match)

    results: dict[str, Any] = {}
    top_reasons: list[str] = []
    if baseline_only:
        top_reasons.append(f"No data after {change.isoformat()} yet (baseline only).")
    elif after["days"] < min_after_days:
        top_reasons.append(f"After window has {after['days']} days of data; need at least {min_after_days}.")

    for label, code in scopes:
        b = _aggregate(service, site_url, before, page_filter, code, tool)
        a = None if baseline_only else _aggregate(service, site_url, after, page_filter, code, tool)
        reasons = list(top_reasons)
        if a is not None and a["impressions"] < min_impressions:
            reasons.append(f"{label}: {a['impressions']} impressions after the change; need at least {min_impressions}.")
        results[label] = {
            "before": b,
            "after": a,
            "delta": None if a is None else _delta(b, a),
            "tooEarly": bool(reasons),
            "tooEarlyReasons": reasons,
        }

    # Overall flag follows the all-countries scope when present, else the first scope.
    lead_label = "all" if "all" in results else scopes[0][0]
    too_early_reasons = results[lead_label]["tooEarlyReasons"]
    lead = results[lead_label]

    if baseline_only:
        summary = (
            f"Baseline for {page} ({lead_label}, {before['start']}..{before['end']}): "
            f"{lead['before']['clicks']} clicks, {lead['before']['impressions']} impr, "
            f"{lead['before']['ctrPct']}% CTR, pos {lead['before']['position']}."
        )
    else:
        summary = (
            f"{page} ({lead_label}) CTR {lead['before']['ctrPct']}% -> {lead['after']['ctrPct']}%, "
            f"clicks {lead['before']['clicks']} -> {lead['after']['clicks']}, "
            f"pos {lead['before']['position']} -> {lead['after']['position']}"
            f"{' (too early to judge)' if too_early_reasons else ''}."
        )

    return build_success_response(
        service="search-console",
        tool=tool,
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=summary,
        data={
            "siteUrl": config["site_url"],
            "page": page,
            "pageMatch": page_match,
            "pageFilter": page_filter,
            "changeDate": change.isoformat(),
            "lastDataDay": last_day.isoformat(),
            "before": before,
            "after": after,
            "baselineOnly": baseline_only,
            "tooEarly": bool(too_early_reasons),
            "tooEarlyReasons": too_early_reasons,
            "results": results,
        },
        freshness={"state": "live"},
    )
