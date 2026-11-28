"""Event-day mapping in IST (spec 6.8, guideline 16).

On a trading day: before 09:15 -> day 0 = that day, intraday=False;
09:15 to before 15:30 -> day 0 = that day, intraday=True;
from 15:30, or on a non-trading day -> day 0 = next trading day, intraday=False.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.timeutil import to_ist
from pipeline.prices.calendar import TradingCalendar

MARKET_OPEN = dt.time(9, 15)
MARKET_CLOSE = dt.time(15, 30)


@dataclass(frozen=True)
class DayZero:
    day0: dt.date
    intraday: bool


def map_event_day(event_time: dt.datetime, calendar: TradingCalendar) -> DayZero | None:
    """Return day 0 for an event timestamp, or None if day 0 is beyond the calendar
    (e.g. an after-hours filing whose next session has not happened yet)."""
    local = to_ist(event_time)
    d, t = local.date(), local.time()
    if calendar.is_trading_day(d) and t < MARKET_CLOSE:
        return DayZero(d, intraday=t >= MARKET_OPEN)
    nxt = calendar.next_trading_day(d)
    return DayZero(nxt, intraday=False) if nxt is not None else None
