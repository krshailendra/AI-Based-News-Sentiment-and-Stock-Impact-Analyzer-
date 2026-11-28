"""Daily prices for BSE-only companies from the public BSE equity bhavcopy (UDiFF CSV).

The study universe and the adjusted price store (`prices_adj`) stay NSE-only. Companies
listed only on BSE (1,878 equities) otherwise have no price at all, so their stock pages
and alerts had no chart. This job keeps their **unadjusted** daily OHLCV in a separate
store, `processed/prices_bse/year=YYYY/part-0.parquet`; the API serves it only when a
symbol has no NSE prices and marks the series as BSE, unadjusted (no corporate-action
adjustment is available for BSE-only names).
"""
from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict

import pandas as pd
from sqlalchemy import select

from app.config import PROCESSED_DIR
from app.db import session_scope
from app.models import Security
from pipeline.ingest.bse_bhavcopy import BSE_HOME, bse_bhavcopy_url
from pipeline.ingest.http import PoliteClient, is_csv, raw_path

log = logging.getLogger("ingest.bse_prices")
STORE = PROCESSED_DIR / "prices_bse"


def parse_ohlc(path) -> pd.DataFrame:  # noqa: ANN001
    raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    raw = raw[raw["FinInstrmTp"] == "STK"]
    num = lambda c: pd.to_numeric(raw[c], errors="coerce")  # noqa: E731
    return pd.DataFrame({
        "isin": raw["ISIN"].str.strip(), "bse_code": raw["FinInstrmId"].str.strip(),
        "date": pd.to_datetime(raw["TradDt"], format="%Y-%m-%d").dt.date,
        "open": num("OpnPric"), "high": num("HghPric"), "low": num("LwPric"), "close": num("ClsPric"),
        "volume": num("TtlTradgVol").astype("Int64"), "turnover": num("TtlTrfVal"),
    })


def backfill(start: dt.date, end: dt.date) -> dict:
    with session_scope() as s:
        isin_sym = {isin: sym for sym, isin in s.execute(
            select(Security.symbol, Security.isin).where(Security.exchanges == "BSE", Security.isin.is_not(None)))}
    by_year: dict[int, list[pd.DataFrame]] = defaultdict(list)
    days = fetched = 0
    with PoliteClient(warm_url=BSE_HOME) as client:
        day = start
        while day <= end:
            if day.weekday() < 5:
                path, _ = client.fetch_to_cache(bse_bhavcopy_url(day),
                                                raw_path("bse_bhavcopy", f"bse_{day:%Y%m%d}.csv", when=day),
                                                referer=BSE_HOME, accept="*/*", allow_status=(404,), min_bytes=1000,
                                                validate=is_csv)
                days += 1
                if path is not None:
                    df = parse_ohlc(path)
                    df = df[df["isin"].isin(isin_sym)]
                    df.insert(0, "symbol", df["isin"].map(isin_sym))
                    by_year[day.year].append(df)
                    fetched += 1
            day += dt.timedelta(days=1)
    rows = 0
    for year, frames in by_year.items():
        out = pd.concat(frames, ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")
        d = STORE / f"year={year}"
        d.mkdir(parents=True, exist_ok=True)
        old = d / "part-0.parquet"
        if old.exists():
            out = pd.concat([pd.read_parquet(old), out], ignore_index=True).drop_duplicates(["symbol", "date"],
                                                                                           keep="last")
        out.sort_values(["symbol", "date"]).to_parquet(old, index=False)
        rows += len(out)
    log.info("bse prices: %d weekdays, %d files, %d rows, %d symbols", days, fetched, rows, len(isin_sym))
    return {"weekdays": days, "files": fetched, "rows": rows, "bse_only_symbols": len(isin_sym)}
