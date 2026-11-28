"""Known split, REAL data (spec 6.8: "unit-test against a known split").

BAJFINANCE, ex-date 2025-06-16: Bonus 4:1 and face-value split Rs 2 -> Re 1 on
the same day (combined factor 10). Rows are the unadjusted NSE bhavcopy values
and the subjects are NSE's corporate-action texts, both exported from this
project's raw data."""
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pipeline.prices.adjust import apply_adjustment, build_factors

FIX = Path(__file__).parent / "fixtures"


def _load():
    prices = pd.read_csv(FIX / "known_split_bajfinance_2025.csv", parse_dates=["date"])
    prices["date"] = prices["date"].dt.date
    for c in ("volume", "deliv_qty"):
        prices[c] = prices[c].astype("Int64")
    actions = pd.read_csv(FIX / "known_split_bajfinance_2025_actions.csv", parse_dates=["ex_date"])
    actions["ex_date"] = actions["ex_date"].dt.date
    return prices, actions


def test_bajfinance_bonus_and_split_compound_to_ten():
    prices, actions = _load()
    f = build_factors(actions, prices)
    assert set(f["status"]) == {"applied"}
    assert sorted(f["factor"]) == [2.0, 5.0]
    adj = apply_adjustment(prices, f)
    before = adj[adj["date"] < dt.date(2025, 6, 16)]
    assert before["adj_factor"].tolist() == pytest.approx([10.0] * len(before))
    assert before.iloc[-1]["close"] == pytest.approx(933.10)          # 9331.0 / 10
    assert adj.loc[adj["date"] == dt.date(2025, 6, 16), "prev_close"].item() == pytest.approx(933.10)
    assert before.iloc[0]["volume"] == 23_496_010                     # 2,349,601 x 10
    rets = np.diff(np.log(adj["close"].to_numpy()))
    assert np.abs(rets).max() < 0.05                                  # cliff of -90% removed
