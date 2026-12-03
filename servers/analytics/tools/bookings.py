"""Bookings by lead source, read from the business's Google Calendar.

READ-ONLY BY DESIGN. This module must never create, change or delete a
calendar event:
- The OAuth token is requested with the `calendar.readonly` scope only
  (scripts/calendar-auth.py), so Google itself rejects any write.
- The credentials built here are pinned to that same scope.
- The only HTTP call is a GET on the events list (`_list_events`).
tests/analytics/test_bookings.py checks all three.

The calendar is the one durable record of every booking (the website has no
database). The mariachi-cuis site writes these events:
- "HOLD — awaiting deposit — <name>": slot held, deposit not paid yet.
- "Booking confirmed — <name>": deposit received (Stripe webhook, or /admin
  "Send agreement" for Zelle / phone deposits).
Each description has "Deposit paid: $N", "Balance due: $N", "Hours: N" lines,
and since 2026-12 a "Lead source: <value>" line (contract defined in
mariachi-cuis src/lib/lead-source.ts; do not rename the values there without
updating LEAD_SOURCES here).

A booking is counted in the month it was made (the event's `created` time,
in Los Angeles time), not the month of the performance: that is the month
whose ad spend produced it.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from shared.responses import build_success_response
from shared.runtime_config import load_platform_runtime_config

READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
LA = ZoneInfo("America/Los_Angeles")

LEAD_SOURCES = ("facebook", "google_ads", "google_organic", "referral", "repeat", "other")
UNKNOWN = "unknown"

CONFIRMED_PREFIX = "Booking confirmed —"
HOLD_PREFIX = "HOLD —"

# Bookings entered after the performance already happened (backfilled in
# /admin) still have an event date before the month; look back this far.
LOOKBACK_DAYS = 120
MAX_PAGES = 20

_TOOL = "get_bookings_by_lead_source"

_LEAD_RE = re.compile(r"^\s*Lead source:\s*(\S+)\s*$", re.MULTILINE | re.IGNORECASE)
_DEPOSIT_RE = re.compile(r"^\s*Deposit paid:\s*\$?\s*([\d,]+(?:\.\d+)?)", re.MULTILINE | re.IGNORECASE)
_BALANCE_RE = re.compile(r"^\s*Balance due:\s*\$?\s*([\d,]+(?:\.\d+)?)", re.MULTILINE | re.IGNORECASE)
_HOURS_RE = re.compile(r"^\s*Hours:\s*([\d.]+)", re.MULTILINE | re.IGNORECASE)
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _invalid(message: str, **details: Any) -> AdsMcpError:
    return AdsMcpError(status_code=400, error_code="REQUEST_INVALID", message=message, tool=_TOOL, details=details)


def _money(pattern: re.Pattern[str], text: str) -> float | None:
    m = pattern.search(text)
    return float(m.group(1).replace(",", "")) if m else None


def parse_lead_source(description: str) -> str:
    """The event's lead source, or 'unknown' when the line is missing or not a known value."""
    m = _LEAD_RE.search(description or "")
    if not m:
        return UNKNOWN
    value = m.group(1).strip().lower()
    return value if value in LEAD_SOURCES else UNKNOWN


def parse_booking(event: dict[str, Any]) -> dict[str, Any]:
    description = event.get("description") or ""
    deposit = _money(_DEPOSIT_RE, description)
    balance = _money(_BALANCE_RE, description)
    hours_match = _HOURS_RE.search(description)
    start = event.get("start") or {}
    return {
        "summary": event.get("summary") or "",
        "leadSource": parse_lead_source(description),
        "deposit": deposit,
        "balanceDue": balance,
        "value": (deposit or 0) + (balance or 0) if deposit is not None or balance is not None else None,
        "hours": float(hours_match.group(1)) if hours_match else None,
        "eventDate": (start.get("dateTime") or start.get("date") or "")[:10],
        "bookedAt": _created_la(event).isoformat() if event.get("created") else None,
    }


def _created_la(event: dict[str, Any]) -> datetime:
    raw = event["created"].replace("Z", "+00:00")
    return datetime.fromisoformat(raw).astimezone(LA)


def month_bounds(month: str) -> tuple[datetime, datetime]:
    """[start, end) of a YYYY-MM month in Los Angeles time."""
    m = _MONTH_RE.match(month or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise _invalid("month must be YYYY-MM, e.g. '2026-11'.", month=month)
    year, mon = int(m.group(1)), int(m.group(2))
    start = datetime(year, mon, 1, tzinfo=LA)
    end = datetime(year + (mon == 12), mon % 12 + 1, 1, tzinfo=LA)
    return start, end


def _previous_month(today: date) -> str:
    first = today.replace(day=1)
    last_month = first - timedelta(days=1)
    return f"{last_month.year:04d}-{last_month.month:02d}"


def _build_session(config: dict[str, Any]) -> AuthorizedSession:
    creds = Credentials(
        token=None,
        refresh_token=config["refresh_token"],
        client_id=config["client_id"],
        client_secret=config["client_secret"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=[READONLY_SCOPE],
    )
    return AuthorizedSession(creds)


def _list_events(session: Any, calendar_id: str, *, time_min: datetime, updated_min: datetime) -> list[dict[str, Any]]:
    """GET every event that could have been created on or after updated_min. Read only."""
    url = EVENTS_URL.format(calendar_id=quote(calendar_id, safe=""))
    params: dict[str, Any] = {
        "timeMin": time_min.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        # An event is always updated at or after it is created, so this keeps
        # the list to events touched since the month began.
        "updatedMin": updated_min.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "singleEvents": "true",
        "showDeleted": "false",
        "maxResults": 2500,
    }
    events: list[dict[str, Any]] = []
    for _ in range(MAX_PAGES):
        resp = session.get(url, params=params, timeout=30)
        if resp.status_code != 200:
            raise AdsMcpError(
                status_code=502,
                error_code="UPSTREAM_ERROR",
                message="Google Calendar API request failed.",
                tool=_TOOL,
                details={"status": resp.status_code, "reason": resp.text[:500]},
            )
        body = resp.json()
        events.extend(body.get("items") or [])
        token = body.get("nextPageToken")
        if not token:
            break
        params["pageToken"] = token
    return events


def summarize(events: list[dict[str, Any]], start: datetime, end: datetime) -> dict[str, Any]:
    by_source = {s: {"bookings": 0, "deposits": 0.0, "value": 0.0, "hours": 0.0} for s in (*LEAD_SOURCES, UNKNOWN)}
    confirmed: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    for event in events:
        if not event.get("created") or event.get("status") == "cancelled":
            continue
        if not start <= _created_la(event) < end:
            continue
        summary = (event.get("summary") or "").strip()
        if summary.startswith(CONFIRMED_PREFIX):
            booking = parse_booking(event)
            confirmed.append(booking)
            row = by_source[booking["leadSource"]]
            row["bookings"] += 1
            row["deposits"] += booking["deposit"] or 0
            row["value"] += booking["value"] or 0
            row["hours"] += booking["hours"] or 0
        elif summary.startswith(HOLD_PREFIX):
            holds.append(parse_booking(event))

    rows = [
        {"leadSource": source, **{k: round(v, 2) if isinstance(v, float) else v for k, v in vals.items()}}
        for source, vals in by_source.items()
        if vals["bookings"]
    ]
    rows.sort(key=lambda r: r["bookings"], reverse=True)
    totals = {
        "bookings": len(confirmed),
        "deposits": round(sum(b["deposit"] or 0 for b in confirmed), 2),
        "value": round(sum(b["value"] or 0 for b in confirmed), 2),
        "hours": round(sum(b["hours"] or 0 for b in confirmed), 2),
        "unknownSource": by_source[UNKNOWN]["bookings"],
        "pendingHolds": len(holds),
    }
    confirmed.sort(key=lambda b: b["bookedAt"] or "")
    holds.sort(key=lambda b: b["bookedAt"] or "")
    return {"totals": totals, "bySource": rows, "bookings": confirmed, "pendingHolds": holds}


def get_bookings_by_lead_source(req: ToolRequest, request_id: str | None) -> dict:
    payload = req.payload or {}
    month = payload.get("month") or _previous_month(datetime.now(LA).date())
    start, end = month_bounds(month)

    config = load_platform_runtime_config(
        platform="calendar",
        business_key=req.businessKey,
        required_keys=("calendar_id", "client_id", "client_secret", "refresh_token"),
        tool=_TOOL,
    )

    try:
        session = _build_session(config)
        events = _list_events(
            session,
            str(config["calendar_id"]),
            time_min=start - timedelta(days=LOOKBACK_DAYS),
            updated_min=start,
        )
    except AdsMcpError:
        raise
    except Exception as exc:
        raise AdsMcpError(
            status_code=502,
            error_code="UPSTREAM_ERROR",
            message="Google Calendar API request failed.",
            tool=_TOOL,
            details={"reason": str(exc)},
        ) from exc

    result = summarize(events, start, end)
    totals = result["totals"]
    parts = ", ".join(f"{r['leadSource']} {r['bookings']}" for r in result["bySource"]) or "none"
    warnings = []
    if totals["unknownSource"]:
        warnings.append(
            f"{totals['unknownSource']} booking(s) have no lead source line "
            "(made before the field existed, or edited by hand)."
        )
    return build_success_response(
        service="analytics",
        tool=_TOOL,
        mode="read",
        business_key=req.businessKey,
        request_id=request_id,
        summary=(
            f"{month}: {totals['bookings']} confirmed bookings ({parts}); "
            f"${totals['deposits']:,.0f} deposits, ${totals['value']:,.0f} booked value; "
            f"{totals['pendingHolds']} holds still awaiting deposit."
        ),
        data={"month": month, "timezone": "America/Los_Angeles", "countedBy": "booking created date", **result},
        warnings=warnings or None,
    )
