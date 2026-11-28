"""Event-day mapping, market model, confounding and bootstrap.
All price series here are SYNTHETIC fixtures with known answers."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pipeline.prices.calendar import TradingCalendar
from pipeline.study.aggregate import aggregate, bootstrap_mean_ci, car_curves
from pipeline.study.event_day import map_event_day
from pipeline.study.event_study import EST_END, MIN_EST_OBS, WINDOW, market_model_event
from pipeline.study.runner import flag_confounding

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
d = dt.date
# Mon 27 Jan, Tue 28 Jan, (Wed 29 holiday), Thu 30, Fri 31, Sat 1 Feb special session, Mon 3 Feb
CAL = TradingCalendar([d(2025, 1, 27), d(2025, 1, 28), d(2025, 1, 30), d(2025, 1, 31), d(2025, 2, 1),
                       d(2025, 2, 3)])


def ist(y, m, day, hh, mm, ss=0):
    return dt.datetime(y, m, day, hh, mm, ss, tzinfo=IST).astimezone(dt.UTC)


@pytest.mark.parametrize(("ts", "day0", "intraday"), [
    (ist(2025, 1, 28, 8, 30), d(2025, 1, 28), False),     # before open, trading day
    (ist(2025, 1, 28, 9, 15), d(2025, 1, 28), True),      # at open
    (ist(2025, 1, 28, 15, 29, 59), d(2025, 1, 28), True),
    (ist(2025, 1, 28, 15, 30), d(2025, 1, 30), False),    # at close -> next session (skips holiday)
    (ist(2025, 1, 28, 21, 0), d(2025, 1, 30), False),
    (ist(2025, 1, 29, 11, 0), d(2025, 1, 30), False),     # holiday -> next session
    (ist(2025, 1, 31, 18, 0), d(2025, 2, 1), False),      # Friday evening -> Saturday session
    (ist(2025, 2, 2, 10, 0), d(2025, 2, 3), False),       # Sunday -> Monday
])
def test_event_day_mapping(ts, day0, intraday):
    dz = map_event_day(ts, CAL)
    assert (dz.day0, dz.intraday) == (day0, intraday)


def test_event_day_beyond_calendar_is_none():
    assert map_event_day(ist(2025, 2, 3, 16, 0), CAL) is None


def test_utc_input_is_converted_to_ist():
    # 03:50 UTC = 09:20 IST -> intraday on that day
    dz = map_event_day(dt.datetime(2025, 1, 28, 3, 50, tzinfo=dt.UTC), CAL)
    assert dz.day0 == d(2025, 1, 28) and dz.intraday


def _synthetic(alpha=0.0005, beta=1.3, n=400, t0=300, shock=0.04, seed=7):
    """SYNTHETIC returns: r = alpha + beta*m + noise, plus a +4% shock on day 0."""
    rng = np.random.default_rng(seed)
    m = rng.normal(0, 0.01, n)
    r = alpha + beta * m + rng.normal(0, 0.005, n)
    r[t0] += shock
    return r, m, t0


def test_market_model_recovers_parameters_and_shock():
    r, m, t0 = _synthetic()
    res = market_model_event(r, m, t0, len(r))
    assert res.beta == pytest.approx(1.3, abs=0.08)
    assert res.alpha == pytest.approx(0.0005, abs=0.001)
    assert res.ar0 == pytest.approx(0.04, abs=0.015)
    assert res.est_n == EST_END - (-250) + 1
    assert res.ar.shape == (len(WINDOW),)


def test_estimation_window_ends_at_day_minus_30():
    # A huge shock at day -29 must not move beta/alpha; one at day -30 must.
    r, m, t0 = _synthetic(shock=0.0)
    base = market_model_event(r, m, t0, len(r))
    r29 = r.copy()
    r29[t0 - 29] += 0.5
    assert market_model_event(r29, m, t0, len(r)).alpha == pytest.approx(base.alpha)
    r30 = r.copy()
    r30[t0 - 30] += 0.5
    assert market_model_event(r30, m, t0, len(r)).alpha != pytest.approx(base.alpha)


def test_short_history_is_excluded():
    r, m, _ = _synthetic()
    assert market_model_event(r, m, 100, len(r)) == "short_history"           # window starts before data
    r2 = r.copy()
    r2[:300] = np.nan
    r2[300 - 250:300 - 250 + MIN_EST_OBS - 1] = 0.001
    assert market_model_event(r2, m, 300, len(r2)) == "short_history"          # too few observations


def test_open_windows_are_not_reported():
    r, m, _ = _synthetic(n=310, t0=300)
    res = market_model_event(r, m, 300, len(r))
    assert res.car_0_5 is not None and res.car_0_20 is None                    # day +20 not yet traded


def test_missing_day_is_not_interpolated():
    r, m, t0 = _synthetic()
    r[t0 + 1] = np.nan
    res = market_model_event(r, m, t0, len(r))
    assert res.missing_days == 1
    assert res.car_0_1 == pytest.approx(res.ar0)


def test_confounding_window_and_scheduling_notices():
    days = [CAL.days[i] for i in (0, 1, 2, 5)]
    pairs = pd.DataFrame({
        "symbol": ["A", "A", "A", "A"],
        "event_type": ["results", "order_win", "board_meeting_notice", "results"],
        "day0": days,
    })
    flags = flag_confounding(pairs, CAL).tolist()
    # results (0) and order_win (1) are within 2 sessions -> both confounded;
    # the notice is confounded by them; the last results (pos 5) is 3 sessions away -> clean
    assert flags == [True, True, True, False]
    only_notice = pd.DataFrame({"symbol": ["B", "B"], "event_type": ["results", "board_meeting_notice"],
                                "day0": [CAL.days[1], CAL.days[0]]})
    assert flag_confounding(only_notice, CAL).tolist() == [False, True]


def test_bootstrap_is_reproducible_and_covers_mean():
    v = np.random.default_rng(1).normal(0.01, 0.02, 500)
    lo, hi = bootstrap_mean_ci(v)
    assert (lo, hi) == bootstrap_mean_ci(v)
    assert lo < v.mean() < hi and hi - lo < 0.01


def test_one_row_per_story_in_aggregates():
    rows = pd.DataFrame({"event_type": ["results"] * 3, "car_0_1": [0.01, 0.02, -0.01],
                         "confounded": [False, False, True], "story_id": [1, 2, 3]})
    agg = aggregate(rows, ["event_type"], metrics=["car_0_1"]).iloc[0]
    assert agg["n"] == 2 and agg["n_incl_confounded"] == 3 and agg["n_confounded"] == 1
    assert agg["mean"] == pytest.approx(0.015)


def test_car_curve_uses_complete_unconfounded_events():
    rows = pd.DataFrame({"event_type": ["x", "x", "x"], "confounded": [False, False, True]})
    ar = np.zeros((3, len(WINDOW)))
    ar[:, 5] = [0.02, 0.04, 0.5]          # day-0 AR; the confounded one is ignored
    curve = car_curves(rows, ar, ["event_type"], WINDOW).set_index("day")
    assert curve.loc[0, "car"] == pytest.approx(0.03) and curve.loc[0, "n"] == 2
    assert curve.loc[-1, "car"] == pytest.approx(0.0)
