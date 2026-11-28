"""NSE corporate actions API. Used for split/bonus price adjustment
(ratio parsing lives in pipeline/prices/adjust.py)."""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

import pandas as pd

from pipeline.ingest.http import PoliteClient, is_json, raw_path

log = logging.getLogger("ingest.corp_actions")

_API = "https://www.nseindia.com/api/corporates-corporateActions"
_REF = "https://www.nseindia.com/companies-listing/corporate-filings-actions"
CANONICAL_COLUMNS = ["symbol", "isin", "series", "subject", "ex_date", "record_date", "face_value"]


def _chunk_url(frm: dt.date, to: dt.date) -> str:
    return f"{_API}?index=equities&from_date={frm:%d-%m-%Y}&to_date={to:%d-%m-%Y}"


def fetch_corp_actions(client: PoliteClient, start: dt.date, end: dt.date) -> list[Path]:
    """Fetch the window in yearly chunks; cache each chunk's JSON. Returns the
    cached file paths."""
    paths: list[Path] = []
    year = start.year
    while year <= end.year:
        frm = max(start, dt.date(year, 1, 1))
        to = min(end, dt.date(year, 12, 31))
        cache = raw_path("corp_actions", f"corp_actions_{frm:%Y%m%d}_{to:%Y%m%d}.json")
        got, from_cache = client.fetch_to_cache(
            _chunk_url(frm, to), cache, referer=_REF, accept="application/json", is_nse=True,
            min_bytes=2, validate=is_json,
        )
        if got is not None:
            paths.append(got)
            log.info("corp_actions %s..%s %s", frm, to, "(cached)" if from_cache else "fetched")
        year += 1
    return paths


def _parse_nse_date(value: str | None) -> dt.date | None:
    if not value or value.strip() in ("-", ""):
        return None
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_corp_actions(paths: list[Path]) -> pd.DataFrame:
    rows: list[dict] = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        records = data if isinstance(data, list) else data.get("data", [])
        for r in records:
            rows.append({
                "symbol": (r.get("symbol") or "").strip(),
                "isin": (r.get("isin") or "").strip() or None,
                "series": (r.get("series") or "").strip() or None,
                "subject": (r.get("subject") or "").strip(),
                "ex_date": _parse_nse_date(r.get("exDate")),
                "record_date": _parse_nse_date(r.get("recDate")),
                "face_value": (r.get("faceVal") or "").strip() or None,
            })
    if not rows:
        return pd.DataFrame(columns=CANONICAL_COLUMNS)
    df = pd.DataFrame(rows, columns=CANONICAL_COLUMNS)
    df = df[df["symbol"] != ""].drop_duplicates(subset=["symbol", "subject", "ex_date"])
    return df.reset_index(drop=True)
