"""Parsers for both bhavcopy formats, delivery and index files, run on the real
NSE files saved in Phase 0."""
import datetime as dt

import pandas as pd

from pipeline.ingest.indices import parse_indices
from pipeline.ingest.nse_bhavcopy import CANONICAL_COLUMNS, parse_legacy, parse_udiff
from pipeline.ingest.nse_delivery import parse_delivery


def test_udiff_parses_to_canonical(phase0):
    df = parse_udiff(phase0 / "udiff_cm_20261126.csv.zip")
    assert list(df.columns) == CANONICAL_COLUMNS
    assert set(df["series"]) <= {"EQ", "BE", "BZ", "RR", "IV"}
    assert (df["date"] == dt.date(2026, 11, 26)).all()
    row = df[df["symbol"] == "20MICRONS"].iloc[0]
    # values copied from the raw file during Phase 0 inspection
    assert row["open"] == 181.85 and row["high"] == 182.00
    assert row["low"] == 175.80 and row["close"] == 176.43
    assert row["prev_close"] == 179.13
    assert row["volume"] == 36715 and row["trades"] == 1853
    assert row["isin"] == "INE144J01027"


def test_udiff_drops_non_equity_instruments(phase0):
    raw = pd.read_csv(phase0 / "udiff_cm_20261126.csv.zip", dtype=str)
    df = parse_udiff(phase0 / "udiff_cm_20261126.csv.zip")
    eq_stk = raw[(raw["FinInstrmTp"] == "STK") & (raw["SctySrs"] == "EQ")]
    assert (df["series"] == "EQ").sum() == len(eq_stk)
    assert {"BIRET", "EMBASSY", "BAGMANE"} <= set(df["symbol"])  # Nifty 500 REITs (series RR)


def test_legacy_parses_to_same_schema(phase0):
    df = parse_legacy(phase0 / "legacy_cm_20230615.csv.zip")
    assert list(df.columns) == CANONICAL_COLUMNS
    assert (df["date"] == dt.date(2023, 6, 15)).all()
    assert len(df) > 1500
    assert df[["open", "high", "low", "close"]].notna().all().all()
    assert (df["high"] >= df["low"]).all()
    assert df["volume"].dtype.name == "Int64"


def test_both_formats_have_identical_dtypes(phase0):
    a = parse_udiff(phase0 / "udiff_cm_20261126.csv.zip")
    b = parse_legacy(phase0 / "legacy_cm_20230615.csv.zip")
    assert a.dtypes.astype(str).to_dict() == b.dtypes.astype(str).to_dict()


def test_delivery_dash_becomes_missing(phase0):
    df = parse_delivery(phase0 / "sec_bhavdata_full_26112026.csv")
    eq = df[df["symbol"] == "20MICRONS"].iloc[0]
    assert eq["deliv_qty"] == 18862 and eq["deliv_per"] == 51.37
    be = df[(df["symbol"] == "21STCENMGM") & (df["series"] == "BE")].iloc[0]
    assert pd.isna(be["deliv_qty"]) and pd.isna(be["deliv_per"])


def test_delivery_close_agrees_with_bhavcopy(phase0):
    bhav = parse_udiff(phase0 / "udiff_cm_20261126.csv.zip")
    deliv = parse_delivery(phase0 / "sec_bhavdata_full_26112026.csv")
    m = bhav.merge(deliv, on=["symbol", "series", "date"], suffixes=("", "_d"))
    assert len(m) > 2000
    assert ((m["close"] - m["close_d"]).abs() <= 0.011).mean() > 0.99


def test_index_file_has_market_proxies(phase0):
    df = parse_indices(phase0 / "ind_close_all_26112026.csv")
    names = set(df["index_name"])
    assert {"Nifty 50", "Nifty 500"} <= names
    n500 = df[df["index_name"] == "Nifty 500"].iloc[0]
    assert n500["close"] == 24086.5 and n500["date"] == dt.date(2026, 11, 26)
    assert df["pct_change"].notna().mean() > 0.9  # '.25'-style values parse
