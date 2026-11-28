"""Impact features (no lookahead), analogs, alert text and webhook signing.
Story rows are SYNTHETIC."""
import datetime as dt
import json
import time

import numpy as np
import pandas as pd
import pytest

from pipeline.alerts.engine import fill, pct
from pipeline.alerts.webhook import derive_secret, secret_hash, sign, verify
from pipeline.impact.analogs import MIN_ANALOGS, AnalogIndex
from pipeline.impact.features import FEATURES, FORBIDDEN, sector_group, size_bucket, to_matrix
from pipeline.prices.calendar import TradingCalendar

DAYS = [dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(400)]
CAL = TradingCalendar([d for d in DAYS if d.weekday() < 5])


def test_no_feature_is_known_only_after_first_seen():
    assert not set(FEATURES) & FORBIDDEN
    assert "coverage" not in FEATURES and "final_media_count" not in FEATURES
    assert "media_docs_at_first_seen" in FEATURES            # the count at first-seen time is allowed


def test_size_bucket_uses_fixed_tiers():
    assert size_bucket(3e7) == "micro" and size_bucket(3e9) == "large" and size_bucket(1e11) == "mega"
    assert size_bucket(None) == "unknown"
    assert sector_group("Realty") == "real_estate" and sector_group(None) == "other"


def test_unseen_category_levels_do_not_break_prediction_frames():
    train = pd.DataFrame([{f: 0 for f in FEATURES} | {"event_type": "results", "sentiment_label": "positive",
                                                      "first_source": "filing", "link_kind": "direct",
                                                      "sector_group": "financials", "size_bucket": "large"}])
    _, cats = to_matrix(train)
    new = train.assign(event_type="never_seen")
    x, _ = to_matrix(new, cats)
    assert pd.isna(x.loc[0, "event_type"])                   # unknown level -> missing, not a crash


def _history(n: int, day0: dt.date) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    return pd.DataFrame({
        "story_id": range(1, n + 1), "event_type": "order_win", "link_kind": "direct", "sector_group": "industrials",
        "day0": [day0] * n, "car_0_5": rng.normal(0.01, 0.02, n), "sentiment_score": rng.uniform(-1, 1, n),
        "sue": np.nan, "size_bucket": "mid",
    })


def test_analogs_only_use_windows_closed_before_first_seen():
    day0 = CAL.days[100]
    idx = AnalogIndex(_history(40, day0), CAL)
    before_close = dt.datetime.combine(CAL.offset(day0, 3), dt.time(10), tzinfo=dt.UTC)
    after_close = dt.datetime.combine(CAL.offset(day0, 6), dt.time(10), tzinfo=dt.UTC)
    assert idx.find("order_win", "direct", "industrials", before_close, 0.3, None, "mid").n == 0
    res = idx.find("order_win", "direct", "industrials", after_close, 0.3, None, "mid")
    assert res.enough and res.n == 30 and res.median_car_5 is not None


def test_too_few_analogs_show_nothing_numeric():
    day0 = CAL.days[100]
    idx = AnalogIndex(_history(MIN_ANALOGS - 1, day0), CAL)
    res = idx.find("order_win", "direct", "industrials",
                   dt.datetime.combine(CAL.offset(day0, 10), dt.time(10), tzinfo=dt.UTC), 0.0, None, "mid")
    d = res.as_dict()
    assert not d["enough"] and d["median_car_5"] is None and d["message"] == "too few similar past stories"


def test_analog_agreement_follows_predicted_direction():
    day0 = CAL.days[100]
    h = _history(20, day0)
    h["car_0_5"] = [0.02] * 15 + [-0.02] * 5
    idx = AnalogIndex(h, CAL)
    res = idx.find("order_win", "direct", "industrials",
                   dt.datetime.combine(CAL.offset(day0, 10), dt.time(10), tzinfo=dt.UTC), 0.0, None, "mid")
    assert idx.agreement(res, "up") == pytest.approx(0.75) and idx.agreement(res, "down") == pytest.approx(0.25)
    assert idx.agreement(res, None) is None


def test_alert_numbers_are_inserted_by_code():
    text = fill("Across {n_analogs} similar stories the median was {car_5_median}.",
                {"n_analogs": "24", "car_5_median": pct(0.0142)})
    assert text == "Across 24 similar stories the median was +1.4%."


def test_webhook_signature_round_trip_and_tamper_detection():
    secret = derive_secret(7, "abc123", master="test-master")
    assert secret != derive_secret(8, "abc123", master="test-master")        # per webhook
    assert len(secret_hash(secret)) == 64
    body = json.dumps({"alert_id": 1, "symbol": "TCS"}).encode()
    ts = int(time.time())
    sig = sign(secret, ts, body)
    assert sig.startswith("sha256=") and verify(secret, ts, body, sig)
    assert not verify(secret, ts, body + b" ", sig)                              # body changed
    assert not verify(secret, ts - 3600, body, sign(secret, ts - 3600, body))    # replayed later
