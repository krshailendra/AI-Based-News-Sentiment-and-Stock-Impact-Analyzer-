"""Event-study aggregates and evaluation summaries, read from files the batch
jobs write (data/processed/study/<run>/, data/reports/). Every statistic keeps its n."""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import pandas as pd

from app.config import DATA_DIR, PROCESSED_DIR, REPO_ROOT

STUDY_DIR = PROCESSED_DIR / "study"
REPORT_DIR = DATA_DIR / "reports"


def available_run(run: str | None) -> str | None:
    for r in ([run] if run else ["phase6", "phase3"]):
        if (STUDY_DIR / r / "event_study_aggregates.parquet").exists():
            return r
    return None


@lru_cache(maxsize=8)
def _read(path: str, mtime: float) -> pd.DataFrame:  # mtime busts the cache when a job rewrites the file
    return pd.read_parquet(path)


def _load(run: str, name: str) -> pd.DataFrame:
    p = STUDY_DIR / run / name
    return _read(str(p), p.stat().st_mtime) if p.exists() else pd.DataFrame()


def _clean(records: list[dict]) -> list[dict]:
    return [{k: (None if isinstance(v, float) and not math.isfinite(v) else v) for k, v in r.items()} for r in records]


def _sector_run() -> str | None:
    """Phase 6 sector rows are macro/regulatory/sector stories only (few while media
    history is thin); phase 3 holds the filer-industry sector reactions. Use the
    run with more sector observations."""
    best, n_best = None, -1
    for r in ("phase6", "phase3"):
        agg = _load(r, "event_study_aggregates.parquet") if available_run(r) else pd.DataFrame()
        if agg.empty:
            continue
        t = agg[(agg["table"] == "sector_by_type") & (agg["metric"] == "car_0_1")]
        n = int(t["n"].sum()) if not t.empty else 0
        if n > n_best:
            best, n_best = r, n
    return best


def event_type_table(run: str | None, scope: str, coverage: str | None) -> dict:
    r = available_run(run) if run or scope != "sector" else _sector_run()
    if r is None:
        return {"run": None, "rows": [], "note": "No event study has been run yet (pipeline.cli run-study)."}
    agg = _load(r, "event_study_aggregates.parquet")
    if scope == "sector":
        t = agg[agg["table"] == "sector_by_type"]
    elif coverage:
        t = agg[(agg["table"] == "stock_by_type_coverage") & (agg["coverage"] == coverage)]
    else:
        t = agg[agg["table"] == "stock_by_type"]
    t = t.dropna(axis=1, how="all").drop(columns=["table"])
    return {"run": r, "scope": scope, "coverage": coverage, "rows": _clean(t.to_dict("records"))}


SPLITS = {"sentiment": "stock_by_type_sentiment", "coverage": "stock_by_type_coverage",
          "intraday": "stock_by_type_intraday"}


def event_type_detail(run: str | None, event_type: str, split: str | None) -> dict:
    r = available_run(run)
    if r is None:
        return {"run": None, "event_type": event_type, "curve": [], "split": [], "curves_by": []}
    curves = _load(r, "car_curves.parquet")
    stock_curve = curves[(curves["scope"] == "stock") & (curves["event_type"] == event_type)] if not curves.empty else curves
    sr = _sector_run() if run is None else r
    sc = _load(sr, "car_curves.parquet") if sr else pd.DataFrame()
    sector_curve = sc[(sc["scope"] == "sector") & (sc["event_type"] == event_type)] if not sc.empty else sc
    agg = _load(r, "event_study_aggregates.parquet")
    split_rows: list[dict] = []
    if split in SPLITS:
        t = agg[(agg["table"] == SPLITS[split]) & (agg["event_type"] == event_type)]
        split_rows = _clean(t.dropna(axis=1, how="all").drop(columns=["table"]).to_dict("records"))
    elif split == "sue":
        split_rows = sue_buckets(r, event_type)
    keep = ["day", "n", "car", "ci_lo", "ci_hi"]
    return {"run": r, "event_type": event_type,
            "curve": _clean(stock_curve[keep].to_dict("records")) if not stock_curve.empty else [],
            "sector_curve": _clean(sector_curve[keep].to_dict("records")) if not sector_curve.empty else [],
            "split_by": split, "split": split_rows}


SUE_FILE = "sue_buckets.parquet"
SUE_CUTS = [-math.inf, -0.5, 0.5, math.inf]
SUE_LABELS = ["miss (SUE < −0.5)", "in line (−0.5 to +0.5)", "beat (SUE > +0.5)"]


def compute_sue_buckets(run: str) -> pd.DataFrame:
    """CAR by earnings-surprise bucket for directly named companies in results stories, written to
    the study folder. SUE = (EPS − seasonal random-walk-with-drift forecast) / σ of past forecast
    errors, from the company's own filed history only (no lookahead; see nlp/sue.py). Fixed cut-offs
    at ±0.5σ, not quantiles. Run after run-study and after backfill-earnings."""
    rows = _load(run, "reaction_stock.parquet")
    out = STUDY_DIR / run / SUE_FILE
    if rows.empty:
        return pd.DataFrame()
    from pipeline.impact.model import load_sue_inputs
    from pipeline.study.aggregate import aggregate

    d = rows[rows["event_type"] == "results"]
    if "link_kind" in d:
        d = d[d["link_kind"] == "direct"]
    d = load_sue_inputs(d.reset_index(drop=True))
    d = d[d["sue"].notna()].copy()
    if d.empty:
        t = pd.DataFrame()
    else:
        d["sue_bucket"] = pd.cut(d["sue"], SUE_CUTS, labels=SUE_LABELS).astype(str)
        t = aggregate(d, ["sue_bucket"], metrics=["car_0_1", "car_0_5"])
        t["sue_bucket"] = pd.Categorical(t["sue_bucket"], SUE_LABELS, ordered=True)
        t = t.sort_values(["metric", "sue_bucket"]).assign(sue_bucket=lambda x: x["sue_bucket"].astype(str))
        t["companies_with_sue"] = int(d["symbol"].nunique())
    t.to_parquet(out, index=False)
    return t


def sue_buckets(run: str, event_type: str) -> list[dict]:
    """Precomputed SUE split (compute_sue_buckets); computed once and saved if the file is missing."""
    if event_type != "results":
        return []
    t = _load(run, SUE_FILE)
    if t.empty and not (STUDY_DIR / run / SUE_FILE).exists():
        t = compute_sue_buckets(run)
    return _clean(t.to_dict("records")) if not t.empty else []


def coverage_tables(run: str | None) -> dict:
    r = available_run(run or "phase6")
    if r != "phase6":
        return {"run": r, "tables": {}, "note": "The filings-vs-media comparison needs fused stories (phase6 run)."}
    agg = _load(r, "event_study_aggregates.parquet")
    names = ["stock_by_coverage", "stock_by_type_coverage", "stock_by_link_kind", "media_only_by_precision",
             "media_first_filing_day"]
    out = {n: _clean(agg[agg["table"] == n].dropna(axis=1, how="all").drop(columns=["table"]).to_dict("records"))
           for n in names}
    curves = _load(r, "car_curves.parquet")
    cov = curves[curves["scope"] == "stock_by_coverage"] if not curves.empty else curves
    out["curves_by_coverage"] = _clean(cov.dropna(axis=1, how="all").to_dict("records")) if not cov.empty else []
    return {"run": r, "tables": out}


def _json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def evaluation_summary() -> dict:
    out: dict = {"gold_tasks": {}, "impact": _json(REPORT_DIR / "impact_metrics.json"), "models": {}}
    for p in sorted(REPORT_DIR.glob("eval_*.json")):
        out["gold_tasks"][p.stem.removeprefix("eval_")] = _json(p)
    for name in ("event_classifier", "entity_sentiment"):
        out["models"][name] = _json(REPO_ROOT / "models" / name / "metrics.json")
    gold = DATA_DIR / "gold"
    out["gold_counts"] = ({p.stem: sum(1 for line in p.open(encoding="utf-8") if line.strip())
                           for p in sorted(gold.glob("*.jsonl"))} if gold.exists() else {})
    reports = {}
    for name in ("phase2_announcements.md", "phase3_study.md", "phase6_study.md"):
        p = REPORT_DIR / name
        if p.exists():
            reports[name] = p.read_text(encoding="utf-8")[:20000]
    out["reports"] = reports
    return out
