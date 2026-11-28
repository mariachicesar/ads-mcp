"""Search Console MCP server — FastMCP protocol layer.

Wraps the Search Console service and exposes it via the MCP protocol for Claude Desktop.

Run via stdio (for Claude Desktop):
    python servers/search-console/mcp_server.py

Required env vars:
    ADS_MCP_REQUIRE_SIGNED_REQUESTS  — set to "false" for local dev
"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from typing import Annotated, Callable

from fastmcp import FastMCP
from pydantic import Field

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tools.read import compare_periods, get_search_performance

mcp = FastMCP(
    name="search-console",
    instructions=(
        "Tools for viewing Google Search Console organic search data. "
        "Requires site_url in the business config (local-dev-config.json or Secrets Manager). "
        "business_key identifies any onboarded client (see clients/*.json) — not limited to a fixed list."
    ),
)


def _run_tool(tool_name: str, fn: Callable[[], dict]) -> dict:
    try:
        return fn()
    except AdsMcpError as exc:
        return exc.to_response(service="search-console", request_id=None)
    except Exception as exc:
        return AdsMcpError(
            status_code=500,
            error_code="INTERNAL_ERROR",
            message="Unhandled tool error.",
            tool=tool_name,
            details={"reason": str(exc)},
        ).to_response(service="search-console", request_id=None)


_BUSINESS_KEY_DESC = "Business key for any onboarded client, e.g. 'rnr-electrician', 'gq-painting', 'el-cuis' — not limited to these examples."
_PAGE_DESC = (
    "Page to filter on. A path like '/en/services' matches that page on any host (www, non-www, http, https); "
    "end it with '*' for a prefix ('/mariachi/*'); a full https:// URL matches exactly."
)
_PAGE_MATCH_DESC = "Override how page matches: 'exact', 'prefix', or 'contains' (contains catches /en/ and es versions together)."


@mcp.tool()
def search_console_get_search_performance(
    business_key: Annotated[str, Field(description=_BUSINESS_KEY_DESC)],
    date_range: Annotated[str, Field(description="Date range: LAST_7_DAYS, LAST_28_DAYS, LAST_30_DAYS, LAST_90_DAYS. Ignored when start_date and end_date are set.")] = "LAST_30_DAYS",
    dimension: Annotated[str, Field(description="Group results by: 'query', 'page', 'country', 'device', or 'date'")] = "query",
    limit: Annotated[int, Field(description="Max rows to return", ge=1, le=1000)] = 25,
    page: Annotated[str | None, Field(description=_PAGE_DESC)] = None,
    page_match: Annotated[str | None, Field(description=_PAGE_MATCH_DESC)] = None,
    country: Annotated[str | None, Field(description="ISO-3 country code to filter on, e.g. 'usa', 'mex'. Omit or 'all' for every country.")] = None,
    start_date: Annotated[str | None, Field(description="Custom start date YYYY-MM-DD (with end_date). Data lags ~3 days.")] = None,
    end_date: Annotated[str | None, Field(description="Custom end date YYYY-MM-DD (with start_date).")] = None,
) -> dict:
    """Get organic search performance from Search Console: clicks, impressions, CTR, and average position.

    Optionally filter to one page or page prefix and/or one country.
    """
    payload = {"dateRange": date_range, "dimension": dimension, "limit": limit}
    for key, value in (("page", page), ("pageMatch", page_match), ("country", country),
                       ("startDate", start_date), ("endDate", end_date)):
        if value is not None:
            payload[key] = value
    req = ToolRequest(businessKey=business_key, payload=payload)
    return _run_tool("search_console_get_search_performance", lambda: get_search_performance(req, request_id=None))


@mcp.tool()
def search_console_compare_periods(
    business_key: Annotated[str, Field(description=_BUSINESS_KEY_DESC)],
    page: Annotated[str, Field(description=_PAGE_DESC)],
    change_date: Annotated[str, Field(description="First day the change was live, YYYY-MM-DD. A date with no data after it yet returns a baseline (before window only).")],
    days: Annotated[int, Field(description="Days in each window (before and after)", ge=1, le=180)] = 28,
    countries: Annotated[list[str] | None, Field(description="Country scopes to report: ISO-3 codes and/or 'all'. Default ['usa', 'all'].")] = None,
    page_match: Annotated[str | None, Field(description=_PAGE_MATCH_DESC)] = None,
    min_after_days: Annotated[int, Field(description="After window shorter than this is flagged too early", ge=1, le=180)] = 14,
    min_impressions: Annotated[int, Field(description="After-window impressions below this are flagged too early", ge=0)] = 100,
) -> dict:
    """Read-only before/after report for a page: clicks, impressions, CTR and position N days before vs after a change date.

    Reports US and all countries by default, with a tooEarly flag when the after window is
    under 14 days or has under 100 impressions. Use with mariachi-cuis/docs/seo/change-log.md.
    """
    payload = {"page": page, "changeDate": change_date, "days": days,
               "minAfterDays": min_after_days, "minImpressions": min_impressions}
    if countries is not None:
        payload["countries"] = countries
    if page_match is not None:
        payload["pageMatch"] = page_match
    req = ToolRequest(businessKey=business_key, payload=payload)
    return _run_tool("search_console_compare_periods", lambda: compare_periods(req, request_id=None))


if __name__ == "__main__":
    mcp.run()
