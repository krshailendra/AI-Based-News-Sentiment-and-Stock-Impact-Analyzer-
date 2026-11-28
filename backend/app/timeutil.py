"""Time helpers. Storage is UTC; IST is for parsing exchange times and display.
IST is a fixed UTC+05:30 offset (India has no DST), so no tz database is needed."""
from __future__ import annotations

import datetime as dt

IST = dt.timezone(dt.timedelta(hours=5, minutes=30), name="IST")
UTC = dt.UTC

_NSE_FORMATS = ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M", "%d%m%Y%H%M%S")


def now_utc() -> dt.datetime:
    return dt.datetime.now(UTC)


def today_ist() -> dt.date:
    return dt.datetime.now(IST).date()


def parse_ist(value: str | None) -> dt.datetime | None:
    """Parse an NSE timestamp (IST, naive in the source) into an aware UTC datetime."""
    if not value:
        return None
    text = value.strip()
    for fmt in _NSE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=IST).astimezone(UTC)
        except ValueError:
            continue
    return None


def to_ist(ts: dt.datetime) -> dt.datetime:
    if ts.tzinfo is None:          # SQLite returns naive datetimes; they are stored as UTC
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(IST)
