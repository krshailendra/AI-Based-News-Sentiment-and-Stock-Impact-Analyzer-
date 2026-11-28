"""Security master load and ISIN-based symbol-rename detection."""
import datetime as dt

import pandas as pd
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import Alias, Base, Security
from pipeline.ingest.securities import load_securities, normalise_name, parse_equity_l, parse_nifty500
from pipeline.prices.build import apply_renames, symbol_renames


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Tata Consultancy Services Ltd.", "tata consultancy services"),
        ("Larsen & Toubro Limited", "larsen and toubro"),
        ("360 ONE WAM LIMITED", "360 one wam"),
        ("The Ramco Cements Ltd.", "ramco cements"),
    ],
)
def test_normalise_name(raw, expected):
    assert normalise_name(raw) == expected


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)  # test-only; the app uses Alembic
    with Session(engine) as s:
        yield s


def test_load_real_master(session, phase0):
    eq = parse_equity_l(phase0 / "EQUITY_L.csv")
    n5 = parse_nifty500(phase0 / "ind_nifty500list.csv")
    counts = load_securities(session, eq, n5)
    session.commit()
    assert counts.securities_inserted == len(eq) + 3          # + 3 REITs not in EQUITY_L
    assert counts.nifty500 == len(n5)
    abb = session.scalars(select(Security).where(Security.symbol == "ABB")).one()
    assert abb.in_nifty500 and abb.industry == "Capital Goods" and abb.isin == "INE117A01022"
    assert session.scalars(select(Security).where(Security.symbol == "EMBASSY")).one().in_nifty500
    kinds = {a.kind for a in session.scalars(select(Alias).where(Alias.symbol == "ABB"))}
    assert kinds == {"official", "normalised", "symbol"}

    # idempotent: a second load updates, never duplicates
    again = load_securities(session, eq, n5)
    session.commit()
    assert again.securities_inserted == 0
    assert session.query(Security).count() == len(eq) + 3


def test_bse_bhavcopy_parse_real_file(phase0):
    from pipeline.ingest.bse_bhavcopy import parse

    b = parse(phase0 / "bse_bhavcopy_20261126.csv")
    rel = b[b["isin"] == "INE002A01018"].iloc[0]
    assert rel["bse_code"] == "500325" and rel["bse_symbol"] == "RELIANCE"
    assert b["isin"].is_unique and (b["bse_code"] != "").all()


def test_bse_codes_and_bse_only_companies(session, phase0):
    from pipeline.ingest.bse_bhavcopy import parse

    eq = parse_equity_l(phase0 / "EQUITY_L.csv")
    n5 = parse_nifty500(phase0 / "ind_nifty500list.csv")
    bse = parse(phase0 / "bse_bhavcopy_20261126.csv")
    counts = load_securities(session, eq, n5, bse)
    session.commit()
    rel = session.scalars(select(Security).where(Security.symbol == "RELIANCE")).one()
    assert rel.bse_code == "500325" and rel.exchanges == "NSE,BSE"
    assert counts.bse_only == int((~bse["isin"].isin(set(eq["isin"]) | set(n5["isin"]))).sum())
    only = session.scalars(select(Security).where(Security.exchanges == "BSE")).all()
    assert only and all(not s.in_nifty500 and s.bse_code for s in only)
    codes = {a.alias for a in session.scalars(select(Alias).where(Alias.symbol == "RELIANCE"))}
    assert "500325" in codes and "reliance industries ltd." in {c.lower() for c in codes}   # case-insensitive dedupe


def test_bse_only_symbol_never_collides():
    from pipeline.ingest.securities import bse_only_symbol

    assert bse_only_symbol("XYZ", "512345", {"ABB"}) == "XYZ"
    assert bse_only_symbol("ABB", "500002", {"ABB"}) == "BSE:500002"


def _rows(symbol, isin, days):
    return [{"symbol": symbol, "isin": isin, "date": d} for d in days]


def test_symbol_rename_is_detected_via_isin_and_date_bounded():
    d = dt.date
    # SYNTHETIC: OLDCO renamed to NEWCO (same ISIN); a different company reuses OLDCO later.
    df = pd.DataFrame(
        _rows("OLDCO", "INE000A01011", [d(2023, 1, 2), d(2023, 1, 3)])
        + _rows("NEWCO", "INE000A01011", [d(2023, 1, 4), d(2023, 1, 5)])
        + _rows("OLDCO", "INE999Z01019", [d(2025, 6, 2)])
    )
    renames = symbol_renames(df)
    assert renames == {"OLDCO": ("NEWCO", d(2023, 1, 3))}
    out = apply_renames(df, renames)
    assert out.loc[out["date"] < d(2024, 1, 1), "symbol"].tolist() == ["NEWCO"] * 4
    assert out.loc[out["date"] == d(2025, 6, 2), "symbol"].item() == "OLDCO"   # reuse kept apart


def test_isin_change_without_rename_is_not_a_rename():
    d = dt.date
    # SYNTHETIC: a split changes the ISIN but the symbol stays the same.
    df = pd.DataFrame(_rows("ABC", "INE111A01011", [d(2023, 1, 2)]) + _rows("ABC", "INE111A01029", [d(2023, 1, 3)]))
    assert symbol_renames(df) == {}
