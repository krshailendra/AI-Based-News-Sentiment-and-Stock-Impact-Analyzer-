"""NSE daily all-indices close archive (ind_close_all_DDMMYYYY.csv). One file per
trading day, ~170 indices incl. Nifty 50/500 and all sectoral indices
(Phase 0 finding; preferred over the throttled indicesHistory API)."""
from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pandas as pd

from pipeline.ingest.http import PoliteClient, is_csv, raw_path

log = logging.getLogger("ingest.indices")

CANONICAL_COLUMNS = [
    "index_name", "date", "open", "high", "low", "close",
    "points_change", "pct_change", "volume", "turnover_cr", "pe", "pb", "div_yield",
]
_NSE_REF = "https://www.nseindia.com/"


def index_url(day: dt.date) -> str:
    return f"https://nsearchives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv"


def fetch_indices(client: PoliteClient, day: dt.date) -> Path | None:
    path = raw_path("indices", f"ind_close_all_{day:%Y%m%d}.csv", when=day)
    got, _ = client.fetch_to_cache(
        index_url(day), path, referer=_NSE_REF, accept="*/*", is_nse=True,
        allow_status=(404,), min_bytes=100, validate=is_csv,
    )
    return got


def parse_indices(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw.columns = [c.strip() for c in raw.columns]
    out = pd.DataFrame({
        "index_name": raw["Index Name"].str.strip(),
        "date": pd.to_datetime(raw["Index Date"].str.strip(), format="%d-%m-%Y").dt.date,
        "open": pd.to_numeric(raw["Open Index Value"], errors="coerce"),
        "high": pd.to_numeric(raw["High Index Value"], errors="coerce"),
        "low": pd.to_numeric(raw["Low Index Value"], errors="coerce"),
        "close": pd.to_numeric(raw["Closing Index Value"], errors="coerce"),
        "points_change": pd.to_numeric(raw["Points Change"], errors="coerce"),
        "pct_change": pd.to_numeric(raw["Change(%)"], errors="coerce"),
        "volume": pd.to_numeric(raw["Volume"], errors="coerce").astype("Int64"),
        "turnover_cr": pd.to_numeric(raw["Turnover (Rs. Cr.)"], errors="coerce"),
        "pe": pd.to_numeric(raw["P/E"], errors="coerce"),
        "pb": pd.to_numeric(raw["P/B"], errors="coerce"),
        "div_yield": pd.to_numeric(raw["Div Yield"], errors="coerce"),
    })
    return out[CANONICAL_COLUMNS].reset_index(drop=True)
