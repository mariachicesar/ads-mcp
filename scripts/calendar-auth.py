#!/usr/bin/env python3
"""One-time setup: give ads-mcp READ-ONLY access to a business's bookings calendar.

Used by analytics_get_bookings_by_lead_source. Run it locally, sign in with the
Google account that owns the calendar, and it writes the config straight to
AWS Secrets Manager at /ads-mcp/{business_key}/calendar/config. The refresh
token is never printed.

The token is requested with the calendar.readonly scope only, so nothing that
uses it can create, change or delete calendar events: Google rejects the write.

Usage (Git Bash):
    GOOGLE_OAUTH_CLIENT_ID=... GOOGLE_OAUTH_CLIENT_SECRET=... \\
        python scripts/calendar-auth.py --business-key el-cuis [--calendar-id ID] [--dry-run]

Use the same "Desktop app" OAuth client as the website's calendar integration
(mariachi-cuis GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET). Without
--calendar-id, the script picks the calendar named "Mariachi El Cuis — Bookings",
or lists the calendars it can see so you can pass one.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
DEFAULT_CALENDAR_NAME = "Mariachi El Cuis — Bookings"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--business-key", required=True)
    parser.add_argument("--calendar-id", help="Calendar ID; default: find by name")
    parser.add_argument("--calendar-name", default=DEFAULT_CALENDAR_NAME)
    parser.add_argument("--dry-run", action="store_true", help="Sign in and find the calendar, but don't write the secret")
    args = parser.parse_args()

    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
    client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET first.")
        return 1

    from google.auth.transport.requests import AuthorizedSession
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uris": ["http://127.0.0.1"],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=[READONLY_SCOPE],
    )
    print("Opening your browser. Sign in with the Google account that owns the bookings calendar.")
    print("Google will ask for permission to *see* your calendars (read only).")
    creds = flow.run_local_server(host="127.0.0.1", port=0, access_type="offline", prompt="consent")

    granted = set(creds.scopes or [])
    if granted != {READONLY_SCOPE}:
        print(f"Refusing to save: expected only {READONLY_SCOPE}, got {sorted(granted)}.")
        return 1
    if not creds.refresh_token:
        print("Google returned no refresh token. Remove the app's access at myaccount.google.com/permissions and retry.")
        return 1

    session = AuthorizedSession(creds)
    resp = session.get("https://www.googleapis.com/calendar/v3/users/me/calendarList", timeout=30)
    resp.raise_for_status()
    calendars = resp.json().get("items") or []

    calendar_id = args.calendar_id
    if not calendar_id:
        matches = [c for c in calendars if c.get("summary") == args.calendar_name]
        if len(matches) != 1:
            print(f'Could not find exactly one calendar named "{args.calendar_name}". Calendars visible:')
            for c in calendars:
                print(f"  {c.get('summary')!r}: {c.get('id')}")
            print("Re-run with --calendar-id <id>.")
            return 1
        calendar_id = matches[0]["id"]
    elif not any(c.get("id") == calendar_id for c in calendars):
        print(f"Warning: {calendar_id} is not in this account's calendar list; the report may fail.")

    secret_id = f"/ads-mcp/{args.business_key}/calendar/config"
    print(f"Calendar: {calendar_id}")
    if args.dry_run:
        print(f"Dry run: would write client_id, client_secret, refresh_token, calendar_id to {secret_id}.")
        return 0

    from shared.config import get_settings
    from shared.secrets import put_secret

    put_secret(
        secret_id,
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": creds.refresh_token,
            "calendar_id": calendar_id,
            "scope": READONLY_SCOPE,
        },
        get_settings(),
    )
    print(f"Saved to Secrets Manager: {secret_id}. Reconnect the analytics MCP server to pick it up.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
