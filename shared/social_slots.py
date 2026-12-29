"""Open posting slots for a business, from its profile's slot rules (America/Los_Angeles)."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from shared.scheduling import SCHEDULE_TZ

TAKEN_WINDOW = timedelta(minutes=30)
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _weekday_days(cfg: dict) -> set[int]:
    names = cfg.get("weekdayDays", DAY_NAMES[:5])
    try:
        days = {DAY_NAMES.index(name) for name in names}
    except ValueError:
        raise ValueError(f"weekdayDays {names!r} must use Mon-Fri.") from None
    if any(day >= 5 for day in days):
        raise ValueError(f"weekdayDays {names!r} must use Mon-Fri.")
    return days


def _weekend_days(cfg: dict) -> set[int]:
    names = cfg.get("weekendDays", DAY_NAMES[5:])
    try:
        days = {DAY_NAMES.index(name) for name in names}
    except ValueError:
        raise ValueError(f"weekendDays {names!r} must use Sat or Sun.") from None
    if any(day < 5 for day in days):
        raise ValueError(f"weekendDays {names!r} must use Sat or Sun.")
    return days


def _hhmm(value: str) -> time:
    return datetime.strptime(value, "%H:%M").time()


def _weekday_time(cfg: dict, override: str | None) -> time:
    if override is None:
        return _hhmm(cfg["weekdayDefault"])
    try:
        chosen = _hhmm(override)
    except ValueError:
        raise ValueError(f"weekday_time {override!r} must be HH:MM.") from None
    start, end = (_hhmm(v) for v in cfg["weekdayWindow"])
    if chosen.minute not in (0, 30) or not start <= chosen < end:
        raise ValueError(
            f"weekday_time {override} must be on the hour or half hour from {cfg['weekdayWindow'][0]} "
            f"to before {cfg['weekdayWindow'][1]}."
        )
    return chosen


def open_slots(profile: dict, *, now: datetime, taken: list[datetime], weekday_time: str | None = None) -> list[datetime]:
    cfg = profile["slots"]
    weekday = _weekday_time(cfg, weekday_time)
    weekend = [_hhmm(v) for v in cfg["weekend"]]
    weekday_days = _weekday_days(cfg)
    weekend_days = _weekend_days(cfg)
    earliest = now + timedelta(minutes=cfg["minLeadMinutes"])
    latest = now + timedelta(days=cfg["horizonDays"])
    today = now.astimezone(SCHEDULE_TZ).date()
    slots: list[datetime] = []
    for offset in range(cfg["horizonDays"] + 1):
        day = today + timedelta(days=offset)
        if day.weekday() in weekend_days:
            times = weekend
        elif day.weekday() in weekday_days:
            times = [weekday]
        else:
            times = []
        for t in times:
            slot = datetime.combine(day, t, tzinfo=SCHEDULE_TZ).astimezone(timezone.utc)
            if earliest <= slot <= latest and all(abs(slot - other) >= TAKEN_WINDOW for other in taken):
                slots.append(slot)
    return sorted(slots)
