from __future__ import annotations

import ast
from pathlib import Path

import pytest

from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.service_import import load_service_module

bookings = load_service_module("analytics", "tools.bookings")

CONFIG = {"calendar_id": "cal@group.calendar.google.com", "client_id": "id", "client_secret": "s", "refresh_token": "rt"}

# Description formats the mariachi-cuis site writes.
STRIPE_CONFIRMED = (
    "Package: hourly\nHours: 2\nAddress: 1 Main St\nPhone: 555\nDeposit paid: $200\nBalance due: $900\n"
    "Contract v3 signed by Ana at 2026-11-04\nLead source: google_ads"
)
ADMIN_ZELLE = (
    "Package: hourly\nHours: 3\nPrice per hour: $550\nTotal: $1,650\nAddress: x\nPhone: 1\n"
    "Deposit paid: $300\nBalance due: $1,350\nBooked by phone, signed by Luis\nLead source: facebook"
)
OLD_NO_SOURCE = "Package: seven_songs\nHours: 1\nAddress: x\nPhone: 1\nDeposit paid: $100\nBalance due: $330"
HOLD = "Package: hourly\nHours: 2\nAddress: x\nPhone: 1\nLead source: google_organic"


def _event(summary, description, created, start="2026-12-20T18:00:00-08:00", status="confirmed"):
    return {"summary": summary, "description": description, "created": created,
            "start": {"dateTime": start}, "status": status}


class _Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code, self.text = body, status, str(body)

    def json(self):
        return self._body


class _FakeSession:
    """Records calls; any method other than GET fails the test."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        return self.pages.pop(0)

    def __getattr__(self, name):
        raise AssertionError(f"calendar session used {name!r}; only GET is allowed")


@pytest.fixture
def cal(monkeypatch):
    holder = {}

    def build(config):
        return holder["session"]

    monkeypatch.setattr(bookings, "load_platform_runtime_config", lambda **kw: CONFIG)
    monkeypatch.setattr(bookings, "_build_session", build)
    return holder


def _run(month="2026-11"):
    return bookings.get_bookings_by_lead_source(ToolRequest(businessKey="el-cuis", payload={"month": month}), None)


def test_counts_confirmed_bookings_by_lead_source(cal):
    cal["session"] = _FakeSession([_Resp({"items": [
        _event("Booking confirmed — Ana", STRIPE_CONFIRMED, "2026-11-04T20:00:00.000Z"),
        _event("Booking confirmed — Luis", ADMIN_ZELLE, "2026-11-10T01:00:00.000Z"),
        _event("Booking confirmed — Old", OLD_NO_SOURCE, "2026-11-15T19:00:00.000Z"),
        _event("HOLD — awaiting deposit — Mia", HOLD, "2026-11-20T19:00:00.000Z"),
        _event("Dentist", "", "2026-11-05T19:00:00.000Z"),
    ]})])
    out = _run()
    data = out["data"]
    assert data["totals"] == {"bookings": 3, "deposits": 600.0, "value": 3180.0, "hours": 6.0,
                              "unknownSource": 1, "pendingHolds": 1}
    by = {r["leadSource"]: r for r in data["bySource"]}
    assert by["google_ads"]["bookings"] == 1 and by["google_ads"]["value"] == 1100.0
    assert by["facebook"]["deposits"] == 300.0 and by["facebook"]["value"] == 1650.0
    assert by["unknown"]["bookings"] == 1
    assert data["pendingHolds"][0]["leadSource"] == "google_organic"
    assert out["warnings"]


def test_month_edges_use_los_angeles_time(cal):
    cal["session"] = _FakeSession([_Resp({"items": [
        # Nov 1 00:30 LA = Nov 1 07:30Z -> November
        _event("Booking confirmed — A", STRIPE_CONFIRMED, "2026-11-01T07:30:00Z"),
        # Oct 31 23:30 LA = Nov 1 06:30Z -> October
        _event("Booking confirmed — B", STRIPE_CONFIRMED, "2026-11-01T06:30:00Z"),
        # Nov 30 23:30 LA = Dec 1 07:30Z -> November
        _event("Booking confirmed — C", STRIPE_CONFIRMED, "2026-12-01T07:30:00Z"),
        # Dec 1 00:30 LA -> December
        _event("Booking confirmed — D", STRIPE_CONFIRMED, "2026-12-01T08:30:00Z"),
    ]})])
    names = [b["summary"] for b in _run()["data"]["bookings"]]
    assert names == ["Booking confirmed — A", "Booking confirmed — C"]


def test_skips_cancelled_events(cal):
    cal["session"] = _FakeSession([_Resp({"items": [
        _event("Booking confirmed — X", STRIPE_CONFIRMED, "2026-11-04T20:00:00Z", status="cancelled"),
    ]})])
    assert _run()["data"]["totals"]["bookings"] == 0


def test_follows_pages_and_sends_read_only_query(cal):
    session = _FakeSession([
        _Resp({"items": [_event("Booking confirmed — A", STRIPE_CONFIRMED, "2026-11-04T20:00:00Z")], "nextPageToken": "p2"}),
        _Resp({"items": [_event("Booking confirmed — B", ADMIN_ZELLE, "2026-11-05T20:00:00Z")]}),
    ])
    cal["session"] = session
    assert _run()["data"]["totals"]["bookings"] == 2
    assert len(session.calls) == 2
    url, params = session.calls[0]
    assert url.endswith("/calendars/cal%40group.calendar.google.com/events")
    assert params["updatedMin"] == "2026-11-01T07:00:00Z"
    assert params["singleEvents"] == "true"
    assert session.calls[1][1]["pageToken"] == "p2"


def test_upstream_error(cal):
    cal["session"] = _FakeSession([_Resp({"error": "forbidden"}, status=403)])
    with pytest.raises(AdsMcpError) as exc:
        _run()
    assert exc.value.error_code == "UPSTREAM_ERROR"


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "nov", ""])
def test_rejects_bad_month(cal, month):
    with pytest.raises(AdsMcpError):
        bookings.month_bounds(month)


def test_lead_source_parsing():
    assert bookings.parse_lead_source("x\nLead source: google_ads") == "google_ads"
    assert bookings.parse_lead_source("Lead source: GOOGLE_ADS ") == "google_ads"
    assert bookings.parse_lead_source("Lead source: tiktok") == "unknown"
    assert bookings.parse_lead_source("") == "unknown"


# --- Read-only guarantees ---------------------------------------------------

def test_credentials_are_pinned_to_the_readonly_scope():
    session = bookings._build_session(CONFIG)
    assert list(session.credentials.scopes) == ["https://www.googleapis.com/auth/calendar.readonly"]


def test_auth_script_requests_only_the_readonly_scope():
    src = (Path(__file__).resolve().parents[2] / "scripts" / "calendar-auth.py").read_text(encoding="utf-8")
    assert 'READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"' in src
    assert "scopes=[READONLY_SCOPE]" in src
    assert "auth/calendar\"" not in src and "auth/calendar.events" not in src


def test_module_never_calls_a_write_method():
    src = Path(bookings.__file__).read_text(encoding="utf-8")
    called = {node.func.attr for node in ast.walk(ast.parse(src))
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert not called & {"post", "put", "patch", "delete", "insert", "update", "request"}
