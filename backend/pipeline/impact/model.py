"""Impact model (spec 6.9, guideline 15): LightGBM on CPU, isotonic-calibrated.

Targets per story-company pair:
  large_move = |CAR[0,+1]| > 2 x the stock's estimation-window residual std
  direction  = sign of CAR[0,+1], for large moves (second model)
Time-based split: train <= 2023-12-31, validate 2024, test from 2025-01-01.
Baselines: (a) event-type base rate, (b) logistic regression on event type + sentiment.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sqlalchemy import select

from app.config import DATA_DIR, PROCESSED_DIR, REPO_ROOT
from app.db import session_scope
from app.models import Document, Earnings, Event, Story, StoryDocument, StorySentiment
from pipeline.impact.features import CATEGORICAL, FEATURES, sector_group, size_bucket, to_matrix
from pipeline.prices.calendar import TradingCalendar

log = logging.getLogger("impact")

TRAIN_END, VAL_END = dt.date(2023, 12, 31), dt.date(2024, 12, 31)
MODEL_DIR = REPO_ROOT / "models" / "impact"
REPORT = DATA_DIR / "reports" / "impact_metrics.json"
VERSION = "impact_v2"   # v2 (2026-11-28): model-scored sentiment for all history, re-split stories, bonus-adjusted SUE
LARGE_SIGMA = 2.0
SEED = 20240101
PRE_VOL_WINDOW = 60
TURNOVER_WINDOW = 60
RECENT_DAYS = 30


def _price_features(rows: pd.DataFrame, cal: TradingCalendar) -> pd.DataFrame:
    """Trailing volatility and turnover, using sessions strictly before day 0."""
    px = pd.read_parquet(PROCESSED_DIR / "prices_adj", columns=["symbol", "date", "close", "turnover"],
                         filters=[("symbol", "in", sorted(rows["symbol"].unique()))])
    px["date"] = pd.to_datetime(px["date"]).dt.date
    vol, turn = [], []
    by_sym = {s: g.sort_values("date").reset_index(drop=True) for s, g in px.groupby("symbol")}
    for sym, d0 in zip(rows["symbol"], rows["day0"], strict=True):
        g = by_sym.get(sym)
        if g is None:
            vol.append(np.nan)
            turn.append(np.nan)
            continue
        i = int(g["date"].searchsorted(d0))              # first index >= day 0 -> use rows before it
        hist = g.iloc[max(0, i - PRE_VOL_WINDOW - 1):i]
        r = np.diff(np.log(hist["close"].to_numpy())) if len(hist) > 2 else np.array([])
        vol.append(float(r.std()) if len(r) >= 20 else np.nan)
        t = g.iloc[max(0, i - TURNOVER_WINDOW):i]["turnover"]
        turn.append(float(t.mean()) if len(t) >= 20 else np.nan)
    out = rows.copy()
    out["pre_volatility"] = vol
    out["size_bucket"] = [size_bucket(t) for t in turn]
    return out


def attach_sue(df: pd.DataFrame, earn: pd.DataFrame) -> pd.Series:
    """SUE of the results filed in the 3 days before first-seen (up to 12 h after, for
    the same filing's timestamp skew). Only results stories get one. Uses the
    first-filed values stored in `earnings`, so no restated numbers leak in."""
    out = pd.Series(np.nan, index=df.index)
    if earn.empty:
        return out
    earn = earn.assign(filed_at=pd.to_datetime(earn["filed_at"], utc=True))
    fs = pd.to_datetime(df["first_seen_at"], utc=True)
    for sym, g in earn.groupby("symbol"):
        for i in df.index[(df["symbol"] == sym) & (df["event_type"] == "results")]:
            cand = g[(g["filed_at"] <= fs[i] + pd.Timedelta(hours=12)) & (g["filed_at"] >= fs[i] - pd.Timedelta(days=3))]
            if not cand.empty:
                out.at[i] = float(cand.sort_values("filed_at").iloc[-1]["sue"])
    return out


def load_sue_inputs(rows: pd.DataFrame) -> pd.DataFrame:
    """rows (story_id, symbol, event_type) -> same rows with first_seen_at and sue."""
    with session_scope() as s:
        stories = pd.DataFrame(s.execute(select(Story.id.label("story_id"), Story.first_seen_at)).all())
        earn = pd.DataFrame(s.execute(select(Earnings.symbol, Earnings.filed_at, Earnings.sue)
                                      .where(Earnings.sue.is_not(None))).all())
    df = rows.merge(stories, on="story_id", how="left") if not stories.empty else rows.assign(first_seen_at=pd.NaT)
    return df.assign(sue=attach_sue(df, earn))


def build_dataset(run_label: str = "phase6") -> pd.DataFrame:
    rows = pd.read_parquet(PROCESSED_DIR / "study" / run_label / "reaction_stock.parquet")
    rows["day0"] = pd.to_datetime(rows["day0"]).dt.date
    cal = TradingCalendar.from_parquet()
    with session_scope() as s:
        stories = pd.DataFrame(s.execute(select(Story.id.label("story_id"), Story.first_seen_at, Story.first_source)).all())
        first_doc = pd.DataFrame(s.execute(
            select(StoryDocument.story_id, Document.id.label("doc_id"), Document.published_at, Document.source_group)
            .join(Document, Document.id == StoryDocument.document_id)).all())
        conf = pd.DataFrame(s.execute(select(Event.story_id, Event.extraction_confidence)
                                      .where(Event.story_id.is_not(None))).all())
        sent = pd.DataFrame(s.execute(select(StorySentiment.story_id, StorySentiment.symbol,
                                             StorySentiment.day0_prob)).all())
        earn = pd.DataFrame(s.execute(select(Earnings.symbol, Earnings.filed_at, Earnings.sue)
                                      .where(Earnings.sue.is_not(None))).all())
    df = rows.merge(stories, on="story_id", how="left")
    # media documents already seen at first-seen time (usually 0 or 1): never the final count
    fd = first_doc.merge(stories[["story_id", "first_seen_at"]], on="story_id")
    seen = fd[(fd["published_at"] <= fd["first_seen_at"]) & (fd["source_group"] != "filing")]
    df["media_docs_at_first_seen"] = df["story_id"].map(seen.groupby("story_id").size()).fillna(0).astype(int)
    if not conf.empty:
        df["extraction_confidence"] = df["story_id"].map(conf.groupby("story_id")["extraction_confidence"].max())
    else:
        df["extraction_confidence"] = np.nan
    if not sent.empty:
        df = df.merge(sent.dropna(subset=["symbol"]).rename(columns={"day0_prob": "sentiment_prob"}),
                      on=["story_id", "symbol"], how="left")
    else:
        df["sentiment_prob"] = np.nan
    df["sentiment_label"] = df["sentiment"].fillna("unknown")
    df["sentiment_score"] = pd.to_numeric(df.get("sentiment_score"), errors="coerce")
    df["sue"] = attach_sue(df, earn)
    df["has_sue"] = df["sue"].notna().astype(int)
    df["sector_group"] = df["industry"].map(sector_group)
    df["first_source"] = df["first_source"].fillna("filing")
    df["intraday"] = df["intraday"].astype(int)
    df["day_of_week"] = pd.to_datetime(df["day0"]).dt.dayofweek
    # stories for the same stock in the 30 days before first-seen
    fs = pd.to_datetime(df["first_seen_at"], utc=True)
    df["recent_story_count"] = 0
    for _sym, idx in df.groupby("symbol").groups.items():
        times = fs[idx].sort_values()
        arr = times.dt.tz_convert(None).to_numpy(dtype="datetime64[ns]")   # tz-aware -> object otherwise
        counts = np.searchsorted(arr, arr, side="left") - np.searchsorted(arr, arr - np.timedelta64(RECENT_DAYS, "D"))
        df.loc[times.index, "recent_story_count"] = counts
    df = _price_features(df, cal)
    df["large_move"] = (df["car_0_1"].abs() > LARGE_SIGMA * df["resid_std"]).astype(int)
    df["up"] = (df["car_0_1"] > 0).astype(int)
    return df.dropna(subset=["car_0_1", "resid_std"]).reset_index(drop=True)


def _split(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    d = df["day0"]
    return {"train": df[d <= TRAIN_END], "val": df[(d > TRAIN_END) & (d <= VAL_END)], "test": df[d > VAL_END]}


def _reliability(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= lo) & (p < hi) if hi < 1 else (p >= lo) & (p <= hi)
        if m.any():
            out.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": int(m.sum()), "mean_pred": float(p[m].mean()),
                        "observed": float(y[m].mean())})
    return out


def _metrics(y: np.ndarray, p: np.ndarray) -> dict:
    if len(np.unique(y)) < 2:
        return {"n": int(len(y)), "note": "single class in split"}
    return {"n": int(len(y)), "positives": int(y.sum()), "auc": round(float(roc_auc_score(y, p)), 4),
            "pr_auc": round(float(average_precision_score(y, p)), 4),
            "brier": round(float(brier_score_loss(y, p)), 4), "reliability": _reliability(y, p)}


@dataclass
class TrainedImpact:
    booster: lgb.Booster
    iso: IsotonicRegression
    dir_booster: lgb.Booster | None
    dir_iso: IsotonicRegression | None
    categories: dict


def _fit(train: pd.DataFrame, val: pd.DataFrame, target: str, cats: dict) -> tuple[lgb.Booster, IsotonicRegression]:
    Xtr, _ = to_matrix(train, cats)
    Xva, _ = to_matrix(val, cats)
    params = {"objective": "binary", "learning_rate": 0.03, "num_leaves": 31, "min_data_in_leaf": 40,
              "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 1.0,
              "verbose": -1, "seed": SEED, "deterministic": True}
    dtr = lgb.Dataset(Xtr, train[target], categorical_feature=CATEGORICAL)
    dva = lgb.Dataset(Xva, val[target], reference=dtr, categorical_feature=CATEGORICAL)
    booster = lgb.train(params, dtr, num_boost_round=2000, valid_sets=[dva],
                        callbacks=[lgb.early_stopping(100, verbose=False)])
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(
        booster.predict(Xva, num_iteration=booster.best_iteration), val[target])
    return booster, iso


def train_and_evaluate(run_label: str = "phase6") -> dict:
    df = build_dataset(run_label)
    # the same rows (features known at first-seen + realised CARs) are the analog history for alerts
    df.to_parquet(PROCESSED_DIR / "study" / run_label / "impact_dataset.parquet", index=False)
    parts = _split(df)
    if min(len(p) for p in parts.values()) < 50:
        raise RuntimeError(f"too little data per split: { {k: len(v) for k, v in parts.items()} }")
    _, cats = to_matrix(parts["train"])
    booster, iso = _fit(parts["train"], parts["val"], "large_move", cats)
    Xte, _ = to_matrix(parts["test"], cats)
    y = parts["test"]["large_move"].to_numpy()
    p_model = iso.predict(booster.predict(Xte, num_iteration=booster.best_iteration))

    base_rate = parts["train"].groupby("event_type")["large_move"].mean()
    p_base = parts["test"]["event_type"].map(base_rate).fillna(parts["train"]["large_move"].mean()).to_numpy()
    lr_cols = ["event_type", "sentiment_label"]
    Xlr_tr = pd.get_dummies(parts["train"][lr_cols].astype(str))
    Xlr_te = pd.get_dummies(parts["test"][lr_cols].astype(str)).reindex(columns=Xlr_tr.columns, fill_value=0)
    lr = LogisticRegression(max_iter=2000).fit(Xlr_tr, parts["train"]["large_move"])
    p_lr = lr.predict_proba(Xlr_te)[:, 1]

    # direction | large move
    large = {k: v[v["large_move"] == 1] for k, v in parts.items()}
    dir_booster = dir_iso = None
    direction = {"note": "too few large moves"}
    if min(len(v) for v in large.values()) >= 30:
        dir_booster, dir_iso = _fit(large["train"], large["val"], "up", cats)
        Xd, _ = to_matrix(large["test"], cats)
        pd_ = dir_iso.predict(dir_booster.predict(Xd, num_iteration=dir_booster.best_iteration))
        yd = large["test"]["up"].to_numpy()
        sent_base = (large["test"]["sentiment_score"].fillna(0) > 0).astype(float).to_numpy() * 0.5 + 0.25
        direction = {"model": _metrics(yd, pd_), "baseline_sentiment_sign": _metrics(yd, sent_base)}

    by_type = {}
    for et, g in parts["test"].assign(p=p_model).groupby("event_type"):
        if len(g) >= 50 and g["large_move"].nunique() == 2:
            by_type[et] = {"n": len(g), "auc": round(float(roc_auc_score(g["large_move"], g["p"])), 4),
                           "base_rate_test": round(float(g["large_move"].mean()), 4)}
    report = {
        "version": VERSION, "unit": "story-company pair", "target": f"|CAR[0,+1]| > {LARGE_SIGMA} x residual std",
        "split": {"train": f"<= {TRAIN_END}", "validate": f"{TRAIN_END} .. {VAL_END}", "test": f"> {VAL_END}"},
        "n": {k: len(v) for k, v in parts.items()},
        "base_rate": {k: round(float(v["large_move"].mean()), 4) for k, v in parts.items()},
        "large_move": {"lightgbm_isotonic": _metrics(y, p_model), "baseline_event_type_rate": _metrics(y, p_base),
                       "baseline_logistic_type_sentiment": _metrics(y, p_lr)},
        "direction_given_large": direction, "by_event_type_test": by_type,
        "features": FEATURES, "best_iteration": booster.best_iteration,
        "feature_importance": dict(sorted(zip(FEATURES, booster.feature_importance("gain").round(1).tolist(), strict=True),
                                          key=lambda kv: -kv[1])),
        "trained_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(MODEL_DIR / "large_move.txt"), num_iteration=booster.best_iteration)
    _save_iso(iso, MODEL_DIR / "large_move_isotonic.json")
    if dir_booster is not None:
        dir_booster.save_model(str(MODEL_DIR / "direction.txt"), num_iteration=dir_booster.best_iteration)
        _save_iso(dir_iso, MODEL_DIR / "direction_isotonic.json")
    (MODEL_DIR / "meta.json").write_text(json.dumps({"version": VERSION, "categories": cats, "features": FEATURES},
                                                    indent=1), encoding="utf-8")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return report


def _save_iso(iso: IsotonicRegression, path) -> None:  # noqa: ANN001
    path.write_text(json.dumps({"x": iso.X_thresholds_.tolist(), "y": iso.y_thresholds_.tolist()}), encoding="utf-8")


def _load_iso(path) -> tuple[np.ndarray, np.ndarray]:  # noqa: ANN001
    d = json.loads(path.read_text(encoding="utf-8"))
    return np.array(d["x"]), np.array(d["y"])


class ImpactPredictor:
    """Loads models/impact/ once; returns calibrated p_large and p_up."""

    def __init__(self) -> None:
        self.ok = (MODEL_DIR / "large_move.txt").exists()
        if not self.ok:
            log.warning("impact model not trained yet (models/impact/ missing): confidence uses analogs + extraction only")
            return
        meta = json.loads((MODEL_DIR / "meta.json").read_text(encoding="utf-8"))
        self.version, self.categories = meta["version"], meta["categories"]
        self.large = lgb.Booster(model_file=str(MODEL_DIR / "large_move.txt"))
        self.large_iso = _load_iso(MODEL_DIR / "large_move_isotonic.json")
        self.dir = lgb.Booster(model_file=str(MODEL_DIR / "direction.txt")) if (MODEL_DIR / "direction.txt").exists() else None
        self.dir_iso = _load_iso(MODEL_DIR / "direction_isotonic.json") if self.dir else None

    def predict(self, rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray | None]:
        X, _ = to_matrix(rows, self.categories)
        p_large = np.interp(self.large.predict(X), *self.large_iso)
        p_up = np.interp(self.dir.predict(X), *self.dir_iso) if self.dir else None
        return p_large, p_up
