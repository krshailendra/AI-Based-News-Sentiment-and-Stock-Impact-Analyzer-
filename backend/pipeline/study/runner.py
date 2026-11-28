"""Build Phase 3 stories and run the stock + sector event study (spec 6.8, 9).

Phase 3 stories: each filing is its own story (spec 6.8), except that exact
duplicates (same company, same primary event type, same day 0, e.g. a board
outcome and a separate results filing) are merged. That is deterministic
de-duplication, not semantic story fusion (Phase 6).
"""
from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, delete, insert, select, update
from sqlalchemy.orm import Session

from app.config import DATA_DIR, PROCESSED_DIR
from app.db import session_scope
from app.enums import Coverage, EventType, SourceGroup, TimePrecision
from app.models import (
    Document,
    Event,
    ReactionReturn,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
)
from app.timeutil import IST, now_utc
from pipeline.prices.calendar import TradingCalendar
from pipeline.study.aggregate import aggregate, car_curves
from pipeline.study.event_day import map_event_day
from pipeline.study.event_study import (
    WINDOW,
    abnormal_volume_delivery,
    equal_weight_series,
    load_market_data,
    market_model_event,
    sector_series,
)

log = logging.getLogger("study.runner")

# Scheduling notices carry no information about the outcome; they never confound.
NON_CONFOUNDING = {EventType.board_meeting_notice.value}
CONFOUND_WINDOW = 2
CORP_ACTION_WINDOW = (-5, 20)
COVERAGE_WINDOW = dt.timedelta(hours=48)
STUDY_DIR = PROCESSED_DIR / "study"
REPORT_DIR = DATA_DIR / "reports"


# -- stories ---------------------------------------------------------------------
@dataclass
class StoryBuild:
    events_mapped: int = 0
    documents: int = 0
    stories: int = 0
    merged_duplicates: int = 0
    beyond_calendar: int = 0


def build_phase3_stories(session: Session, cal: TradingCalendar) -> StoryBuild:
    sb = StoryBuild()
    rows = session.execute(
        select(Event.id, Event.document_id, Event.symbol, Event.event_type, Event.extraction_confidence,
               Document.published_at)
        .join(Document, Document.id == Event.document_id)
    ).all()
    nifty = set(session.scalars(select(Security.symbol).where(Security.in_nifty500.is_(True))))

    day_cache: dict[dt.datetime, tuple] = {}
    updates = []
    by_doc: dict[int, list] = defaultdict(list)
    for r in rows:
        key = r.published_at
        if key not in day_cache:
            dz = map_event_day(r.published_at, cal)
            day_cache[key] = (dz.day0, dz.intraday) if dz else (None, None)
        day0, intraday = day_cache[key]
        updates.append({"eid": r.id, "d0": day0, "intra": intraday})
        if day0 is None:
            sb.beyond_calendar += 1
        if r.event_type != EventType.routine.value and r.symbol in nifty and day0 is not None:
            by_doc[r.document_id].append(r)
    if updates:
        ev = Event.__table__
        session.execute(ev.update().where(ev.c.id == bindparam("eid"))
                        .values(event_day=bindparam("d0"), intraday=bindparam("intra")), updates)
    sb.events_mapped = len(updates)

    groups: dict[tuple, list] = defaultdict(list)
    for doc_id, evs in by_doc.items():
        primary = sorted(evs, key=lambda e: (-e.extraction_confidence, e.id))[0]
        day0 = day_cache[primary.published_at][0]
        groups[(primary.symbol, primary.event_type, day0)].append((doc_id, primary.published_at))
    sb.documents = len(by_doc)

    session.execute(delete(Story))  # cascades story_documents and reaction_returns
    session.execute(update(Event).values(story_id=None))
    cutoff = now_utc() - COVERAGE_WINDOW
    keys = list(groups)
    story_rows = []
    for key in keys:
        first = min(p for _, p in groups[key])
        story_rows.append({
            "first_seen_at": first, "first_source": SourceGroup.filing.value, "first_filing_at": first,
            "first_media_at": None, "media_lead_minutes": None, "coverage": Coverage.filing_only.value,
            "coverage_final": _aware(first) < cutoff, "time_precision": TimePrecision.exact.value,
            "primary_event_type": key[1],
        })
    ids = list(session.scalars(insert(Story).returning(Story.id, sort_by_parameter_order=True), story_rows)) \
        if story_rows else []
    links, ev_updates = [], []
    for sid, key in zip(ids, keys, strict=True):
        for doc_id, _ in groups[key]:
            links.append({"story_id": sid, "document_id": doc_id})
            ev_updates.append({"did": doc_id, "sid": sid})
    if links:
        session.execute(insert(StoryDocument), links)
        ev = Event.__table__
        session.execute(ev.update().where(ev.c.document_id == bindparam("did")).values(story_id=bindparam("sid")),
                        ev_updates)
    sb.stories = len(ids)
    sb.merged_duplicates = sb.documents - sb.stories
    return sb


def _end_of_ist_day(ts: dt.datetime) -> dt.datetime:
    """23:59 IST on the IST date of ts (for timestamps that only carry a date)."""
    local = _aware(pd.Timestamp(ts).to_pydatetime()).astimezone(IST)
    return dt.datetime.combine(local.date(), dt.time(23, 59), tzinfo=IST).astimezone(dt.UTC)


def _aware(ts: dt.datetime) -> dt.datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.UTC)


# -- study ---------------------------------------------------------------------------
@dataclass
class StudyReport:
    pairs: int = 0
    stock_rows: int = 0
    sector_rows: int = 0
    excluded: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    confounded: int = 0


def load_story_pairs(session: Session, cal: TradingCalendar) -> pd.DataFrame:
    """Phase 3 baseline, "filings only": one row per (story, filer) for typed stories filed by a Nifty 500
    company, timed by the company's own first filing in the story (news is ignored). Works on the
    current story table without changing it, so it can be rerun after fusion."""
    nifty = set(session.scalars(select(Security.symbol).where(Security.in_nifty500.is_(True))))
    q = (select(Story.id.label("story_id"), Story.primary_event_type.label("event_type"),
                Document.published_at.label("first_seen_at"), Story.coverage_final,
                Document.filer_symbol.label("symbol"))
         .join(StoryDocument, StoryDocument.story_id == Story.id)
         .join(Document, Document.id == StoryDocument.document_id)
         .where(Document.source_group == SourceGroup.filing.value, Story.primary_event_type.is_not(None),
                Document.filer_symbol.is_not(None)))
    df = pd.DataFrame(session.execute(q).all())
    if df.empty:
        return df
    df = df[df["symbol"].isin(nifty)]
    df = df.sort_values("first_seen_at").drop_duplicates(subset=["story_id", "symbol"])
    df["coverage"] = Coverage.filing_only.value
    mapped = [map_event_day(ts, cal) for ts in df["first_seen_at"]]
    df["day0"] = [m.day0 if m else None for m in mapped]
    df["intraday"] = [m.intraday if m else None for m in mapped]
    industries = dict(session.execute(select(Security.symbol, Security.industry)).all())
    df["industry"] = df["symbol"].map(industries)
    return df.dropna(subset=["day0"]).reset_index(drop=True)


PHASE6_MIN_RELEVANCE = 0.5      # same bar as alerts (spec 6.9)


def load_story_pairs_phase6(session: Session, cal: TradingCalendar) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fused stories (Phase 6): story-company pairs (direct mentions with
    relevance >= 0.5, and sector-exposed Nifty 500 stocks) and story-sector pairs
    (macro / regulatory / sector stories). Only stories whose 48 h coverage
    window has closed are studied (guideline 16)."""
    n5 = dict(session.execute(select(Security.symbol, Security.industry).where(Security.in_nifty500.is_(True))).all())
    q = (select(StoryAffected.story_id, StoryAffected.symbol, StoryAffected.sector, StoryAffected.link_kind,
                StoryAffected.relevance, StoryAffected.via_sector, Story.primary_event_type.label("event_type"),
                Story.first_seen_at, Story.first_filing_at, Story.coverage, Story.coverage_final,
                Story.time_precision, Story.media_lead_minutes)
         .join(Story, Story.id == StoryAffected.story_id)
         .where(Story.coverage_final.is_(True)))
    df = pd.DataFrame(session.execute(q).all())
    if df.empty:
        return df, df
    sent = pd.DataFrame(session.execute(select(StorySentiment.story_id, StorySentiment.symbol, StorySentiment.sector,
                                               StorySentiment.day0_label, StorySentiment.day0_score)).all())
    df["event_type"] = df["event_type"].fillna("untyped")
    # A story first seen through a date-only news item: its real publish time that day is unknown, so day 0
    # is mapped as if it came out at the end of that IST day (no lookahead: a same-day move counts as pre-drift)
    mapped = [map_event_day(_end_of_ist_day(ts) if prec == TimePrecision.approximate.value else ts, cal)
              for ts, prec in zip(df["first_seen_at"], df["time_precision"], strict=True)]
    df["day0"] = [m.day0 if m else None for m in mapped]
    df["intraday"] = [m.intraday if m else None for m in mapped]
    fmap = {ts: map_event_day(ts, cal) for ts in df["first_filing_at"].dropna().unique()}
    df["filing_day0"] = [fmap[ts].day0 if pd.notna(ts) and fmap.get(ts) else None for ts in df["first_filing_at"]]
    df = df.dropna(subset=["day0"])

    stock = df[df["symbol"].isin(n5) & ((df["link_kind"] == "sector_exposed")
                                        | ((df["link_kind"] == "direct") & (df["relevance"] >= PHASE6_MIN_RELEVANCE)))].copy()
    stock["industry"] = stock["symbol"].map(n5)
    if not sent.empty:
        s_sym = sent.dropna(subset=["symbol"])[["story_id", "symbol", "day0_label", "day0_score"]]
        stock = stock.merge(s_sym, on=["story_id", "symbol"], how="left")
        s_sec = sent.dropna(subset=["sector"])[["story_id", "sector", "day0_label", "day0_score"]].rename(
            columns={"sector": "via_sector", "day0_label": "sec_label", "day0_score": "sec_score"})
        stock = stock.merge(s_sec, on=["story_id", "via_sector"], how="left")
        exposed = stock["link_kind"] == "sector_exposed"
        stock.loc[exposed, "day0_label"] = stock.loc[exposed, "sec_label"]
        stock.loc[exposed, "day0_score"] = stock.loc[exposed, "sec_score"]
        stock = stock.drop(columns=["sec_label", "sec_score"])
    sector = df[df["link_kind"] == "sector"].copy()
    if not sent.empty and not sector.empty:
        sector = sector.merge(sent.dropna(subset=["sector"])[["story_id", "sector", "day0_label", "day0_score"]],
                              on=["story_id", "sector"], how="left")
    sector["industry"] = sector["sector"]
    return stock.reset_index(drop=True), sector.reset_index(drop=True)


def flag_confounding(pairs: pd.DataFrame, cal: TradingCalendar) -> pd.Series:
    """True when the same stock has another non-routine story (not a scheduling
    notice, not mere sector exposure) whose day 0 is within +-2 trading days.
    Documents of one story never confound each other: they are one row."""
    pos = pairs["day0"].map(cal.index).to_numpy()
    out = np.zeros(len(pairs), dtype=bool)
    confounder = ~pairs["event_type"].isin(NON_CONFOUNDING).to_numpy()
    if "link_kind" in pairs:
        confounder &= (pairs["link_kind"] == "direct").to_numpy()
    for _, idx in pairs.groupby("symbol").indices.items():
        p = pos[idx]
        c = confounder[idx]
        for k, i in enumerate(idx):
            near = np.abs(p - p[k]) <= CONFOUND_WINDOW
            near[k] = False
            out[i] = bool((near & c).any())
    return pd.Series(out, index=pairs.index)


def _corp_action_flags(pairs: pd.DataFrame, cal: TradingCalendar) -> tuple[np.ndarray, np.ndarray]:
    """(window has an applied split/bonus/rights adjustment, window has an
    unadjustable action -> confounded)."""
    path = PROCESSED_DIR / "corp_action_factors.parquet"
    applied = np.zeros(len(pairs), dtype=bool)
    unadjusted = np.zeros(len(pairs), dtype=bool)
    if not path.exists():
        return applied, unadjusted
    f = pd.read_parquet(path).dropna(subset=["effective_date"])
    f["effective_date"] = pd.to_datetime(f["effective_date"]).dt.date
    f = f[f["effective_date"].map(cal.is_trading_day)]
    f["pos"] = f["effective_date"].map(cal.index)
    by_sym = {s: g for s, g in f.groupby("symbol")}
    t0s = pairs["day0"].map(cal.index).to_numpy()
    for i, (sym, t0) in enumerate(zip(pairs["symbol"], t0s, strict=True)):
        g = by_sym.get(sym)
        if g is None:
            continue
        inwin = g[(g["pos"] >= t0 + CORP_ACTION_WINDOW[0]) & (g["pos"] <= t0 + CORP_ACTION_WINDOW[1])]
        applied[i] = bool(inwin["status"].str.startswith("applied").any())
        unadjusted[i] = bool((inwin["status"] == "flag_confounded").any())
    return applied, unadjusted


def run_study(run_label: str = "phase3") -> StudyReport:
    rep = StudyReport()
    cal = TradingCalendar.from_parquet()
    with session_scope() as s:
        if run_label == "phase6":
            pairs, sector_pairs = load_story_pairs_phase6(s, cal)
        else:
            pairs, sector_pairs = load_story_pairs(s, cal), None
        members = defaultdict(list)
        for sym, ind in s.execute(select(Security.symbol, Security.industry).where(Security.in_nifty500.is_(True))):
            if ind:
                members[ind].append(sym)
    if pairs.empty:
        raise RuntimeError("no stories with closed coverage windows; run build-stories first")
    for col, default in (("link_kind", "direct"), ("relevance", 1.0), ("day0_label", None), ("day0_score", None),
                         ("time_precision", "exact"), ("media_lead_minutes", None), ("filing_day0", None)):
        if col not in pairs:
            pairs[col] = default
    md = load_market_data(symbols=set(pairs["symbol"]) | {m for v in members.values() for m in v})
    ew = equal_weight_series(md, members)
    pairs["confounded_story"] = flag_confounding(pairs, cal).to_numpy()
    ca_applied, ca_unadjusted = _corp_action_flags(pairs, cal)
    rep.pairs = len(pairs)

    stock_rows, stock_ar, sector_rows, sector_ar = [], [], [], []
    for i, p in enumerate(pairs.itertuples(index=False)):
        t0 = cal.index(p.day0)
        base = {"story_id": int(p.story_id), "event_type": p.event_type, "day0": p.day0, "intraday": bool(p.intraday),
                "coverage": p.coverage, "coverage_final": bool(p.coverage_final), "run_label": run_label,
                "sentiment": p.day0_label if isinstance(p.day0_label, str) else "unknown",
                "sentiment_score": p.day0_score, "time_precision": p.time_precision,
                "media_lead_minutes": p.media_lead_minutes}
        confounded = bool(p.confounded_story or ca_unadjusted[i])
        s_idx = md.sym_pos.get(p.symbol)
        if s_idx is None:
            rep.excluded["no_prices"] += 1
        else:
            res = market_model_event(md.ret[:, s_idx], md.mkt, t0, md.n_days)
            if isinstance(res, str):
                rep.excluded[res] += 1
            else:
                abn_v, abn_d = abnormal_volume_delivery(md, s_idx, t0)
                row = {**base, "symbol": p.symbol, "sector": None, "scope": "stock", "link_kind": p.link_kind,
                       "relevance": p.relevance, "benchmark": None, "ar0": res.ar0, "car_0_1": res.car_0_1,
                       "car_0_5": res.car_0_5, "car_0_20": res.car_0_20, "pre_drift": res.pre_drift,
                       "scar_0_1": res.scar_0_1, "abn_volume": abn_v, "abn_delivery": abn_d, "alpha": res.alpha,
                       "beta": res.beta, "resid_std": res.resid_std, "est_n": res.est_n,
                       "missing_days": res.missing_days, "circuit_proxy": bool(md.locked[t0:t0 + 2, s_idx].any()),
                       "confounded": confounded, "corp_action_window": bool(ca_applied[i]), "industry": p.industry,
                       "filing_car_0_1": None, "filing_pre_drift": None}
                # media-first stories: also measure from the filing's own day 0 (guideline 16)
                if p.coverage == "both_media_first" and p.filing_day0 is not None and cal.is_trading_day(p.filing_day0):
                    fres = market_model_event(md.ret[:, s_idx], md.mkt, cal.index(p.filing_day0), md.n_days)
                    if not isinstance(fres, str):
                        row["filing_car_0_1"], row["filing_pre_drift"] = fres.car_0_1, fres.pre_drift
                stock_rows.append(row)
                stock_ar.append(res.ar)
        if sector_pairs is not None:
            continue                       # Phase 6: the sector study runs on story-sector pairs below
        bench = sector_series(md, p.industry, t0, ew)
        if bench is None:
            rep.excluded["sector_no_benchmark"] += 1
            continue
        name, series = bench
        diff = market_model_event(series, md.mkt, t0, md.n_days, market_adjusted=True)
        mm = market_model_event(series, md.mkt, t0, md.n_days)
        if isinstance(diff, str):
            rep.excluded[f"sector_{diff}"] += 1
            continue
        sector_rows.append({**base, "symbol": None, "sector": p.industry, "scope": "sector", "link_kind": "direct",
                            "benchmark": name, "ar0": diff.ar0, "car_0_1": diff.car_0_1, "car_0_5": diff.car_0_5,
                            "car_0_20": diff.car_0_20, "pre_drift": diff.pre_drift, "scar_0_1": diff.scar_0_1,
                            "abn_volume": None, "abn_delivery": None, "alpha": None, "beta": None,
                            "resid_std": diff.resid_std, "est_n": diff.est_n, "missing_days": diff.missing_days,
                            "circuit_proxy": False, "confounded": confounded, "corp_action_window": False,
                            "car_0_1_mm": None if isinstance(mm, str) else mm.car_0_1,
                            "filer_symbol": p.symbol, "industry": p.industry})
        sector_ar.append(diff.ar)

    for sp in (sector_pairs.itertuples(index=False) if sector_pairs is not None else []):
        t0 = cal.index(sp.day0)
        bench = sector_series(md, sp.sector, t0, ew)
        if bench is None:
            rep.excluded["sector_no_benchmark"] += 1
            continue
        name, series = bench
        diff = market_model_event(series, md.mkt, t0, md.n_days, market_adjusted=True)
        mm = market_model_event(series, md.mkt, t0, md.n_days)
        if isinstance(diff, str):
            rep.excluded[f"sector_{diff}"] += 1
            continue
        sector_rows.append({"story_id": int(sp.story_id), "event_type": sp.event_type, "day0": sp.day0,
                            "intraday": bool(sp.intraday), "coverage": sp.coverage, "coverage_final": True,
                            "run_label": run_label, "symbol": None, "sector": sp.sector, "scope": "sector",
                            "link_kind": "direct", "relevance": sp.relevance, "benchmark": name,
                            "sentiment": sp.day0_label if isinstance(getattr(sp, "day0_label", None), str) else "unknown",
                            "ar0": diff.ar0, "car_0_1": diff.car_0_1, "car_0_5": diff.car_0_5, "car_0_20": diff.car_0_20,
                            "pre_drift": diff.pre_drift, "scar_0_1": diff.scar_0_1, "abn_volume": None,
                            "abn_delivery": None, "alpha": None, "beta": None, "resid_std": diff.resid_std,
                            "est_n": diff.est_n, "missing_days": diff.missing_days, "circuit_proxy": False,
                            "confounded": False, "corp_action_window": False,
                            "car_0_1_mm": None if isinstance(mm, str) else mm.car_0_1, "industry": sp.sector})
        sector_ar.append(diff.ar)

    stock = pd.DataFrame(stock_rows)
    sector = pd.DataFrame(sector_rows)
    rep.stock_rows, rep.sector_rows = len(stock), len(sector)
    rep.confounded = int(stock["confounded"].sum()) if not stock.empty else 0
    _persist(run_label, stock, sector, np.array(stock_ar), np.array(sector_ar))
    return rep


_DB_COLS = [c.name for c in ReactionReturn.__table__.columns if c.name not in ("id", "created_at", "updated_at")]


def _persist(run_label: str, stock: pd.DataFrame, sector: pd.DataFrame, stock_ar: np.ndarray,
             sector_ar: np.ndarray) -> None:
    out = STUDY_DIR / run_label
    out.mkdir(parents=True, exist_ok=True)
    day_cols = [f"d{d}" for d in WINDOW]
    for name, df, ar in (("stock", stock, stock_ar), ("sector", sector, sector_ar)):
        if df.empty:
            continue
        df.to_parquet(out / f"reaction_{name}.parquet", index=False)
        ar_df = pd.DataFrame(ar, columns=day_cols)
        ar_df.insert(0, "story_id", df["story_id"].to_numpy())
        ar_df.to_parquet(out / f"ar_daily_{name}.parquet", index=False)

    with session_scope() as s:
        s.execute(delete(ReactionReturn).where(ReactionReturn.run_label == run_label))
        for df in (stock, sector):
            if df.empty:
                continue
            recs = df[[c for c in _DB_COLS if c in df.columns]].replace({np.nan: None}).to_dict("records")
            for i in range(0, len(recs), 2000):
                s.execute(insert(ReactionReturn), recs[i:i + 2000])


# -- aggregates + report ----------------------------------------------------------------
def _read_rows(out, name: str) -> tuple[pd.DataFrame, np.ndarray]:
    path = out / f"reaction_{name}.parquet"
    if not path.exists():
        return pd.DataFrame(columns=["event_type", "confounded", "benchmark", "day0"]), np.zeros((0, len(WINDOW)))
    df = pd.read_parquet(path)
    return df, pd.read_parquet(out / f"ar_daily_{name}.parquet").drop(columns="story_id").to_numpy()


def build_aggregates(run_label: str = "phase3") -> dict[str, pd.DataFrame]:
    out = STUDY_DIR / run_label
    stock, stock_ar = _read_rows(out, "stock")
    sector, sector_ar = _read_rows(out, "sector")

    # Several same-industry filings on one day share one sector-day observation.
    keep = ~sector.duplicated(subset=["benchmark", "day0", "event_type"])
    sector_u, sector_ar_u = sector[keep].reset_index(drop=True), sector_ar[keep.to_numpy()]
    mask = (stock["link_kind"] == "direct").to_numpy() if "link_kind" in stock else np.ones(len(stock), dtype=bool)
    direct, direct_ar = stock[mask].reset_index(drop=True), stock_ar[mask]

    tables = {
        "stock_by_type": aggregate(direct, ["event_type"]),
        "stock_by_type_intraday": aggregate(direct, ["event_type", "intraday"], metrics=["car_0_1", "car_0_5"]),
        "stock_by_coverage": aggregate(direct, ["coverage"], metrics=["car_0_1", "car_0_5", "pre_drift"]),
        "stock_pooled": aggregate(direct.assign(pooled="all"), ["pooled"]),
        "sector_by_type": aggregate(sector_u, ["event_type"], metrics=["car_0_1", "car_0_5", "car_0_20", "pre_drift"]),
    }
    curves = {
        "stock": car_curves(direct, direct_ar, ["event_type"], WINDOW),
        "sector": car_curves(sector_u, sector_ar_u, ["event_type"], WINDOW),
    }
    if run_label == "phase6" and not direct.empty:
        media_first = direct[direct["coverage"] == "both_media_first"].assign(pooled="both_media_first")
        tables.update({
            "stock_by_type_sentiment": aggregate(direct, ["event_type", "sentiment"], metrics=["car_0_1", "car_0_5"]),
            "stock_by_type_coverage": aggregate(direct, ["event_type", "coverage"],
                                                metrics=["car_0_1", "car_0_5", "pre_drift"]),
            "stock_by_link_kind": aggregate(stock, ["link_kind"], metrics=["car_0_1", "car_0_5"]),
            "media_only_by_precision": aggregate(direct[direct["coverage"] == "media_only"], ["time_precision"],
                                                 metrics=["car_0_1", "pre_drift"]),
            "media_first_filing_day": aggregate(media_first, ["pooled"],
                                                metrics=["pre_drift", "car_0_1", "filing_pre_drift", "filing_car_0_1"]),
            "sector_by_type_sentiment": aggregate(sector_u, ["event_type", "sentiment"], metrics=["car_0_1", "car_0_5"]),
        })
        curves["stock_by_coverage"] = car_curves(direct, direct_ar, ["coverage"], WINDOW)
    agg = pd.concat([t.assign(table=k) for k, t in tables.items()], ignore_index=True)
    agg.to_parquet(out / "event_study_aggregates.parquet", index=False)
    pd.concat([c.assign(scope=k) for k, c in curves.items()], ignore_index=True).to_parquet(
        out / "car_curves.parquet", index=False)
    return {**tables, **{f"curve_{k}": v for k, v in curves.items()}}


def _pct(x: float) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x * 100:+.2f}%"


def _ci(lo: float, hi: float) -> str:
    return "n/a" if not (np.isfinite(lo) and np.isfinite(hi)) else f"[{lo * 100:+.2f}, {hi * 100:+.2f}]"


def write_report(run_label: str, tables: dict[str, pd.DataFrame], rep_counts: dict) -> str:
    t = tables["stock_by_type"]
    lines = [f"# Event study ({run_label}): NSE filings, Nifty 500 universe", "",
             f"Generated {now_utc():%Y-%m-%d %H:%M} UTC. Unit: story-company pair (stock scope), "
             "story-sector pair (sector scope). Market model vs Nifty 500, estimation window [-250, -30]. "
             "Log returns on split/bonus/rights-adjusted closes. Confounded pairs (another non-routine story "
             "for the same stock within +-2 sessions, or an unadjustable corporate action in [-5, +20]) are "
             "excluded from the statistics; `n incl.` shows the count with them. "
             "95% CIs are bootstrap intervals for the mean (2,000 resamples, seed 20240101).", "",
             "Coverage is an ex-post label. In this run every story is a filing, so coverage is "
             "`filing_only` throughout; the filings-vs-media split arrives with story fusion (Phase 6).", "",
             f"Pairs studied: {rep_counts.get('pairs', 'n/a'):,}; excluded: "
             + (", ".join(f"{k} {v:,}" for k, v in sorted(rep_counts.get('excluded', {}).items())) or "none") + ".", "",
             "## Stock scope: CAR[0,+1] by event type", "",
             "| Event type | n | n incl. | Mean | 95% CI | Median | % positive | CAR[0,+5] mean (n) | "
             "CAR[0,+20] mean (n) | Pre-drift [-5,-1] (n) | Abn. volume (n) | Abn. delivery pp (n) |",
             "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    piv = {m: t[t["metric"] == m].set_index("event_type") for m in t["metric"].unique()}
    order = piv["car_0_1"].sort_values("n", ascending=False).index
    for et in order:
        a = piv["car_0_1"].loc[et]

        def cell(metric: str, pct: bool = True, et: str = et) -> str:
            r = piv[metric].loc[et]
            if r["n"] == 0:
                return "n/a (0)"
            val = _pct(r["mean"]) if pct else f"{r['mean']:+.3f}"
            return f"{val} ({int(r['n']):,})"

        lines.append(f"| {et} | {int(a['n']):,} | {int(a['n_incl_confounded']):,} | {_pct(a['mean'])} | "
                     f"{_ci(a['ci_lo'], a['ci_hi'])} | {_pct(a['median'])} | "
                     f"{a['pct_positive'] * 100:.0f}% | {cell('car_0_5')} | {cell('car_0_20')} | "
                     f"{cell('pre_drift')} | {cell('abn_volume', pct=False)} | "
                     f"{cell('abn_delivery', pct=False)} |")
    lines += ["", "Abnormal volume = log(volume on day 0 / mean estimation-window volume). "
              "Abnormal delivery = day-0 delivery % minus the estimation-window mean, in percentage points.", ""]

    ti = tables["stock_by_type_intraday"]
    ti = ti[ti["metric"] == "car_0_1"]
    lines += ["## Stock scope: CAR[0,+1] by event type and timing", "",
              "| Event type | Intraday (09:15-15:30) mean, 95% CI (n) | Outside market hours mean, 95% CI (n) |",
              "|---|---|---|"]
    for et in order:
        cells = []
        for flag in (True, False):
            r = ti[(ti["event_type"] == et) & (ti["intraday"] == flag)]
            cells.append("n/a (0)" if r.empty or r.iloc[0]["n"] == 0 else
                         f"{_pct(r.iloc[0]['mean'])}, {_ci(r.iloc[0]['ci_lo'], r.iloc[0]['ci_hi'])} ({int(r.iloc[0]['n']):,})")
        lines.append(f"| {et} | {cells[0]} | {cells[1]} |")

    ts = tables["sector_by_type"]
    ts = ts[ts["metric"] == "car_0_1"].sort_values("n", ascending=False)
    lines += ["", "## Sector scope: sectoral index minus Nifty 500, CAR[0,+1]", "",
              "Each (sector benchmark, day 0, event type) counted once. Industries without a sectoral "
              "index use an equal-weighted portfolio of their Nifty 500 members (EW). "
              "These are filings by single companies; macro and regulatory stories arrive in Phase 6.", "",
              "| Event type | n | Mean | 95% CI | % positive |", "|---|---:|---:|---|---:|"]
    for r in ts.itertuples():
        lines.append(f"| {r.event_type} | {r.n:,} | {_pct(r.mean)} | {_ci(r.ci_lo, r.ci_hi)} | "
                     f"{(r.pct_positive * 100 if np.isfinite(r.pct_positive) else float('nan')):.0f}% |")

    cs = tables["curve_stock"]
    days_show = [-5, -1, 0, 1, 2, 5, 10, 20]
    lines += ["", "## Stock scope: mean CAR[-5, t] curve (selected days), 95% band", "",
              "| Event type | n | " + " | ".join(f"t={d}" for d in days_show) + " |",
              "|---|---:|" + "---|" * len(days_show)]
    for et in order:
        c = cs[cs["event_type"] == et].set_index("day")
        if c.empty:
            continue
        lines.append(f"| {et} | {int(c['n'].iloc[0]):,} | " + " | ".join(
            f"{_pct(c.loc[d, 'car'])} {_ci(c.loc[d, 'ci_lo'], c.loc[d, 'ci_hi'])}" for d in days_show) + " |")
    lines += ["", f"Groupings tested: {len(order)} event types x 2 timing splits + sector scope. "
              "With this many comparisons some intervals will exclude zero by chance; read them as "
              "descriptive evidence, not as significance tests.", ""]
    text = "\n".join(lines)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"{run_label}_study.md").write_text(text, encoding="utf-8")
    return text


def _cell(t: pd.DataFrame, metric: str, **keys) -> str:
    r = t[t["metric"] == metric]
    for k, v in keys.items():
        r = r[r[k] == v]
    if r.empty or int(r.iloc[0]["n"]) == 0:
        return "n/a (0)"
    r = r.iloc[0]
    return f"{_pct(r['mean'])} {_ci(r['ci_lo'], r['ci_hi'])} (n={int(r['n']):,})"


def write_phase6_report(tables: dict[str, pd.DataFrame], rep_counts: dict, coverage_counts: dict) -> str:
    """Story-level study with the filings-vs-media comparison (spec 6.8)."""
    t = tables["stock_by_type"]
    order = (t[t["metric"] == "car_0_1"].sort_values("n", ascending=False)["event_type"].tolist())
    cov_names = ["filing_only", "both_filing_first", "both_media_first", "media_only"]
    lines = ["# Event study (phase6): fused stories, filings and media", "",
             f"Generated {now_utc():%Y-%m-%d %H:%M} UTC. Unit: story-company pair (one row per story and company, "
             "however many documents the story has). Direct mentions with relevance >= 0.5; sector-exposed stocks "
             "are reported separately. Only stories whose 48 h coverage window has closed. Market model vs "
             "Nifty 500 over [-250, -30]; confounded pairs excluded (`n incl.` in the Phase 3 report shows "
             "counts with them). 95% bootstrap CIs (2,000 resamples).", "",
             "**Coverage is an ex-post label**: it is known only after the 48 h window closes, so these tables "
             "describe history; the live system cannot know a story's coverage when an alert fires.", "",
             "Stories by coverage (all, before the Nifty 500 / relevance filters): "
             + ", ".join(f"{k} {v:,}" for k, v in sorted(coverage_counts.items())) + ".", "",
             f"Pairs studied: {rep_counts.get('pairs', 0):,}; excluded: "
             + (", ".join(f"{k} {v:,}" for k, v in sorted(rep_counts.get("excluded", {}).items())) or "none") + ".", "",
             "## Filings vs media: CAR[0,+1] by event type and coverage", "",
             "| Event type | " + " | ".join(cov_names) + " |", "|---|" + "---|" * len(cov_names)]
    tc = tables.get("stock_by_type_coverage", pd.DataFrame(columns=["metric"]))
    for et in order:
        lines.append(f"| {et} | " + " | ".join(_cell(tc, "car_0_1", event_type=et, coverage=c) for c in cov_names) + " |")
    pooled = tables["stock_by_coverage"]
    lines += ["| **pooled** | " + " | ".join(_cell(pooled, "car_0_1", coverage=c) for c in cov_names) + " |", ""]

    mf = tables.get("media_first_filing_day", pd.DataFrame(columns=["metric"]))
    lead = rep_counts.get("median_media_lead_minutes")
    lines += ["## Did the market move before the disclosure? (both_media_first)", "",
              "For stories where media came first, the reaction is measured from the story's day 0 (first article) "
              "and from the filing's own day 0. A pre-filing drift that is clearly non-zero, next to a small "
              "filing-day CAR, means prices moved on the news before the official disclosure.", "",
              f"Median media lead: {lead:,.0f} minutes." if lead is not None else "Median media lead: n/a.", "",
              "| Measured from | Pre-drift [-5,-1] | CAR[0,+1] |", "|---|---|---|",
              f"| story day 0 (first article) | {_cell(mf, 'pre_drift')} | {_cell(mf, 'car_0_1')} |",
              f"| filing day 0 | {_cell(mf, 'filing_pre_drift')} | {_cell(mf, 'filing_car_0_1')} |", ""]

    ts = tables.get("stock_by_type_sentiment", pd.DataFrame(columns=["metric"]))
    lines += ["## CAR[0,+1] by event type and day-0 sentiment", "",
              "Day-0 sentiment uses only documents seen before the reaction starts (see stories.py). "
              "Until the trained sentiment model is installed this is the uncalibrated lexicon fallback.", "",
              "| Event type | positive | neutral | negative |", "|---|---|---|---|"]
    for et in order:
        lines.append(f"| {et} | " + " | ".join(_cell(ts, "car_0_1", event_type=et, sentiment=x)
                                              for x in ("positive", "neutral", "negative")) + " |")
    lk = tables.get("stock_by_link_kind", pd.DataFrame(columns=["metric"]))
    mp = tables.get("media_only_by_precision", pd.DataFrame(columns=["metric"]))
    lines += ["", "## Direct mentions vs sector exposure", "",
              "| Link | CAR[0,+1] | CAR[0,+5] |", "|---|---|---|",
              f"| direct | {_cell(lk, 'car_0_1', link_kind='direct')} | {_cell(lk, 'car_0_5', link_kind='direct')} |",
              f"| sector_exposed | {_cell(lk, 'car_0_1', link_kind='sector_exposed')} | "
              f"{_cell(lk, 'car_0_5', link_kind='sector_exposed')} |", "",
              "## media_only stories by timestamp precision", "",
              "GDELT `seendate` is an upper bound on publish time, so approximate-time stories are reported apart.", "",
              "| Time precision | CAR[0,+1] | Pre-drift |", "|---|---|---|",
              f"| exact (RSS pubDate) | {_cell(mp, 'car_0_1', time_precision='exact')} | "
              f"{_cell(mp, 'pre_drift', time_precision='exact')} |",
              f"| approximate | {_cell(mp, 'car_0_1', time_precision='approximate')} | "
              f"{_cell(mp, 'pre_drift', time_precision='approximate')} |", ""]
    sec = tables.get("sector_by_type_sentiment", pd.DataFrame(columns=["metric"]))
    st = tables["sector_by_type"]
    lines += ["## Sector scope: macro and regulatory stories (sectoral index minus Nifty 500)", "",
              "Macro events hit several sectors on the same day; read these as a cross-section of that day, not "
              "as independent observations.", "",
              "| Event type | All | positive | negative |", "|---|---|---|---|"]
    for et in st[st["metric"] == "car_0_1"]["event_type"].tolist():
        lines.append(f"| {et} | {_cell(st, 'car_0_1', event_type=et)} | "
                     f"{_cell(sec, 'car_0_1', event_type=et, sentiment='positive')} | "
                     f"{_cell(sec, 'car_0_1', event_type=et, sentiment='negative')} |")
    p3 = rep_counts.get("phase3_by_type")
    if p3 is not None:
        lines += ["", "## Phase 3 (filing = story) vs Phase 6 (fused stories): CAR[0,+1]", "",
                  "| Event type | Phase 3 | Phase 6 |", "|---|---|---|"]
        for et in order:
            lines.append(f"| {et} | {_cell(p3, 'car_0_1', event_type=et)} | {_cell(t, 'car_0_1', event_type=et)} |")
    lines += ["", f"Groupings tested: {len(order)} event types x 4 coverage groups x 3 sentiment labels, plus link "
              "kind, timestamp precision and sector scope. With this many comparisons some intervals will exclude "
              "zero by chance; they are descriptive evidence, not significance tests.", ""]
    text = "\n".join(lines)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "phase6_study.md").write_text(text, encoding="utf-8")
    return text
