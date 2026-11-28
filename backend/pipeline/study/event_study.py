"""Market reaction engine: market-model event study on adjusted NSE prices
(spec 6.8, guideline 16).

Log returns of adjusted close. Market model alpha/beta by OLS against Nifty 500
over days [-250, -30] relative to day 0 (>= 120 observations, else excluded as
short_history). AR(t) = R(t) - (alpha + beta * Rm(t)) for t in [-5, +20].
Returns across a missing (no-trade) day are left missing, never interpolated.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.config import PROCESSED_DIR
from pipeline.prices.calendar import TradingCalendar
from pipeline.study.sector_map import MARKET_INDEX, SECTOR_INDEX_CANDIDATES, ew_label

log = logging.getLogger("study.event_study")

EST_START, EST_END = -250, -30          # estimation window, inclusive
MIN_EST_OBS = 120
WIN_START, WIN_END = -5, 20             # event window, inclusive
WINDOW = np.arange(WIN_START, WIN_END + 1)
Z = -WIN_START                          # offset of day 0 inside the window arrays
CIRCUIT_MIN_MOVE = 0.019                # a locked day (high == low) with a >= ~2% move


@dataclass
class MarketData:
    calendar: TradingCalendar
    symbols: list[str]
    sym_pos: dict[str, int]
    ret: np.ndarray        # (T, S) log returns, NaN where either close is missing
    vol: np.ndarray        # (T, S) volume (adjusted), NaN when not traded
    turnover: np.ndarray   # (T, S) traded value in rupees
    dp: np.ndarray         # (T, S) delivery %
    locked: np.ndarray     # (T, S) high == low with a >= ~2% move (circuit proxy)
    mkt: np.ndarray        # (T,) Nifty 500 log returns
    indices: dict[str, np.ndarray]   # sector index log returns, aligned to the calendar

    @property
    def n_days(self) -> int:
        return len(self.calendar)

    def pos(self, day: dt.date) -> int:
        return self.calendar.index(day)


def _log_returns(close: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.full_like(close, np.nan)
        r[1:] = np.log(close[1:] / close[:-1])
    return r


def load_market_data(prices_dir=PROCESSED_DIR / "prices_adj", index_dir=PROCESSED_DIR / "index_levels",
                     symbols: set[str] | None = None) -> MarketData:
    cal = TradingCalendar.from_parquet()
    days = pd.Index(pd.to_datetime(pd.Series(cal.days)), name="date")
    cols = ["symbol", "date", "high", "low", "close", "volume", "turnover", "deliv_per"]
    px = pd.read_parquet(prices_dir, columns=cols)
    if symbols is not None:
        px = px[px["symbol"].isin(symbols)]
    px["date"] = pd.to_datetime(px["date"])

    def grid(col: str) -> pd.DataFrame:
        return px.pivot_table(index="date", columns="symbol", values=col, aggfunc="last").reindex(days)

    close = grid("close")
    syms = list(close.columns)
    close_a = close.to_numpy(dtype=float)
    ret = _log_returns(close_a)
    high = grid("high").reindex(columns=syms).to_numpy(dtype=float)
    low = grid("low").reindex(columns=syms).to_numpy(dtype=float)
    vol = grid("volume").reindex(columns=syms).to_numpy(dtype=float)
    turnover = grid("turnover").reindex(columns=syms).to_numpy(dtype=float)
    dp = grid("deliv_per").reindex(columns=syms).to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        locked = (high == low) & (np.abs(ret) >= CIRCUIT_MIN_MOVE)

    idx = pd.read_parquet(index_dir, columns=["index_name", "date", "close"])
    idx["date"] = pd.to_datetime(idx["date"])
    wide = idx.pivot_table(index="date", columns="index_name", values="close", aggfunc="last").reindex(days)
    wanted = {MARKET_INDEX} | {n for cands in SECTOR_INDEX_CANDIDATES.values() for n in cands}
    indices = {name: _log_returns(wide[name].to_numpy(dtype=float)) for name in wanted if name in wide.columns}
    if MARKET_INDEX not in indices:
        raise RuntimeError(f"{MARKET_INDEX} missing from index levels")
    return MarketData(cal, syms, {s: i for i, s in enumerate(syms)}, ret, vol, turnover, dp, locked,
                      indices[MARKET_INDEX], indices)


def _window(a: np.ndarray, t0: int) -> np.ndarray:
    """a[t0-5 .. t0+20], padded with NaN past either end of the series."""
    out = np.full(len(WINDOW), np.nan)
    lo, hi = t0 + WIN_START, t0 + WIN_END + 1
    src_lo, src_hi = max(lo, 0), min(hi, len(a))
    if src_lo < src_hi:
        out[src_lo - lo:src_hi - lo] = a[src_lo:src_hi]
    return out


@dataclass
class EventResult:
    ar: np.ndarray          # AR for t in [-5, +20]
    alpha: float
    beta: float
    resid_std: float
    est_n: int
    ar0: float | None
    car_0_1: float | None
    car_0_5: float | None
    car_0_20: float | None
    pre_drift: float | None
    scar_0_1: float | None
    missing_days: int       # sessions in [0, +5] without a return


def _car(ar: np.ndarray, start: int, end: int, closed: bool) -> float | None:
    """Sum of available ARs over [start, end]; None if the window has not closed
    or has no observation at all."""
    if not closed:
        return None
    seg = ar[Z + start:Z + end + 1]
    return float(np.nansum(seg)) if np.isfinite(seg).any() else None


def market_model_event(r: np.ndarray, m: np.ndarray, t0: int, n_days: int,
                       market_adjusted: bool = False) -> EventResult | str:
    """Event-study outputs for one series around day index t0.
    Returns a reason string when the event must be excluded.
    market_adjusted=True uses AR = R - Rm (alpha 0, beta 1), for the sector
    study's simple-difference version."""
    lo, hi = t0 + EST_START, t0 + EST_END
    if lo < 0:
        return "short_history"
    x, y = m[lo:hi + 1], r[lo:hi + 1]
    ok = np.isfinite(x) & np.isfinite(y)
    n = int(ok.sum())
    if n < MIN_EST_OBS:
        return "short_history"
    x, y = x[ok], y[ok]
    if market_adjusted:
        alpha, beta = 0.0, 1.0
    else:
        vx = x.var()
        if vx <= 0:
            return "degenerate_market"
        beta = float(((x - x.mean()) * (y - y.mean())).mean() / vx)
        alpha = float(y.mean() - beta * x.mean())
    resid = y - (alpha + beta * x)
    sigma = float(resid.std(ddof=2 if not market_adjusted else 1))
    ar = _window(r, t0) - (alpha + beta * _window(m, t0))

    def closed(k: int) -> bool:
        return t0 + k < n_days

    car01 = _car(ar, 0, 1, closed(1))
    return EventResult(
        ar=ar, alpha=alpha, beta=beta, resid_std=sigma, est_n=n,
        ar0=_car(ar, 0, 0, closed(0)), car_0_1=car01, car_0_5=_car(ar, 0, 5, closed(5)),
        car_0_20=_car(ar, 0, 20, closed(20)), pre_drift=_car(ar, -5, -1, t0 - 5 >= 0),
        scar_0_1=(car01 / (sigma * np.sqrt(2))) if car01 is not None and sigma > 0 else None,
        missing_days=int((~np.isfinite(ar[Z:Z + 6])).sum()) if closed(5) else int((~np.isfinite(ar[Z:Z + 2])).sum()),
    )


def abnormal_volume_delivery(md: MarketData, s: int, t0: int) -> tuple[float | None, float | None]:
    lo, hi = t0 + EST_START, t0 + EST_END + 1
    v_est = md.vol[lo:hi, s]
    v_est = v_est[np.isfinite(v_est) & (v_est > 0)]
    v0 = md.vol[t0, s]
    abn_v = float(np.log(v0 / v_est.mean())) if v_est.size and np.isfinite(v0) and v0 > 0 else None
    d_est = md.dp[lo:hi, s]
    d_est = d_est[np.isfinite(d_est)]
    d0 = md.dp[t0, s]
    abn_d = float(d0 - d_est.mean()) if d_est.size and np.isfinite(d0) else None
    return abn_v, abn_d


def equal_weight_series(md: MarketData, members: dict[str, list[str]], min_members: int = 3) -> dict[str, np.ndarray]:
    """Equal-weighted daily log return of each industry's Nifty 500 members."""
    out: dict[str, np.ndarray] = {}
    for industry, syms in members.items():
        cols = [md.sym_pos[s] for s in syms if s in md.sym_pos]
        if len(cols) >= min_members:
            sub = md.ret[:, cols]
            counts = np.isfinite(sub).sum(axis=1)
            with np.errstate(invalid="ignore"):
                ew = np.where(counts >= min_members, np.nansum(sub, axis=1) / np.maximum(counts, 1), np.nan)
            out[industry] = ew
    return out


def sector_series(md: MarketData, industry: str | None, t0: int,
                  ew: dict[str, np.ndarray]) -> tuple[str, np.ndarray] | None:
    """Benchmark return series for an industry: the first candidate index with
    data across the estimation window up to day 0, else the equal-weighted
    portfolio of its Nifty 500 members."""
    if not industry:
        return None
    lo = max(t0 + EST_START, 0)
    for name in SECTOR_INDEX_CANDIDATES.get(industry, []):
        series = md.indices.get(name)
        if series is not None and np.isfinite(series[lo:t0 + 1]).mean() > 0.9:
            return name, series
    if industry in ew:
        return ew_label(industry), ew[industry]
    return None
