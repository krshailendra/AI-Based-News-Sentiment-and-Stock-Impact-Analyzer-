"""News pulse: the dashboard's home feed and market overview.

Everything here is read from stored data: stories, their documents, story-level
sentiment, impact-model predictions and end-of-day prices. Price fields are
"as of" the last bhavcopy session, never live quotes, and the response says so.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from collections import Counter, defaultdict

import duckdb
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import PROCESSED_DIR
from app.models import (
    Alert,
    Document,
    Event,
    ImpactPrediction,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
)
from app.schemas.api import (
    FeedChip,
    FeedItem,
    HeadlineTick,
    ImpactPick,
    IndexTick,
    MarketOverview,
    MoverOut,
    SectorHeat,
    SentimentPulse,
)
from app.timeutil import now_utc

TAPE_INDICES = ["Nifty 50", "Nifty 500", "Nifty Bank", "Nifty IT", "Nifty Financial Services", "Nifty Auto",
                "Nifty Pharma", "Nifty FMCG", "Nifty Metal", "Nifty Energy", "Nifty Midcap 50", "Nifty Smallcap 250"]
SPARK_SESSIONS = 20
CHIPS_PER_STORY = 5
CACHE_SECONDS = 120

_lock = threading.Lock()
_snap: dict = {"key": None, "at": 0.0, "data": None}


# -- prices (end of day) ---------------------------------------------------------------------
def _glob(name: str) -> str:
    return (PROCESSED_DIR / name).as_posix() + "/**/*.parquet"


def price_snapshot() -> dict:
    """{as_of, stocks: {symbol: (close, chg, spark)}, indices: {name: (close, chg, spark)}} from the
    last SPARK_SESSIONS sessions. Cached until the price files change."""
    roots = [PROCESSED_DIR / "prices_adj", PROCESSED_DIR / "index_levels"]
    key = tuple(max((p.stat().st_mtime for p in r.rglob("*.parquet")), default=0) for r in roots if r.exists())
    with _lock:
        if _snap["key"] == key and _snap["data"] is not None:
            return _snap["data"]
    out: dict = {"as_of": None, "stocks": {}, "indices": {}}
    con = duckdb.connect(database=":memory:")
    if roots[0].exists():
        df = con.execute(f"""
            WITH p AS (SELECT symbol, CAST(date AS DATE) AS d, close,
                              row_number() OVER (PARTITION BY symbol, date ORDER BY (series = 'EQ') DESC) AS k
                       FROM read_parquet('{_glob('prices_adj')}', hive_partitioning=true)
                       WHERE date >= current_date - INTERVAL 60 DAY AND close IS NOT NULL),
                 r AS (SELECT symbol, d, close, row_number() OVER (PARTITION BY symbol ORDER BY d DESC) AS rn
                       FROM p WHERE k = 1)
            SELECT symbol, d, close, rn FROM r WHERE rn <= {SPARK_SESSIONS} ORDER BY symbol, d""").df()
        last_day = df["d"].max() if not df.empty else None
        out["as_of"] = last_day
        for sym, g in df.groupby("symbol", sort=False):
            closes = [float(x) for x in g["close"]]
            if g["d"].iloc[-1] != last_day or len(closes) < 2:
                continue        # not traded on the last session: no day change to show
            out["stocks"][sym] = (closes[-1], closes[-1] / closes[-2] - 1, closes)
    if roots[1].exists():
        names = ", ".join("'" + n.replace("'", "''") + "'" for n in TAPE_INDICES)
        df = con.execute(f"""
            WITH r AS (SELECT index_name, CAST(date AS DATE) AS d, close,
                              row_number() OVER (PARTITION BY index_name ORDER BY date DESC) AS rn
                       FROM read_parquet('{_glob('index_levels')}', hive_partitioning=true)
                       WHERE index_name IN ({names}) AND date >= current_date - INTERVAL 60 DAY)
            SELECT index_name, d, close FROM r WHERE rn <= {SPARK_SESSIONS} ORDER BY index_name, d""").df()
        for name, g in df.groupby("index_name", sort=False):
            closes = [float(x) for x in g["close"]]
            if len(closes) >= 2:
                out["indices"][name] = (closes[-1], closes[-1] / closes[-2] - 1, closes)
        if out["as_of"] is None and not df.empty:
            out["as_of"] = df["d"].max()
    with _lock:
        _snap.update(key=key, data=out)
    return out


# -- story helpers -----------------------------------------------------------------------------
def _headline_docs(s: Session, story_ids: list[int]) -> dict[int, Document]:
    """The document that carries the story's primary event, else its earliest document."""
    if not story_ids:
        return {}
    docs = s.execute(select(StoryDocument.story_id, Document).join(Document, Document.id == StoryDocument.document_id)
                     .where(StoryDocument.story_id.in_(story_ids)).order_by(Document.published_at)).all()
    primary = dict(s.execute(select(Story.id, Story.primary_event_type).where(Story.id.in_(story_ids))).all())
    carriers = {(sid, did) for sid, did, et in s.execute(
        select(Event.story_id, Event.document_id, Event.event_type).where(Event.story_id.in_(story_ids)))
        if et == primary.get(sid)}
    out: dict[int, Document] = {}
    for sid, d in docs:
        if (sid, d.id) in carriers and sid not in out:
            out[sid] = d
    for sid, d in docs:
        out.setdefault(sid, d)
    return out


def _latest_impact(s: Session, story_ids: list[int]) -> dict[tuple[int, str], ImpactPrediction]:
    out: dict[tuple[int, str], ImpactPrediction] = {}
    if not story_ids:
        return out
    for p in s.scalars(select(ImpactPrediction).where(ImpactPrediction.story_id.in_(story_ids))
                       .order_by(ImpactPrediction.predicted_at)):
        out[(p.story_id, p.symbol)] = p          # later predictions overwrite earlier ones
    return out


def _story_label(scores: list[float]) -> str | None:
    if not scores:
        return None
    m = sum(scores) / len(scores)
    return "positive" if m > 0.15 else "negative" if m < -0.15 else "neutral"


def _story_filter(q, s: Session, *, text: str | None, event_type: str | None, source: str | None,  # noqa: ANN001
                  sentiment: str | None, since: dt.datetime | None, symbol: str | None, sector: str | None,
                  include_untyped: bool):
    q = q.where((Story.primary_event_type.is_(None)) | (Story.primary_event_type != "routine"))
    if not include_untyped:
        q = q.where(Story.primary_event_type.is_not(None))
    if event_type:
        q = q.where(Story.primary_event_type == event_type)
    if source:
        q = q.where(Story.first_source == source)
    if since:
        q = q.where(Story.first_seen_at >= since)
    if symbol:
        q = q.where(Story.id.in_(select(StoryAffected.story_id).where(StoryAffected.symbol == symbol,
                                                                      StoryAffected.link_kind == "direct")))
    if sector:
        q = q.where(Story.id.in_(
            select(StoryAffected.story_id).join(Security, Security.symbol == StoryAffected.symbol)
            .where(Security.industry == sector, StoryAffected.link_kind == "direct")
            .union(select(StoryAffected.story_id).where(StoryAffected.sector == sector))))
    if sentiment:
        q = q.where(Story.id.in_(select(StorySentiment.story_id).where(StorySentiment.latest_label == sentiment)))
    if text:
        like = f"%{text.strip()}%"
        sym = text.strip().upper()
        q = q.where(Story.id.in_(
            select(StoryDocument.story_id).join(Document, Document.id == StoryDocument.document_id)
            .where(Document.title.ilike(like))
            .union(select(StoryAffected.story_id).where(StoryAffected.symbol == sym))))
    return q


def feed(s: Session, *, text: str | None = None, event_type: str | None = None, source: str | None = None,
         sentiment: str | None = None, hours: int | None = None, symbol: str | None = None,
         sector: str | None = None, sort: str = "latest", include_untyped: bool = True,
         limit: int = 20, offset: int = 0) -> tuple[list[FeedItem], int]:
    since = now_utc() - dt.timedelta(hours=hours) if hours else None
    base = _story_filter(select(Story.id), s, text=text, event_type=event_type, source=source, sentiment=sentiment,
                         since=since, symbol=symbol, sector=sector, include_untyped=include_untyped)
    total = s.scalar(select(func.count()).select_from(base.subquery()))
    if sort == "impact":
        top = (select(ImpactPrediction.story_id, func.max(ImpactPrediction.p_large).label("p"))
               .group_by(ImpactPrediction.story_id).subquery())
        q = (select(Story).join(top, top.c.story_id == Story.id).where(Story.id.in_(base))
             .order_by(top.c.p.desc(), Story.first_seen_at.desc()))
        total = s.scalar(select(func.count()).select_from(
            select(Story.id).join(top, top.c.story_id == Story.id).where(Story.id.in_(base)).subquery()))
    else:
        q = select(Story).where(Story.id.in_(base)).order_by(Story.first_seen_at.desc(), Story.id.desc())
    stories = s.scalars(q.limit(limit).offset(offset)).all()
    return build_items(s, stories), total


def build_items(s: Session, stories: list[Story]) -> list[FeedItem]:
    ids = [st.id for st in stories]
    if not ids:
        return []
    heads = _headline_docs(s, ids)
    counts = defaultdict(Counter)
    for sid, grp in s.execute(select(StoryDocument.story_id, Document.source_group)
                              .join(Document, Document.id == StoryDocument.document_id)
                              .where(StoryDocument.story_id.in_(ids))):
        counts[sid][grp] += 1
    affected = defaultdict(list)
    for a in s.scalars(select(StoryAffected).where(StoryAffected.story_id.in_(ids))
                       .order_by(StoryAffected.relevance.desc())):
        affected[a.story_id].append(a)
    sents = {(x.story_id, x.symbol): x for x in s.scalars(
        select(StorySentiment).where(StorySentiment.story_id.in_(ids), StorySentiment.symbol.is_not(None)))}
    sec_sents = {(x.story_id, x.sector): x for x in s.scalars(
        select(StorySentiment).where(StorySentiment.story_id.in_(ids), StorySentiment.sector.is_not(None)))}
    impact = _latest_impact(s, ids)
    alerts = {(a.story_id, a.symbol): a.id for a in s.scalars(select(Alert).where(Alert.story_id.in_(ids)))}
    syms = {a.symbol for lst in affected.values() for a in lst if a.symbol and a.link_kind == "direct"}
    meta = {sym: (name, ind) for sym, name, ind in s.execute(
        select(Security.symbol, Security.name, Security.industry).where(Security.symbol.in_(syms or {""})))}
    nifty = dict(s.execute(select(Security.symbol, Security.in_nifty500).where(Security.symbol.in_(syms or {""}))).all())
    snap = price_snapshot()
    out = []
    for st in stories:
        d = heads.get(st.id)
        direct = [a for a in affected[st.id] if a.link_kind == "direct" and a.symbol]
        chips = []
        scores = []
        for a in direct:
            se = sents.get((st.id, a.symbol))
            if se and se.latest_score is not None:
                scores.append(se.latest_score)
            if len(chips) >= CHIPS_PER_STORY:
                continue
            px = snap["stocks"].get(a.symbol)
            ip = impact.get((st.id, a.symbol))
            chips.append(FeedChip(symbol=a.symbol, name=meta.get(a.symbol, (None, None))[0],
                                  industry=meta.get(a.symbol, (None, None))[1], relevance=a.relevance,
                                  sentiment=se.latest_label if se else None,
                                  sentiment_score=se.latest_score if se else None,
                                  p_large=ip.p_large if ip else None, p_up=ip.p_up if ip else None,
                                  last_close=px[0] if px else None, change_1d=px[1] if px else None,
                                  spark=px[2] if px else [], alert_id=alerts.get((st.id, a.symbol))))
        sectors = sorted({a.sector for a in affected[st.id] if a.link_kind == "sector" and a.sector})
        sector_scores = [x.latest_score for (sid, _), x in sec_sents.items() if sid == st.id and x.latest_score is not None]
        all_scores = scores or sector_scores
        p = [c.p_large for c in chips if c.p_large is not None]
        note = None
        if not p:
            if st.primary_event_type in ("routine", "board_meeting_notice"):
                note = "routine disclosure: not scored"
            elif not direct:
                note = "sector or regulator story: no single stock to score"
            elif not any(nifty.get(a.symbol) for a in direct):
                note = "company outside the Nifty 500, the impact model's training universe: not scored"
            else:
                note = "not scored yet"
        out.append(FeedItem(
            story_id=st.id, first_seen_at=st.first_seen_at, time_precision=st.time_precision,
            event_type=st.primary_event_type,
            coverage=st.coverage, coverage_final=st.coverage_final, first_source=st.first_source,
            headline=d.title if d else "(no headline)", snippet=d.snippet if d else None, url=d.url if d else None,
            attachment_url=d.attachment_url if d else None, source=d.source if d else None,
            category=d.category if d else None,
            n_filings=counts[st.id].get("filing", 0), n_media=counts[st.id].get("media", 0),
            n_regulator=counts[st.id].get("regulator", 0),
            sentiment=_story_label(all_scores),
            sentiment_score=round(sum(all_scores) / len(all_scores), 4) if all_scores else None,
            sentiment_n=len(all_scores), impact=max(p) if p else None, impact_note=note, chips=chips,
            more_companies=max(0, len(direct) - len(chips)), sectors=sectors,
            sector_exposed=sum(1 for a in affected[st.id] if a.link_kind == "sector_exposed")))
    return out


# -- overview ------------------------------------------------------------------------------------
_ov_cache: dict = {}


def overview(s: Session, days: int = 7) -> MarketOverview:
    hit = _ov_cache.get(days)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    snap = price_snapshot()
    since = now_utc() - dt.timedelta(days=days)
    n500 = {sym: (name, ind) for sym, name, ind in s.execute(
        select(Security.symbol, Security.name, Security.industry).where(Security.in_nifty500.is_(True)))}

    indices = [IndexTick(name=n, close=v[0], change_1d=v[1], spark=v[2])
               for n in TAPE_INDICES if (v := snap["indices"].get(n))]
    moves = [(sym, *snap["stocks"][sym]) for sym in n500 if sym in snap["stocks"]]
    moves.sort(key=lambda x: x[2])

    def mover(x) -> MoverOut:  # noqa: ANN001
        return MoverOut(symbol=x[0], name=n500[x[0]][0], industry=n500[x[0]][1], last_close=x[1], change_1d=x[2],
                        spark=x[3])

    adv = sum(1 for x in moves if x[2] > 0.0005)
    dec = sum(1 for x in moves if x[2] < -0.0005)

    story_rows = s.execute(select(Story.id, Story.first_source, Story.primary_event_type, Story.coverage)
                           .where(Story.first_seen_at >= since)).all()
    window_ids = [r[0] for r in story_rows]
    window = select(Story.id).where(Story.first_seen_at >= since)
    by_source = Counter(r[1] for r in story_rows)
    by_type = Counter(r[2] or "untyped" for r in story_rows)
    by_cov = Counter(r[3] or "pending" for r in story_rows)

    labels = Counter()
    score_sum, score_n = 0.0, 0
    sym_scores = defaultdict(list)
    for sym, lab, sc in s.execute(select(StorySentiment.symbol, StorySentiment.latest_label, StorySentiment.latest_score)
                                  .where(StorySentiment.story_id.in_(window), StorySentiment.symbol.is_not(None))):
        if lab:
            labels[lab] += 1
        if sc is not None:
            score_sum += sc
            score_n += 1
            sym_scores[sym].append(sc)

    links = s.execute(select(StoryAffected.symbol, StoryAffected.story_id, StoryAffected.relevance)
                      .where(StoryAffected.story_id.in_(window), StoryAffected.link_kind == "direct",
                             StoryAffected.symbol.is_not(None))).all()
    per_sym = defaultdict(lambda: [0, 0.0])
    for sym, _sid, rel in links:
        per_sym[sym][0] += 1
        per_sym[sym][1] += rel
    names = {sym: (name, ind) for sym, name, ind in s.execute(
        select(Security.symbol, Security.name, Security.industry).where(Security.symbol.in_(set(per_sym) or {""})))}
    most = sorted(per_sym.items(), key=lambda kv: (-kv[1][1], -kv[1][0]))[:10]
    most_affected = []
    for sym, (n, rel) in most:
        px = snap["stocks"].get(sym)
        sc = sym_scores.get(sym, [])
        most_affected.append(MoverOut(symbol=sym, name=names.get(sym, (None, None))[0],
                                      industry=names.get(sym, (None, None))[1],
                                      last_close=px[0] if px else None, change_1d=px[1] if px else None,
                                      spark=px[2] if px else [], stories=n, relevance_sum=round(rel, 2),
                                      sentiment_score=round(sum(sc) / len(sc), 3) if sc else None,
                                      sentiment_n=len(sc)))

    heat = defaultdict(lambda: {"stories": set(), "scores": [], "moves": []})
    for sym, sid, _rel in links:
        ind = names.get(sym, (None, None))[1]
        if ind:
            heat[ind]["stories"].add(sid)
    for sym, sc in sym_scores.items():
        ind = names.get(sym, (None, None))[1]
        if ind in heat:
            heat[ind]["scores"].extend(sc)
    for sym, (_name, ind) in n500.items():
        if ind in heat and sym in snap["stocks"]:
            heat[ind]["moves"].append(snap["stocks"][sym][1])
    sector_heat = sorted(
        (SectorHeat(sector=k, stories=len(v["stories"]),
                    sentiment_score=round(sum(v["scores"]) / len(v["scores"]), 3) if v["scores"] else None,
                    sentiment_n=len(v["scores"]),
                    change_1d=round(sum(v["moves"]) / len(v["moves"]), 5) if v["moves"] else None,
                    n_stocks=len(v["moves"]))
         for k, v in heat.items()), key=lambda h: -h.stories)[:18]

    picks = s.execute(select(ImpactPrediction.story_id, ImpactPrediction.symbol, ImpactPrediction.p_large,
                             ImpactPrediction.p_up)
                      .where(ImpactPrediction.story_id.in_(window))
                      .order_by(ImpactPrediction.p_large.desc()).limit(8)).all()
    heads = _headline_docs(s, list({p[0] for p in picks}))
    types = dict(s.execute(select(Story.id, Story.primary_event_type)
                           .where(Story.id.in_({p[0] for p in picks} or {0}))).all())
    high_impact = [ImpactPick(story_id=sid, symbol=sym, p_large=pl, p_up=pu,
                              headline=heads[sid].title if sid in heads else "", event_type=types.get(sid))
                   for sid, sym, pl, pu in picks]

    latest = s.scalars(select(Story).where(Story.primary_event_type.is_not(None),
                                           Story.primary_event_type != "routine")
                       .order_by(Story.first_seen_at.desc()).limit(16)).all()
    items = build_items(s, latest)
    ticker = [HeadlineTick(story_id=i.story_id, headline=i.headline, first_seen_at=i.first_seen_at,
                           symbol=i.chips[0].symbol if i.chips else None, sentiment=i.sentiment,
                           event_type=i.event_type) for i in items]

    latest_filing = s.scalar(select(func.max(Document.published_at)).where(Document.source_group == "filing"))
    ov = MarketOverview(
        as_of=snap["as_of"], latest_filing_at=latest_filing, window_days=days, generated_at=now_utc(), indices=indices,
        gainers=[mover(x) for x in reversed(moves[-6:])], losers=[mover(x) for x in moves[:6]],
        breadth={"advancing": adv, "declining": dec, "unchanged": len(moves) - adv - dec, "universe": len(moves)},
        stories=len(window_ids), by_source=dict(by_source), by_event_type=dict(by_type.most_common(12)),
        by_coverage=dict(by_cov),
        sentiment=SentimentPulse(positive=labels.get("positive", 0), neutral=labels.get("neutral", 0),
                                 negative=labels.get("negative", 0),
                                 mean_score=round(score_sum / score_n, 4) if score_n else None, n=score_n),
        most_affected=most_affected, sector_heat=sector_heat, high_impact=high_impact, ticker=ticker)
    _ov_cache[days] = (time.monotonic(), ov)
    return ov
