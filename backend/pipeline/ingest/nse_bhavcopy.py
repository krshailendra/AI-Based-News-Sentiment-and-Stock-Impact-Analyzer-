"""NSE CM bhavcopy: fetch (UDiFF with legacy fallback) and parse both formats
to one canonical schema (guideline 16).

Canonical columns: symbol, series, date, open, high, low, close, prev_close,
volume, turnover, trades, isin.
"""
from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pandas as pd

from pipeline.ingest.http import PoliteClient, is_zip, raw_path

log = logging.getLogger("ingest.bhavcopy")

CANONICAL_COLUMNS = [
    "symbol", "series", "date", "open", "high", "low", "close",
    "prev_close", "volume", "turnover", "trades", "isin",
]
# EQ + trade-for-trade (BE/BZ, flagged by `series`) + REITs/InvITs (RR/IV): three
# Nifty 500 members are REITs in series RR (checked 2026-11-26).
DEFAULT_SERIES = ("EQ", "BE", "BZ", "RR", "IV")
_NSE_REF = "https://www.nseindia.com/"


def udiff_url(day: dt.date) -> str:
    return (
        "https://nsearchives.nseindia.com/content/cm/"
        f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    )


def legacy_url(day: dt.date) -> str:
    mon = day.strftime("%b").upper()
    return (
        "https://nsearchives.nseindia.com/content/historical/EQUITIES/"
        f"{day:%Y}/{mon}/cm{day:%d}{mon}{day:%Y}bhav.csv.zip"
    )


# Legacy CM bhavcopy was discontinued in the first week of July 2024 (Phase 0).
UDIFF_CUTOVER = dt.date(2024, 7, 1)


def cached_bhavcopy(day: dt.date) -> tuple[Path | None, str | None]:
    """Return an already-downloaded bhavcopy for the day without any request."""
    for fmt in ("udiff", "legacy"):
        p = raw_path("bhavcopy", f"{fmt}_{day:%Y%m%d}.csv.zip", when=day)
        if p.exists() and p.stat().st_size >= 200:
            return p, fmt
    return None, None


def fetch_bhavcopy(client: PoliteClient, day: dt.date) -> tuple[Path | None, str | None]:
    """Fetch the day's CM bhavcopy: legacy first before the 2024 cutover, UDiFF
    first after it, the other format as fallback. Returns (path, format) or
    (None, None) when neither exists (likely a non-trading day)."""
    path, fmt = cached_bhavcopy(day)
    if path is not None:
        return path, fmt
    order = ("legacy", "udiff") if day < UDIFF_CUTOVER else ("udiff", "legacy")
    urls = {"udiff": udiff_url(day), "legacy": legacy_url(day)}
    for fmt in order:
        target = raw_path("bhavcopy", f"{fmt}_{day:%Y%m%d}.csv.zip", when=day)
        path, _ = client.fetch_to_cache(
            urls[fmt], target, referer=_NSE_REF, accept="*/*", is_nse=True,
            allow_status=(404,), min_bytes=200, validate=is_zip,
        )
        if path is not None:
            return path, fmt
    return None, None


def _finalise(df: pd.DataFrame, series: tuple[str, ...]) -> pd.DataFrame:
    df = df[df["series"].isin(series)].copy()
    for col in ("open", "high", "low", "close", "prev_close", "turnover"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("volume", "trades"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
    df["symbol"] = df["symbol"].str.strip()
    df["isin"] = df["isin"].astype("string").str.strip()
    return df[CANONICAL_COLUMNS].reset_index(drop=True)


def parse_udiff(path: Path, series: tuple[str, ...] = DEFAULT_SERIES) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw = raw[raw["FinInstrmTp"] == "STK"]  # cash-equity instruments only
    out = pd.DataFrame({
        "symbol": raw["TckrSymb"],
        "series": raw["SctySrs"].str.strip(),
        "date": pd.to_datetime(raw["TradDt"], format="%Y-%m-%d").dt.date,
        "open": raw["OpnPric"],
        "high": raw["HghPric"],
        "low": raw["LwPric"],
        "close": raw["ClsPric"],
        "prev_close": raw["PrvsClsgPric"],
        "volume": raw["TtlTradgVol"],
        "turnover": raw["TtlTrfVal"],
        "trades": raw["TtlNbOfTxsExctd"],
        "isin": raw["ISIN"],
    })
    return _finalise(out, series)


def parse_legacy(path: Path, series: tuple[str, ...] = DEFAULT_SERIES) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw.columns = [c.strip() for c in raw.columns]
    out = pd.DataFrame({
        "symbol": raw["SYMBOL"],
        "series": raw["SERIES"].str.strip(),
        "date": pd.to_datetime(raw["TIMESTAMP"], format="%d-%b-%Y").dt.date,
        "open": raw["OPEN"],
        "high": raw["HIGH"],
        "low": raw["LOW"],
        "close": raw["CLOSE"],
        "prev_close": raw["PREVCLOSE"],
        "volume": raw["TOTTRDQTY"],
        "turnover": raw["TOTTRDVAL"],
        "trades": raw["TOTALTRADES"],
        "isin": raw["ISIN"],
    })
    return _finalise(out, series)


def parse_bhavcopy(path: Path, fmt: str, series: tuple[str, ...] = DEFAULT_SERIES) -> pd.DataFrame:
    if fmt == "udiff":
        return parse_udiff(path, series)
    if fmt == "legacy":
        return parse_legacy(path, series)
    raise ValueError(f"unknown bhavcopy format: {fmt}")
