"""Daily price update that needs only the processed stores (guideline 16).

`build-prices` + `adjust-prices` rebuild everything from the raw bhavcopy archive. A seed-only
install (docker compose on a clean clone) has no such archive, so the evening job used to skip and
prices froze at the seed date. This path appends new sessions instead:

1. fetch the raw files for the sessions after the last stored date (and recent corporate actions);
2. rebuild unadjusted history from the adjusted store: OHLC = adjusted x adj_factor, volume =
   adjusted / adj_factor, prev_close also x that day's own event factor (exact inverse of
   adjust.apply_adjustment);
3. append the new sessions, verify new splits/bonuses against the observed price jump
   (adjust.build_factors), and re-apply the adjustment to the whole history;
4. extend the trading calendar and the index levels; append BSE-only closes.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field

import pandas as pd

from app.config import PROCESSED_DIR, RAW_DIR
from app.timeutil import IST
from pipeline.ingest.indices import parse_indices
from pipeline.ingest.nse_corp_actions import parse_corp_actions
from pipeline.prices.adjust import apply_adjustment, build_factors
from pipeline.prices.build import (
    INDEX_LEVELS,
    BuildReport,
    _day_from_name,
    _raw_bhavcopies,
    _stage_day,
    _write_partitioned,
    apply_renames,
    load_renames,
)
from pipeline.prices.calendar import CALENDAR_PATH, TradingCalendar

log = logging.getLogger("prices.incremental")
PRICES_ADJ = PROCESSED_DIR / "prices_adj"
FACTORS_PATH = PROCESSED_DIR / "corp_action_factors.parquet"
CORP_ACTION_LOOKBACK = dt.timedelta(days=45)


@dataclass
class UpdateReport:
    last_before: dt.date | None = None
    last_after: dt.date | None = None
    new_sessions: list[dt.date] = field(default_factory=list)
    new_actions: int = 0
    rows: int = 0
    index_rows_added: int = 0
    bse: dict = field(default_factory=dict)


def last_stored_session() -> dt.date | None:
    if not PRICES_ADJ.exists():
        return None
    import duckdb

    glob = (PRICES_ADJ.as_posix() + "/**/*.parquet")
    v = duckdb.connect().execute(f"SELECT max(CAST(date AS DATE)) FROM read_parquet('{glob}', hive_partitioning=true)"
                                 ).fetchone()[0]
    return v


def unadjust(adj: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """Exact inverse of apply_adjustment for rows that carry `adj_factor`."""
    df = adj.copy()
    f = df["adj_factor"].astype(float).fillna(1.0)
    usable = factors.dropna(subset=["factor", "effective_date"]) if not factors.empty else factors
    ev = pd.Series(1.0, index=df.index)
    if not usable.empty:
        e = (usable.assign(effective_date=pd.to_datetime(usable["effective_date"]).dt.date)
             .groupby(["symbol", "effective_date"])["factor"].prod())
        keys = list(zip(df["symbol"], df["date"], strict=True))
        ev = pd.Series([e.get(k, 1.0) for k in keys], index=df.index, dtype=float)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * f
    df["prev_close"] = df["prev_close"] * f * ev
    for col in ("volume", "deliv_qty"):
        if col in df.columns:
            df[col] = (df[col].astype("Float64") / f).round().astype("Int64")
    return df.drop(columns=["adj_factor"])


def update_prices(today: dt.date | None = None, fetch: bool = True) -> UpdateReport:
    from pipeline import cli
    from pipeline.ingest import bse_prices

    rep = UpdateReport()
    today = today or dt.datetime.now(IST).date()
    last = last_stored_session()
    rep.last_before = last
    if last is None:
        raise RuntimeError("no processed prices: run backfill-prices, build-prices and adjust-prices first")
    if fetch:
        cli.main(["backfill-prices", "--from", (last + dt.timedelta(days=1)).isoformat(), "--to", today.isoformat()])
        cli.main(["backfill-corp-actions", "--from", (last - CORP_ACTION_LOOKBACK).isoformat(),
                  "--to", (today + dt.timedelta(days=30)).isoformat()])
    bhavs = {d: v for d, v in _raw_bhavcopies().items() if d > last}
    if not bhavs:
        log.info("no new sessions after %s", last)
        rep.last_after = last
        return rep
    br = BuildReport()
    new = pd.concat([_stage_day(d, bhavs[d], br) for d in sorted(bhavs)], ignore_index=True)
    new["_eq_first"] = (new["series"] != "EQ").astype(int)
    new = new.sort_values(["symbol", "date", "_eq_first"]).drop_duplicates(["symbol", "date"]).drop(columns="_eq_first")
    new["symbol_traded"] = new["symbol"]
    renames = load_renames()
    if renames:
        new = apply_renames(new, renames)

    adj = pd.read_parquet(PRICES_ADJ)
    adj["date"] = pd.to_datetime(adj["date"]).dt.date
    adj = adj.drop(columns=["year"], errors="ignore")
    old_factors = pd.read_parquet(FACTORS_PATH) if FACTORS_PATH.exists() else pd.DataFrame()
    unadj = unadjust(adj, old_factors)
    for col in unadj.columns:
        if col not in new.columns:
            new[col] = pd.NA
    prices = pd.concat([unadj, new[unadj.columns]], ignore_index=True)
    prices = prices.sort_values(["symbol", "date"]).drop_duplicates(["symbol", "date"], keep="last")

    # corporate actions with an ex-date after the previous session: verify and add their factors
    ca = parse_corp_actions(sorted((RAW_DIR / "corp_actions").glob("*.json")))
    ca = ca.dropna(subset=["ex_date"])
    ca = ca[pd.to_datetime(ca["ex_date"]).dt.date > last] if not ca.empty else ca
    if renames and not ca.empty:
        ca = apply_renames(ca.rename(columns={"ex_date": "date"}), renames).rename(columns={"date": "ex_date"})
    fresh = build_factors(ca, prices) if not ca.empty else pd.DataFrame(columns=old_factors.columns)
    factors = pd.concat([old_factors, fresh], ignore_index=True)
    if not factors.empty:
        factors = factors.drop_duplicates(subset=["symbol", "ex_date", "kind", "text_factor"], keep="last")
    rep.new_actions = int(fresh["factor"].notna().sum()) if not fresh.empty else 0
    adjusted = apply_adjustment(prices.reset_index(drop=True), factors)
    _write_partitioned(adjusted, PRICES_ADJ)
    factors.to_parquet(FACTORS_PATH, index=False)
    rep.rows = len(adjusted)
    rep.new_sessions = sorted(bhavs)

    # trading calendar: stored days + the new sessions
    cal_days = set(TradingCalendar.from_parquet(CALENDAR_PATH).days) if CALENDAR_PATH.exists() else set()
    TradingCalendar(cal_days | set(bhavs)).to_parquet(CALENDAR_PATH)

    # index levels: append the new days
    idx_new = []
    for p in sorted((RAW_DIR / "indices").rglob("ind_close_all_*.csv")):
        if _day_from_name(p.stem) > last:
            idx_new.append(parse_indices(p))
    if idx_new:
        old_idx = pd.read_parquet(INDEX_LEVELS) if INDEX_LEVELS.exists() else pd.DataFrame()
        old_idx = old_idx.drop(columns=["year"], errors="ignore")
        add = pd.concat(idx_new, ignore_index=True)
        idx = pd.concat([old_idx, add], ignore_index=True)
        idx["date"] = pd.to_datetime(idx["date"]).dt.date
        idx = idx.drop_duplicates(["index_name", "date"], keep="last")
        rep.index_rows_added = len(idx) - len(old_idx)
        _write_partitioned(idx, INDEX_LEVELS)

    # BSE-only companies (unadjusted BSE bhavcopy closes); the store appends
    if fetch:
        try:
            rep.bse = bse_prices.backfill(last + dt.timedelta(days=1), today)
        except Exception as exc:  # noqa: BLE001 - BSE is secondary; NSE prices are already updated
            log.warning("BSE price update failed: %s", exc)
    rep.last_after = max(bhavs)
    log.info("prices updated: %s -> %s, %d new sessions, %d new verified actions", last, rep.last_after,
             len(bhavs), rep.new_actions)
    return rep


__all__ = ["update_prices", "unadjust", "last_stored_session", "UpdateReport"]
