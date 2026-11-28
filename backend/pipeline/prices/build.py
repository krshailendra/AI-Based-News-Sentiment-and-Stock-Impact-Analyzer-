"""Raw files -> processed Parquet (spec 7 analytics store).

Each raw day is parsed once into data/processed/staging/ (so the evening job only
parses the new day), then concatenated into:
  prices_unadj/   year-partitioned, CM bhavcopy joined with delivery
  index_levels/   year-partitioned, all NSE indices
  trading_calendar.parquet
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from app.config import PROCESSED_DIR, RAW_DIR
from pipeline.ingest.indices import parse_indices
from pipeline.ingest.nse_bhavcopy import parse_bhavcopy
from pipeline.ingest.nse_delivery import parse_delivery
from pipeline.prices.calendar import TradingCalendar

log = logging.getLogger("prices.build")

STAGING = PROCESSED_DIR / "staging"
PRICES_UNADJ = PROCESSED_DIR / "prices_unadj"
INDEX_LEVELS = PROCESSED_DIR / "index_levels"
RENAMES_PATH = PROCESSED_DIR / "symbol_renames.parquet"
CLOSE_TOLERANCE = 0.011  # rupees; bhavcopy vs delivery-file close cross-check


@dataclass
class BuildReport:
    days_staged: int = 0
    days_total: int = 0
    rows: int = 0
    index_rows: int = 0
    close_mismatches: int = 0
    missing_delivery_days: list[dt.date] = field(default_factory=list)
    renames: dict[str, tuple[str, dt.date]] = field(default_factory=dict)


def _day_from_name(name: str) -> dt.date:
    digits = "".join(ch for ch in name if ch.isdigit())[-8:]
    return dt.datetime.strptime(digits, "%Y%m%d").date()


def _raw_bhavcopies() -> dict[dt.date, tuple[Path, str]]:
    found: dict[dt.date, tuple[Path, str]] = {}
    for p in sorted((RAW_DIR / "bhavcopy").rglob("*.csv.zip")):
        fmt = "udiff" if p.name.startswith("udiff_") else "legacy"
        day = _day_from_name(p.stem)
        if day not in found or fmt == "udiff":  # prefer UDiFF if both exist
            found[day] = (p, fmt)
    return found


def _stage_day(day: dt.date, bhav: tuple[Path, str], report: BuildReport) -> pd.DataFrame:
    target = STAGING / "prices" / f"{day:%Y%m%d}.parquet"
    if target.exists():
        return pd.read_parquet(target)
    path, fmt = bhav
    prices = parse_bhavcopy(path, fmt)
    deliv_path = RAW_DIR / "delivery" / f"{day:%Y}" / f"{day:%m}" / f"sec_bhavdata_full_{day:%Y%m%d}.csv"
    if deliv_path.exists():
        deliv = parse_delivery(deliv_path).rename(columns={"close": "deliv_close", "volume": "deliv_volume"})
        prices = prices.merge(deliv, on=["symbol", "series", "date"], how="left")
        mism = (prices["deliv_close"] - prices["close"]).abs() > CLOSE_TOLERANCE
        if mism.any():
            log.info("close mismatch day=%s n=%d", day, int(mism.sum()))
        prices["close_mismatch"] = mism.fillna(False)
        prices = prices.drop(columns=["deliv_close", "deliv_volume"])
    else:
        prices["deliv_qty"] = pd.array([pd.NA] * len(prices), dtype="Int64")
        prices["deliv_per"] = float("nan")
        prices["close_mismatch"] = False
    target.parent.mkdir(parents=True, exist_ok=True)
    prices.to_parquet(target, index=False)
    report.days_staged += 1
    return prices


def symbol_renames(df: pd.DataFrame) -> dict[str, tuple[str, dt.date]]:
    """Old symbol -> (current symbol, last day traded under the old symbol),
    derived from ISIN continuity: an ISIN that traded under symbol A and later
    under symbol B, with no overlap, means A was renamed to B. Resolved
    transitively. The date bound stops a later, unrelated reuse of symbol A
    from being merged in."""
    spans = df.groupby(["isin", "symbol"])["date"].agg(["min", "max"]).reset_index()
    spans = spans[spans["isin"].notna() & (spans["isin"] != "")]
    mapping: dict[str, tuple[str, dt.date]] = {}
    for _, grp in spans.groupby("isin"):
        if len(grp) < 2:
            continue
        grp = grp.sort_values("max")
        latest = grp.iloc[-1]
        for _, older in grp.iloc[:-1].iterrows():
            if older["max"] < latest["min"] and older["symbol"] != latest["symbol"]:
                prev = mapping.get(older["symbol"])
                until = older["max"] if prev is None else max(prev[1], older["max"])
                mapping[older["symbol"]] = (latest["symbol"], until)
    resolved: dict[str, tuple[str, dt.date]] = {}
    for old, (_, until) in mapping.items():
        cur, seen = old, set()
        while cur in mapping and cur not in seen:
            seen.add(cur)
            cur = mapping[cur][0]
        resolved[old] = (cur, until)
    return resolved


def apply_renames(df: pd.DataFrame, renames: dict[str, tuple[str, dt.date]]) -> pd.DataFrame:
    df = df.copy()
    for old, (new, until) in renames.items():
        mask = (df["symbol"] == old) & (df["date"] <= until)
        df.loc[mask, "symbol"] = new
    return df


def _write_partitioned(df: pd.DataFrame, root: Path) -> None:
    if root.exists():
        shutil.rmtree(root)
    out = df.copy()
    out["year"] = pd.to_datetime(out["date"]).dt.year
    out.to_parquet(root, index=False, partition_cols=["year"])


def build_prices() -> BuildReport:
    report = BuildReport()
    bhavs = _raw_bhavcopies()
    report.days_total = len(bhavs)
    if not bhavs:
        raise RuntimeError("no raw bhavcopies found; run backfill-prices first")

    frames = []
    for day in sorted(bhavs):
        frame = _stage_day(day, bhavs[day], report)
        if frame["deliv_per"].isna().all():
            report.missing_delivery_days.append(day)
        frames.append(frame)
    df = pd.concat(frames, ignore_index=True)

    # Prefer EQ when a symbol has two series rows on the same day.
    df["_eq_first"] = (df["series"] != "EQ").astype(int)
    df = df.sort_values(["symbol", "date", "_eq_first"]).drop_duplicates(["symbol", "date"])
    df = df.drop(columns="_eq_first")

    report.renames = symbol_renames(df)
    df["symbol_traded"] = df["symbol"]
    if report.renames:
        df = apply_renames(df, report.renames)
        df = df.sort_values(["symbol", "date"]).drop_duplicates(["symbol", "date"], keep="last")
    pd.DataFrame(
        [(old, new, until) for old, (new, until) in report.renames.items()],
        columns=["old_symbol", "new_symbol", "until"],
    ).to_parquet(RENAMES_PATH, index=False)
    report.close_mismatches = int(df["close_mismatch"].sum())
    report.rows = len(df)
    _write_partitioned(df.reset_index(drop=True), PRICES_UNADJ)

    TradingCalendar(bhavs.keys()).to_parquet()

    idx_frames = []
    for p in sorted((RAW_DIR / "indices").rglob("ind_close_all_*.csv")):
        day = _day_from_name(p.stem)
        target = STAGING / "indices" / f"{day:%Y%m%d}.parquet"
        if target.exists():
            idx_frames.append(pd.read_parquet(target))
            continue
        frame = parse_indices(p)
        target.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(target, index=False)
        idx_frames.append(frame)
    if idx_frames:
        idx = pd.concat(idx_frames, ignore_index=True).drop_duplicates(["index_name", "date"])
        report.index_rows = len(idx)
        _write_partitioned(idx, INDEX_LEVELS)
    return report


def load_prices_unadj() -> pd.DataFrame:
    df = pd.read_parquet(PRICES_UNADJ)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df.drop(columns=["year"], errors="ignore")


def load_renames() -> dict[str, tuple[str, dt.date]]:
    if not RENAMES_PATH.exists():
        return {}
    df = pd.read_parquet(RENAMES_PATH)
    return {r.old_symbol: (r.new_symbol, pd.Timestamp(r.until).date()) for r in df.itertuples()}
