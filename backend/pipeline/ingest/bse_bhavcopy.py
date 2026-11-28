"""BSE equity bhavcopy (UDiFF CSV on www.bseindia.com, verified 2026-11-27).

Used for the BSE side of the security master: every BSE scrip code
(`FinInstrmId`) with its ISIN, BSE ticker and name. Matching by ISIN gives
NSE securities their BSE code (spec 6.2: "BSE codes where available") and adds
BSE-only companies so entity linking recognises them.
"""
from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pandas as pd

from pipeline.ingest.http import PoliteClient, is_csv, raw_path

log = logging.getLogger("ingest.bse_bhavcopy")

BSE_HOME = "https://www.bseindia.com/"
COLUMNS = ["bse_code", "isin", "bse_symbol", "name", "bse_group", "date", "close", "volume"]


def bse_bhavcopy_url(day: dt.date) -> str:
    return f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV"


def fetch_latest(client: PoliteClient, today: dt.date | None = None, lookback: int = 7) -> tuple[Path, dt.date] | None:
    """Most recent available BSE bhavcopy within `lookback` days (weekends and
    holidays have none)."""
    day = today or dt.date.today()
    for _ in range(lookback):
        day -= dt.timedelta(days=1)
        if day.weekday() >= 5:
            continue
        path, _ = client.fetch_to_cache(bse_bhavcopy_url(day), raw_path("bse_bhavcopy", f"bse_{day:%Y%m%d}.csv", when=day),
                                        referer=BSE_HOME, accept="*/*", allow_status=(404,), min_bytes=1000,
                                        validate=is_csv)
        if path is not None:
            return path, day
    return None


def parse(path: Path) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    required = {"FinInstrmTp", "FinInstrmId", "ISIN", "TckrSymb", "FinInstrmNm", "SctySrs", "TradDt", "ClsPric",
                "TtlTradgVol"}
    missing = required - set(raw.columns)
    if missing:
        raise ValueError(f"BSE bhavcopy missing columns: {sorted(missing)}")
    raw = raw[raw["FinInstrmTp"] == "STK"]
    out = pd.DataFrame({
        "bse_code": raw["FinInstrmId"].str.strip(),
        "isin": raw["ISIN"].str.strip(),
        "bse_symbol": raw["TckrSymb"].str.strip(),
        "name": raw["FinInstrmNm"].str.strip(),
        "bse_group": raw["SctySrs"].str.strip(),
        "date": pd.to_datetime(raw["TradDt"], format="%Y-%m-%d").dt.date,
        "close": pd.to_numeric(raw["ClsPric"], errors="coerce"),
        "volume": pd.to_numeric(raw["TtlTradgVol"], errors="coerce").astype("Int64"),
    })
    return out[out["isin"] != ""].drop_duplicates(subset=["isin"]).reset_index(drop=True)
