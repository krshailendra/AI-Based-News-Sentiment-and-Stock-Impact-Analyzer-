"""NSE full bhavcopy with delivery (sec_bhavdata_full). Provides deliv_qty and
deliv_per; close is kept for cross-checking against the CM bhavcopy (guideline 16)."""
from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pandas as pd

from pipeline.ingest.http import PoliteClient, is_csv, raw_path

log = logging.getLogger("ingest.delivery")

CANONICAL_COLUMNS = ["symbol", "series", "date", "close", "volume", "deliv_qty", "deliv_per"]
DEFAULT_SERIES = ("EQ", "BE", "BZ", "RR", "IV")
_NSE_REF = "https://www.nseindia.com/"


def delivery_url(day: dt.date) -> str:
    return f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"


def fetch_delivery(client: PoliteClient, day: dt.date) -> Path | None:
    path = raw_path("delivery", f"sec_bhavdata_full_{day:%Y%m%d}.csv", when=day)
    got, _ = client.fetch_to_cache(
        delivery_url(day), path, referer=_NSE_REF, accept="*/*", is_nse=True,
        allow_status=(404,), min_bytes=200, validate=is_csv,
    )
    return got


def parse_delivery(path: Path, series: tuple[str, ...] = DEFAULT_SERIES) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw.columns = [c.strip() for c in raw.columns]
    out = pd.DataFrame({
        "symbol": raw["SYMBOL"].str.strip(),
        "series": raw["SERIES"].str.strip(),
        "date": pd.to_datetime(raw["DATE1"].str.strip(), format="%d-%b-%Y").dt.date,
        "close": pd.to_numeric(raw["CLOSE_PRICE"], errors="coerce"),
        "volume": pd.to_numeric(raw["TTL_TRD_QNTY"], errors="coerce").astype("Int64"),
        # ' -' for series without delivery data -> NaN
        "deliv_qty": pd.to_numeric(raw["DELIV_QTY"].str.strip().replace("-", ""), errors="coerce").astype("Int64"),
        "deliv_per": pd.to_numeric(raw["DELIV_PER"].str.strip().replace("-", ""), errors="coerce"),
    })
    out = out[out["series"].isin(series)]
    return out[CANONICAL_COLUMNS].reset_index(drop=True)
