"""Corporate-action parsing and back-adjustment.

Subjects below are real NSE corporate-action texts (2023 listing). Price series
are SYNTHETIC test fixtures (labelled per non-negotiable 1); a real known-split
check lives in test_known_split.py.
"""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pipeline.prices.adjust import apply_adjustment, build_factors, parse_action


@pytest.mark.parametrize(
    ("subject", "kind", "factor"),
    [
        ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share", "split", 10.0),
        ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", "split", 5.0),
        ("Face Value Split (Sub-Division) - From Rs 5/- Per Share To Rs 2/- Per Share", "split", 2.5),
        ("Bonus 1:1", "bonus", 2.0),
        ("Bonus 1:2", "bonus", 1.5),
        ("Bonus 13:10", "bonus", 2.3),
        ("Bonus 3:1", "bonus", 4.0),
        ("Bonus Ncrps 1:116", "other", None),
        ("Scheme Of Arrangement - Bonus Ncrps 1:10", "other", None),
        ("Rights 1:5 @ Premium Rs 95/-", "rights", None),
        ("Demerger", "demerger", None),
        ("Dividend - Rs 5 Per Share", "other", None),
        ("Annual General Meeting", "other", None),
    ],
)
def test_parse_action(subject, kind, factor):
    p = parse_action(subject)
    assert p.kind == kind
    if factor is None:
        assert p.text_factor is None
    else:
        assert p.text_factor == pytest.approx(factor)


def _synthetic_split_prices() -> pd.DataFrame:
    """SYNTHETIC: 1:5 split (FV 10 -> 2) effective on day 3. As in real NSE
    bhavcopies (VGL, 2026-11-27), prev_close on the ex-date is the RAW previous
    close (102), not an adjusted one."""
    days = [dt.date(2024, 1, d) for d in (1, 2, 3, 4)]
    return pd.DataFrame({
        "symbol": ["ABC"] * 4,
        "date": days,
        "open": [99.0, 101.0, 20.5, 20.7],
        "high": [101.0, 103.0, 20.9, 21.0],
        "low": [98.0, 100.0, 20.1, 20.4],
        "close": [100.0, 102.0, 20.6, 20.8],
        "prev_close": [99.0, 100.0, 102.0, 20.6],
        "volume": pd.array([1000, 1200, 6100, 5900], dtype="Int64"),
        "deliv_qty": pd.array([500, 600, 3000, 2900], dtype="Int64"),
        "deliv_per": [50.0, 50.0, 49.2, 49.2],
    })


def _ca(symbol: str, subject: str, ex: dt.date) -> pd.DataFrame:
    return pd.DataFrame([{"symbol": symbol, "subject": subject, "ex_date": ex}])


def test_split_back_adjustment():
    prices = _synthetic_split_prices()
    ca = _ca("ABC", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
             dt.date(2024, 1, 3))
    factors = build_factors(ca, prices)
    assert factors.iloc[0]["status"] == "applied"           # observed jump confirms the text factor
    assert factors.iloc[0]["observed_jump"] == pytest.approx(102.0 / 20.5)

    adj = apply_adjustment(prices, factors)
    assert adj["close"].tolist() == pytest.approx([20.0, 20.4, 20.6, 20.8])
    assert adj["prev_close"].tolist() == pytest.approx([19.8, 20.0, 20.4, 20.6])  # raw 102 -> 20.4
    assert adj["volume"].tolist() == [5000, 6000, 6100, 5900]
    assert adj["deliv_qty"].tolist() == [2500, 3000, 3000, 2900]
    assert adj["deliv_per"].tolist() == [50.0, 50.0, 49.2, 49.2]  # unchanged
    rets = np.diff(np.log(adj["close"].to_numpy()))
    assert np.abs(rets).max() < 0.05                         # no split cliff left


def test_two_events_compound():
    prices = _synthetic_split_prices()
    extra = pd.DataFrame({
        "symbol": ["ABC"], "date": [dt.date(2024, 1, 5)], "open": [10.5], "high": [10.6],
        "low": [10.3], "close": [10.5], "prev_close": [10.4],
        "volume": pd.array([12000], dtype="Int64"), "deliv_qty": pd.array([6000], dtype="Int64"),
        "deliv_per": [50.0],
    })
    prices = pd.concat([prices, extra], ignore_index=True)
    ca = pd.concat([
        _ca("ABC", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", dt.date(2024, 1, 3)),
        _ca("ABC", "Bonus 1:1", dt.date(2024, 1, 5)),
    ])
    adj = apply_adjustment(prices, build_factors(ca, prices))
    assert adj.loc[0, "close"] == pytest.approx(100.0 / 10.0)   # both factors before day 3
    assert adj.loc[2, "close"] == pytest.approx(20.6 / 2.0)     # only the bonus after day 3
    assert adj.loc[4, "close"] == pytest.approx(10.5)           # last day untouched


def test_same_day_split_and_bonus_match_their_product():
    # SYNTHETIC: bonus 1:1 (x2) + split 10->2 (x5) on day 3; prices drop 102 -> 10.2
    prices = _synthetic_split_prices()
    prices.loc[2:, ["open", "high", "low", "close"]] = [[10.25, 10.4, 10.1, 10.3], [10.3, 10.5, 10.2, 10.4]]
    ca = pd.concat([
        _ca("ABC", "Bonus 1:1", dt.date(2024, 1, 3)),
        _ca("ABC", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", dt.date(2024, 1, 3)),
    ])
    f = build_factors(ca, prices)
    assert list(f["status"]) == ["applied", "applied"]
    adj = apply_adjustment(prices, f)
    assert adj.loc[1, "close"] == pytest.approx(10.2)


def test_wrong_ex_date_is_shifted_to_the_adjusted_session():
    prices = _synthetic_split_prices()
    ca = _ca("ABC", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
             dt.date(2024, 1, 2))   # listed one session early
    f = build_factors(ca, prices)
    assert f.iloc[0]["status"] == "applied_shifted"
    assert f.iloc[0]["effective_date"] == dt.date(2024, 1, 3)


def test_rights_is_flagged_not_adjusted():
    prices = _synthetic_split_prices()
    f = build_factors(_ca("ABC", "Rights 1:5 @ Premium Rs 50/-", dt.date(2024, 1, 3)), prices)
    assert f.iloc[0]["status"] == "flag_confounded"
    assert pd.isna(f.iloc[0]["factor"])
    assert f.iloc[0]["effective_date"] == dt.date(2024, 1, 3)
    assert apply_adjustment(prices, f)["close"].tolist() == prices["close"].tolist()


def test_rights_with_terms_uses_terp():
    prices = _synthetic_split_prices()
    prices.loc[2:, ["open", "close"]] = [[93.5, 94.0], [94.2, 95.0]]   # SYNTHETIC ex-rights drop
    ca = pd.DataFrame([{"symbol": "ABC", "subject": "Rights 1:5 @ Premium Rs 40/-",
                        "ex_date": dt.date(2024, 1, 3), "face_value": "10"}])
    f = build_factors(ca, prices)
    terp = (5 * 102.0 + 1 * 50.0) / 6                                   # S = FV 10 + premium 40
    assert f.iloc[0]["status"] == "applied_rights_terp"
    assert f.iloc[0]["factor"] == pytest.approx(102.0 / terp)
    adj = apply_adjustment(prices, f)
    assert adj.loc[1, "close"] == pytest.approx(terp)                   # cum price -> TERP


def test_out_of_the_money_rights_are_flagged():
    prices = _synthetic_split_prices()
    ca = pd.DataFrame([{"symbol": "ABC", "subject": "Rights 1:5 @ Premium Rs 190/-",
                        "ex_date": dt.date(2024, 1, 3), "face_value": "10"}])   # S = 200 > 102
    assert build_factors(ca, prices).iloc[0]["status"] == "flag_confounded"


def test_action_before_first_price_row_is_not_applied():
    # Regression: the factor used to be applied at the first available day,
    # dividing prices that were already post-split.
    prices = _synthetic_split_prices().iloc[2:].reset_index(drop=True)
    ca = _ca("ABC", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
             dt.date(2024, 1, 3))
    f = build_factors(ca, prices)
    assert f.iloc[0]["status"] == "before_data"
    assert apply_adjustment(prices, f)["close"].tolist() == prices["close"].tolist()


def test_unconfirmed_action_is_logged_not_applied():
    prices = _synthetic_split_prices()
    prices.loc[2:, ["open", "close"]] = [[102.5, 103.0], [103.2, 104.0]]   # no split in prices
    ca = _ca("ABC", "Bonus 1:1", dt.date(2024, 1, 3))
    f = build_factors(ca, prices)
    assert f.iloc[0]["status"] == "no_jump_found"
    assert apply_adjustment(prices, f)["close"].tolist() == prices["close"].tolist()


def test_small_bonus_needs_a_tight_match():
    # SYNTHETIC: Bonus 1:10 (factor 1.1). A 3% overnight gap must not be mistaken for it.
    prices = _synthetic_split_prices()
    prices.loc[2:, ["open", "close"]] = [[99.0, 99.5], [99.8, 100.1]]      # 102 -> 99: jump 1.03
    f = build_factors(_ca("ABC", "Bonus 1:10", dt.date(2024, 1, 3)), prices)
    assert f.iloc[0]["status"] == "no_jump_found"


def test_unknown_symbol_is_reported_not_dropped():
    f = build_factors(_ca("ZZZ", "Bonus 1:1", dt.date(2024, 1, 3)), _synthetic_split_prices())
    assert f.iloc[0]["status"] == "no_prices"


def test_no_actions_leaves_prices_unchanged():
    prices = _synthetic_split_prices()
    adj = apply_adjustment(prices, build_factors(pd.DataFrame(columns=["symbol", "subject", "ex_date"]), prices))
    assert adj["close"].tolist() == prices["close"].tolist()
    assert (adj["adj_factor"] == 1.0).all()
