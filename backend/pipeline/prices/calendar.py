"""Trading calendar = the set of dates with a CM bhavcopy (spec 6.1, guideline 16).
No hand-maintained holiday lists. A missing file is re-checked once before the
date is recorded as non-trading."""
from __future__ import annotations

import bisect
import datetime as dt
import json
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from app.config import PROCESSED_DIR, RAW_DIR

CALENDAR_PATH = PROCESSED_DIR / "trading_calendar.parquet"
NON_TRADING_PATH = RAW_DIR / "bhavcopy" / "_non_trading_days.json"


class TradingCalendar:
    def __init__(self, dates: Iterable[dt.date]) -> None:
        self._days: list[dt.date] = sorted(set(dates))
        self._pos = {d: i for i, d in enumerate(self._days)}

    def __len__(self) -> int:
        return len(self._days)

    @property
    def days(self) -> list[dt.date]:
        return list(self._days)

    @property
    def first(self) -> dt.date:
        return self._days[0]

    @property
    def last(self) -> dt.date:
        return self._days[-1]

    def is_trading_day(self, d: dt.date) -> bool:
        return d in self._pos

    def index(self, d: dt.date) -> int:
        """Position of a trading day. Raises KeyError for non-trading days."""
        return self._pos[d]

    def on_or_after(self, d: dt.date) -> dt.date | None:
        i = bisect.bisect_left(self._days, d)
        return self._days[i] if i < len(self._days) else None

    def next_trading_day(self, d: dt.date) -> dt.date | None:
        """First trading day strictly after d."""
        i = bisect.bisect_right(self._days, d)
        return self._days[i] if i < len(self._days) else None

    def previous_trading_day(self, d: dt.date) -> dt.date | None:
        """Last trading day strictly before d."""
        i = bisect.bisect_left(self._days, d)
        return self._days[i - 1] if i > 0 else None

    def offset(self, d: dt.date, n: int) -> dt.date | None:
        """Trading day n sessions away from trading day d (n may be negative)."""
        j = self._pos[d] + n
        return self._days[j] if 0 <= j < len(self._days) else None

    def between(self, start: dt.date, end: dt.date) -> list[dt.date]:
        lo = bisect.bisect_left(self._days, start)
        hi = bisect.bisect_right(self._days, end)
        return self._days[lo:hi]

    # -- persistence -----------------------------------------------------
    def to_parquet(self, path: Path = CALENDAR_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"date": self._days, "day_index": range(len(self._days))}).to_parquet(path, index=False)

    @classmethod
    def from_parquet(cls, path: Path = CALENDAR_PATH) -> TradingCalendar:
        df = pd.read_parquet(path)
        return cls(pd.to_datetime(df["date"]).dt.date)


# -- non-trading-day registry (avoids re-requesting known holidays) -------
def load_non_trading(path: Path = NON_TRADING_PATH) -> set[dt.date]:
    if not path.exists():
        return set()
    return {dt.date.fromisoformat(s) for s in json.loads(path.read_text(encoding="utf-8"))}


def save_non_trading(days: set[dt.date], path: Path = NON_TRADING_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(d.isoformat() for d in days), indent=0), encoding="utf-8")
