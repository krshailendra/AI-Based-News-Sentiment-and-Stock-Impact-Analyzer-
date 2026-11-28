"""Impact-model features (spec 6.9). Every feature is known at the story's
first-seen time; prices are used up to day -1 only.

NOT allowed (enforced by tests/test_impact.py): coverage, final media counts,
sentiment of documents after the day-0 cutoff, or any return from day 0 on.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CATEGORICAL = ["event_type", "sentiment_label", "first_source", "link_kind", "sector_group", "size_bucket"]
NUMERIC = ["extraction_confidence", "sentiment_prob", "sentiment_score", "sue", "has_sue", "media_docs_at_first_seen",
           "relevance", "pre_volatility", "pre_drift", "intraday", "day_of_week", "recent_story_count"]
FEATURES = CATEGORICAL + NUMERIC
FORBIDDEN = {"coverage", "coverage_final", "media_lead_minutes", "final_media_count", "latest_label", "latest_prob",
             "latest_score", "car_0_1", "car_0_5", "car_0_20", "ar0", "abn_volume", "abn_delivery", "scar_0_1",
             "filing_car_0_1", "filing_pre_drift"}

# Turnover tiers in Rs crore per day (trailing 60 sessions before day 0); fixed, so no lookahead.
SIZE_TIERS = [5, 25, 100, 500]
SIZE_LABELS = ["micro", "small", "mid", "large", "mega"]

SECTOR_GROUPS = {
    "Financial Services": "financials",
    "Information Technology": "tech_telecom", "Telecommunication": "tech_telecom",
    "Media Entertainment & Publication": "tech_telecom",
    "Healthcare": "healthcare",
    "Fast Moving Consumer Goods": "consumer", "Consumer Durables": "consumer", "Consumer Services": "consumer",
    "Textiles": "consumer", "Automobile and Auto Components": "consumer",
    "Oil Gas & Consumable Fuels": "energy_utilities", "Power": "energy_utilities",
    "Metals & Mining": "materials", "Chemicals": "materials", "Construction Materials": "materials",
    "Capital Goods": "industrials", "Construction": "industrials", "Services": "industrials", "Diversified": "industrials",
    "Realty": "real_estate",
}


def size_bucket(avg_turnover_rupees: float | None) -> str:
    if avg_turnover_rupees is None or not np.isfinite(avg_turnover_rupees):
        return "unknown"
    crore = avg_turnover_rupees / 1e7
    for tier, label in zip(SIZE_TIERS, SIZE_LABELS, strict=False):
        if crore < tier:
            return label
    return SIZE_LABELS[-1]


def sector_group(industry: str | None) -> str:
    return SECTOR_GROUPS.get(industry or "", "other")


def to_matrix(df: pd.DataFrame, categories: dict[str, list[str]] | None = None) -> tuple[pd.DataFrame, dict]:
    """Model input frame with fixed category levels (learned on training data)."""
    X = df[FEATURES].copy()
    cats = categories or {c: sorted(X[c].astype(str).fillna("unknown").unique().tolist()) for c in CATEGORICAL}
    for c in CATEGORICAL:
        X[c] = pd.Categorical(X[c].astype(str).fillna("unknown"), categories=cats[c])
    for c in NUMERIC:
        X[c] = pd.to_numeric(X[c], errors="coerce").astype(float)
    return X, cats
