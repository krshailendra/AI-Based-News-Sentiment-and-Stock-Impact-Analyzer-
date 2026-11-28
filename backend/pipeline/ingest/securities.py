"""Security master (NSE EQUITY_L.csv) + Nifty 500 constituents (industry) ->
`securities` and `aliases` tables (spec 6.2, 6.6)."""
from __future__ import annotations

import csv
import datetime as dt
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import DATA_DIR
from app.enums import AliasKind
from app.models import Alias, Security
from pipeline.ingest.http import PoliteClient, is_csv, raw_path

log = logging.getLogger("ingest.securities")

EQUITY_L_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NIFTY500_URL = "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv"
MANUAL_ALIASES = DATA_DIR / "aliases_manual.csv"

_SUFFIXES = re.compile(r"\b(limited|ltd|pvt|private|co|company|the)\b")
_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
_SPACES = re.compile(r"\s+")


def normalise_name(name: str) -> str:
    """'Tata Consultancy Services Ltd.' -> 'tata consultancy services'."""
    s = name.lower().replace("&", " and ")
    s = _NON_ALNUM.sub(" ", s)
    s = _SUFFIXES.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


@dataclass
class LoadCounts:
    securities_inserted: int = 0
    securities_updated: int = 0
    aliases_written: int = 0
    nifty500: int = 0
    bse_codes: int = 0      # NSE securities that also have a BSE scrip code
    bse_only: int = 0       # companies listed only on BSE


def fetch_master_files(client: PoliteClient, today: dt.date | None = None) -> tuple[Path, Path]:
    """Download EQUITY_L and the Nifty 500 list (dated cache, so the weekly
    refresh keeps a history of the master)."""
    today = today or dt.date.today()
    eq_path, _ = client.fetch_to_cache(
        EQUITY_L_URL, raw_path("securities", f"EQUITY_L_{today:%Y%m%d}.csv"),
        referer="https://www.nseindia.com/", accept="*/*", is_nse=True, min_bytes=1000,
        validate=is_csv,
    )
    n5_path, _ = client.fetch_to_cache(
        NIFTY500_URL, raw_path("securities", f"ind_nifty500list_{today:%Y%m%d}.csv"),
        referer="https://www.niftyindices.com/", accept="*/*", min_bytes=1000, validate=is_csv,
    )
    if eq_path is None or n5_path is None:
        raise RuntimeError("security master download failed")
    return eq_path, n5_path


def parse_equity_l(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = [c.strip() for c in df.columns]
    required = {"SYMBOL", "NAME OF COMPANY", "SERIES", "DATE OF LISTING", "ISIN NUMBER"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"EQUITY_L missing columns: {sorted(missing)}")
    return pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(),
        "name": df["NAME OF COMPANY"].str.strip(),
        "series": df["SERIES"].str.strip(),
        "isin": df["ISIN NUMBER"].str.strip(),
        "listed_on": pd.to_datetime(df["DATE OF LISTING"].str.strip(), format="%d-%b-%Y", errors="coerce").dt.date,
    })


def parse_nifty500(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.columns = [c.strip() for c in df.columns]
    required = {"Company Name", "Industry", "Symbol", "Series", "ISIN Code"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Nifty 500 list missing columns: {sorted(missing)}")
    return pd.DataFrame({
        "symbol": df["Symbol"].str.strip(),
        "name": df["Company Name"].str.strip(),
        "industry": df["Industry"].str.strip(),
        "series": df["Series"].str.strip(),
        "isin": df["ISIN Code"].str.strip(),
    })


def _read_manual_aliases() -> list[tuple[str, str]]:
    if not MANUAL_ALIASES.exists():
        return []
    with MANUAL_ALIASES.open(encoding="utf-8") as fh:
        return [
            (row["alias"].strip(), row["symbol"].strip())
            for row in csv.DictReader(fh)
            if row.get("alias", "").strip() and row.get("symbol", "").strip()
        ]


def is_equity_isin(isin: str | None) -> bool:
    """Indian company equity: INE + 4-character issuer code + security type '01'
    (debentures are 07/08/..., mutual fund units start INF, G-secs IN0)."""
    return bool(isin) and len(isin) == 12 and isin.startswith("INE") and isin[7:9] == "01"


def bse_only_symbol(bse_symbol: str, bse_code: str, taken: set[str]) -> str:
    """BSE-only companies keep their BSE ticker unless an NSE symbol already uses
    it for a different company; then they become 'BSE:<scrip code>'."""
    return bse_symbol if bse_symbol and bse_symbol not in taken else f"BSE:{bse_code}"


def load_securities(session: Session, equity_l: pd.DataFrame, nifty500: pd.DataFrame,
                    bse: pd.DataFrame | None = None) -> LoadCounts:
    """Upsert securities by symbol (never delete: later tables reference them)
    and rebuild the alias table. `bse` (BSE bhavcopy) adds BSE scrip codes by
    ISIN and the BSE-only companies."""
    counts = LoadCounts()
    n5 = nifty500.set_index("symbol")
    merged = equity_l.set_index("symbol")
    # Nifty 500 members missing from EQUITY_L (e.g. REITs/InvITs in other series)
    extra = n5.loc[~n5.index.isin(merged.index), ["name", "series", "isin"]]
    merged = pd.concat([merged, extra.assign(listed_on=None)])
    bse_by_isin = bse.set_index("isin") if bse is not None else pd.DataFrame()
    nse_isins = set(merged["isin"].dropna())

    existing = {s.symbol: s for s in session.scalars(select(Security))}

    def upsert(symbol: str, values: dict) -> None:
        sec = existing.get(symbol)
        if sec is None:
            sec = Security(symbol=symbol, **values)
            session.add(sec)
            existing[symbol] = sec
            counts.securities_inserted += 1
        else:
            for k, v in values.items():
                setattr(sec, k, v)
            counts.securities_updated += 1

    for symbol, row in merged.iterrows():
        industry = n5.at[symbol, "industry"] if symbol in n5.index else None
        on_bse = row["isin"] in bse_by_isin.index
        upsert(symbol, {
            "name": row["name"],
            "series": row["series"] or None,
            "isin": row["isin"] or None,
            "listed_on": row["listed_on"] if pd.notna(row["listed_on"]) else None,
            "industry": industry,
            "sector": industry,  # sector group = NSE industry label (spec 2b)
            "in_nifty500": symbol in n5.index,
            "bse_code": bse_by_isin.at[row["isin"], "bse_code"] if on_bse else None,
            "exchanges": "NSE,BSE" if on_bse else "NSE",
        })
    counts.nifty500 = int(merged.index.isin(n5.index).sum())

    bse_only: dict[str, pd.Series] = {}
    if bse is not None:
        taken = set(merged.index)
        for isin, b in bse_by_isin.iterrows():
            if isin in nse_isins or not is_equity_isin(isin):
                continue          # BSE's STK segment also lists debentures, MF units, ETFs and G-secs
            symbol = bse_only_symbol(b["bse_symbol"], b["bse_code"], taken)
            taken.add(symbol)
            bse_only[symbol] = b
            upsert(symbol, {"name": b["name"], "series": None, "isin": isin, "listed_on": None, "industry": None,
                            "sector": None, "in_nifty500": False, "bse_code": b["bse_code"], "exchanges": "BSE"})
        counts.bse_only = len(bse_only)
        counts.bse_codes = int(merged["isin"].isin(bse_by_isin.index).sum())
    session.flush()

    # Rebuild aliases (no foreign keys point at aliases, so a full rebuild is safe).
    session.execute(delete(Alias))
    seen: set[tuple[str, str]] = set()
    rows: list[Alias] = []

    def add(alias: str, symbol: str, kind: AliasKind) -> None:
        key = (alias.lower(), symbol)
        if alias and key not in seen:
            seen.add(key)
            rows.append(Alias(alias=alias, symbol=symbol, kind=kind.value))

    for symbol, row in merged.iterrows():
        add(row["name"], symbol, AliasKind.official)
        add(normalise_name(row["name"]), symbol, AliasKind.normalised)
        add(symbol, symbol, AliasKind.symbol)
    for symbol, row in n5.iterrows():  # Nifty file spells names differently ("Ltd.")
        add(row["name"], symbol, AliasKind.official)
        add(normalise_name(row["name"]), symbol, AliasKind.normalised)
    if bse is not None:
        # BSE names ("HDFC BANK LTD.") and scrip codes ("500180") for NSE companies
        for symbol, row in merged.iterrows():
            if row["isin"] in bse_by_isin.index:
                b = bse_by_isin.loc[row["isin"]]
                add(b["name"], symbol, AliasKind.official)
                add(normalise_name(b["name"]), symbol, AliasKind.normalised)
                add(b["bse_code"], symbol, AliasKind.symbol)
        for symbol, b in bse_only.items():
            add(b["name"], symbol, AliasKind.official)
            add(normalise_name(b["name"]), symbol, AliasKind.normalised)
            add(b["bse_code"], symbol, AliasKind.symbol)
            # No bare-ticker alias for BSE-only companies: their tickers (APL, SEL, PNC, ESG, CRL, ...)
            # are everyday abbreviations in filings and news, and were linking unrelated documents.

    known = set(merged.index) | set(bse_only)
    for alias, symbol in _read_manual_aliases():
        if symbol in known:
            add(alias, symbol, AliasKind.manual)
        else:
            log.warning("manual alias %r -> unknown symbol %s (skipped)", alias, symbol)

    session.add_all(rows)
    counts.aliases_written = len(rows)
    return counts
