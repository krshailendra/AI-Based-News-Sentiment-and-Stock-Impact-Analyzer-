"""Analog events (spec 6.9): what happened after similar past stories.

Pool: past story-company pairs with the same event type, link kind (direct /
sector exposure) and sector group, whose CAR[0,+5] window had closed before the
new story's first-seen time (no lookahead). Nearest K by day-0 sentiment score,
SUE and size bucket. Fewer than MIN_ANALOGS -> "too few similar past stories",
and nothing numeric is shown. Coverage is ignored: it is not known at alert time.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pipeline.impact.features import SIZE_LABELS
from pipeline.prices.calendar import TradingCalendar

MIN_ANALOGS = 10
K = 30
WINDOW_SESSIONS = 5
_SIZE_RANK = {label: i for i, label in enumerate(SIZE_LABELS)}


@dataclass
class AnalogResult:
    n: int
    enough: bool
    median_car_5: float | None = None
    pct_positive: float | None = None
    iqr: tuple[float, float] | None = None
    pool_size: int = 0
    story_ids: list[int] | None = None

    def as_dict(self) -> dict:
        return {"n": self.n, "enough": self.enough, "pool_size": self.pool_size,
                "median_car_5": self.median_car_5, "pct_positive": self.pct_positive,
                "iqr": list(self.iqr) if self.iqr else None, "story_ids": self.story_ids,
                "message": None if self.enough else "too few similar past stories"}


class AnalogIndex:
    """History of study rows (with closed [0,+5] windows) for analog lookups."""

    def __init__(self, history: pd.DataFrame, cal: TradingCalendar) -> None:
        h = history.dropna(subset=["car_0_5"]).copy()
        h["day0"] = pd.to_datetime(h["day0"]).dt.date
        h["closed_on"] = [cal.offset(d, WINDOW_SESSIONS) if cal.is_trading_day(d) else None for d in h["day0"]]
        h = h.dropna(subset=["closed_on"])
        h["size_rank"] = h["size_bucket"].map(_SIZE_RANK).fillna(2) if "size_bucket" in h else 2
        self.h = h
        self._groups = {k: g for k, g in h.groupby(["event_type", "link_kind", "sector_group"])}

    def find(self, event_type: str, link_kind: str, sector_group: str, first_seen: dt.datetime,
             sentiment_score: float | None, sue: float | None, size_bucket: str | None,
             exclude_story: int | None = None) -> AnalogResult:
        pool = self._groups.get((event_type, link_kind, sector_group))
        if pool is None:
            return AnalogResult(0, False)
        pool = pool[pool["closed_on"] < first_seen.date()]          # window closed before the alert
        if exclude_story is not None:
            pool = pool[pool["story_id"] != exclude_story]
        if len(pool) < MIN_ANALOGS:
            return AnalogResult(len(pool), False, pool_size=len(pool))
        s = 0.0 if sentiment_score is None or not np.isfinite(sentiment_score) else float(sentiment_score)
        dist = (pool["sentiment_score"].fillna(0.0) - s) ** 2
        if sue is not None and np.isfinite(sue):
            dist = dist + ((pool["sue"].fillna(0.0).clip(-4, 4) - np.clip(sue, -4, 4)) / 4) ** 2
        dist = dist + ((pool["size_rank"] - _SIZE_RANK.get(size_bucket or "", 2)) / 4) ** 2
        near = pool.assign(_d=dist.to_numpy()).nsmallest(K, "_d")
        car = near["car_0_5"].to_numpy()
        q25, q75 = np.percentile(car, [25, 75])
        return AnalogResult(len(near), True, round(float(np.median(car)), 6), round(float((car > 0).mean()), 4),
                            (round(float(q25), 6), round(float(q75), 6)), len(pool),
                            near["story_id"].astype(int).tolist())

    def agreement(self, result: AnalogResult, direction: str | None) -> float | None:
        """Share of the analogs that moved in the predicted direction."""
        if not result.enough or direction not in ("up", "down") or not result.story_ids:
            return None
        car = self.h[self.h["story_id"].isin(result.story_ids)]["car_0_5"].to_numpy()
        return float((car > 0).mean() if direction == "up" else (car < 0).mean())
