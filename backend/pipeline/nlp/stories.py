"""Story fusion with coverage, affected stocks and day-0 sentiment (spec 6.3, 6.6, 6.7).

Documents are processed in time order. A document joins an existing story when
they share a company (or, for macro text, a sector), the story started at most
48 h earlier, and the cosine similarity of their bge-small embeddings
(title + first 500 characters) reaches FUSION_THRESHOLD; otherwise it starts a
new story. Filings also join on the exact key (company, event type, day 0).
A document joins at most one story.

Coverage is known only after the 48 h window closes (coverage_final). It is a
descriptive label for the event study, never a model feature.

Day-0 cutoff for story sentiment: for an intraday event, documents seen up to
the first document's time; for an event mapped from outside market hours,
documents seen before day 0's 09:15 IST open. Nothing seen after the reaction
starts enters the study input.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, delete, func, insert, select, update

from app.config import PROCESSED_DIR, get_settings
from app.db import session_scope
from app.enums import Coverage, EventType, SourceGroup, TimePrecision
from app.models import (
    Document,
    DocumentEntity,
    DocumentSector,
    DocumentText,
    EntitySentiment,
    Event,
    SectorSentiment,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
)
from app.timeutil import IST, now_utc
from pipeline.nlp.embeddings import EmbeddingStore, fusion_text
from pipeline.prices.calendar import TradingCalendar
from pipeline.study.event_day import MARKET_OPEN, map_event_day

log = logging.getLogger("nlp.stories")

FUSION_WINDOW = dt.timedelta(hours=48)
MEDIA_FIRST_MIN_LEAD = 15.0     # minutes; below this a filing+media story counts as filing first
FUSION_THRESHOLD = 0.73          # tuned on the gold-pair dev split (n=109, 2026-11-28); stories built before used 0.65
FOCUS_SALIENCE = 0.5             # filer / headline / body_repeated mentions define what a document is about
SECTOR_EXPOSURE_WEIGHT = 0.6     # spec 6.6
EXPOSURE_MIN_SCORE = 0.5
# event types that can move a whole sector (None = untyped sector/macro news)
SECTOR_WIDE_TYPES = {None, EventType.macro_policy.value, EventType.regulatory_action.value,
                     EventType.operational_disruption.value}
COMPANY_EVENT_SECTOR_WEIGHT = 0.5     # sector link of an unlisted company's own event: below the alert bar          # |sector sentiment score| needed before a sector's stocks are listed as exposed
SENTIMENT_LABEL_CUT = 0.15
_BOILERPLATE = re.compile(r"\b(has )?(informed|submitted to) the exchange (regarding|about|that)?\s*", re.I)
# Generic price commentary is not an event: these articles stay as documents but never join stories.
MEDIA_NOISE = re.compile(
    r"share price (live )?(updates?|highlights|today|target)|stock price (history|live|today|updates?)|live updates?"
    r"|stocks? to (watch|buy|sell)|top (gainers|losers)|market (wrap|live|highlights|closing|update)"
    r"|closing bell|opening bell|(sensex|nifty)\b.{0,40}\b(today|live|opens?|closes?|ends?|settles?)\b"
    # quote / chart / option-chain pages and generic stock-data pages (not news about an event)
    r"|share price\s*[-:|]\s*live|stock price\s*(&|and)\s*chart|stock price,? news,? quote|quote and history"
    r"|option chain|share price (and|&) (news|chart)|shares?:? volume,|technical (readings|analysis|view)"
    r"|stock (analysis|forecast|prediction)\b|share price target \d{4}", re.I)
# Anti-chaining: besides matching some document of the story at the threshold, a new document must be
# at least this similar to the story's first document (single-link chains joined unrelated items).
FIRST_DOC_MARGIN = 0.10


def is_media_noise(title: str | None) -> bool:
    return bool(MEDIA_NOISE.search(title or ""))


@dataclass
class Doc:
    id: int
    group: str
    published: dt.datetime
    precision: str
    title: str
    body: str
    companies: set[str]
    sectors: set[str]
    event_type: str | None
    event_conf: float
    day0: dt.date | None


@dataclass
class _Story:
    docs: list[Doc] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)
    vecs: list[np.ndarray] = field(default_factory=list)
    types: set[str] = field(default_factory=set)

    @property
    def first(self) -> Doc:
        return self.docs[0]


def _aware(ts: dt.datetime) -> dt.datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.UTC)


def load_docs(cal: TradingCalendar, since: dt.datetime | None = None) -> list[Doc]:
    """Non-routine filings, and media/regulator items about a listed company or a sector."""
    with session_scope() as s:
        q = select(Document.id, Document.source_group, Document.published_at, Document.time_precision,
                   Document.title, Document.snippet)
        if since is not None:
            q = q.where(Document.published_at >= since)
        rows = s.execute(q).all()
        ents = defaultdict(set)
        for doc_id, sym, sal in s.execute(select(DocumentEntity.document_id, DocumentEntity.symbol,
                                                 DocumentEntity.salience).where(DocumentEntity.symbol.is_not(None))):
            if sal >= FOCUS_SALIENCE:
                ents[doc_id].add(sym)
        secs = defaultdict(set)
        for doc_id, sec, method in s.execute(select(DocumentSector.document_id, DocumentSector.sector,
                                                    DocumentSector.method)):
            if method != "company":
                secs[doc_id].add(sec)
        events: dict[int, tuple[str, float]] = {}
        for doc_id, et, conf in s.execute(select(Event.document_id, Event.event_type, Event.extraction_confidence)):
            if et != EventType.routine.value and (doc_id not in events or conf > events[doc_id][1]):
                events[doc_id] = (et, conf)
        texts = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                               .where(DocumentText.text.is_not(None))).all())
    out = []
    for r in rows:
        is_filing = r.source_group == SourceGroup.filing.value
        if is_filing and r.id not in events:
            continue                                   # stories are events; routine/untyped filings are not
        if not is_filing and not ents.get(r.id) and not secs.get(r.id):
            continue
        if not is_filing and is_media_noise(r.title):
            continue
        dz = map_event_day(r.published_at, cal)
        et = events.get(r.id)
        title = _BOILERPLATE.sub("", r.title) if is_filing else r.title
        out.append(Doc(r.id, r.source_group, _aware(r.published_at), r.time_precision, title,
                       texts.get(r.id) or r.snippet or "", ents.get(r.id, set()), secs.get(r.id, set()),
                       et[0] if et else None, et[1] if et else 0.0, dz.day0 if dz else None))
    out.sort(key=lambda d: (d.published, d.id))
    return out


def fuse(docs: list[Doc], vectors: dict[int, np.ndarray], threshold: float = FUSION_THRESHOLD) -> list[list[Doc]]:
    """Greedy, time-ordered clustering. Returns the documents of each story."""
    stories: list[_Story] = []
    by_key: dict[str, list[int]] = defaultdict(list)
    exact: dict[tuple, int] = {}
    for d in docs:
        keys = {f"c:{c}" for c in d.companies} or {f"s:{s}" for s in d.sectors}
        if not keys:
            continue
        v = vectors.get(d.id)
        best, best_sim = None, -1.0
        if d.group == SourceGroup.filing.value and d.event_type and d.day0:
            for c in d.companies:
                sid = exact.get((c, d.event_type, d.day0))
                if sid is not None and d.published - stories[sid].first.published <= FUSION_WINDOW:
                    best, best_sim = sid, 1.0
                    break
        if best is None and v is not None:
            seen: set[int] = set()
            for k in keys:
                for sid in by_key[k]:
                    if sid in seen:
                        continue
                    seen.add(sid)
                    st = stories[sid]
                    if d.published - st.first.published > FUSION_WINDOW or not st.vecs:
                        continue
                    if d.event_type and st.types and d.event_type not in st.types:
                        continue        # two different known events (e.g. a rating action and a tax demand)
                    sim = float(max(float(v @ u) for u in st.vecs))
                    if sim < threshold or sim <= best_sim:
                        continue
                    if float(v @ st.vecs[0]) < threshold - FIRST_DOC_MARGIN:
                        continue
                    best, best_sim = sid, sim
        if best is None:
            stories.append(_Story())
            best = len(stories) - 1
        st = stories[best]
        st.docs.append(d)
        if d.event_type:
            st.types.add(d.event_type)
        if v is not None:
            st.vecs.append(v)
        for k in keys - st.keys:
            by_key[k].append(best)
        st.keys |= keys
        if d.group == SourceGroup.filing.value and d.event_type and d.day0:
            for c in d.companies:
                exact.setdefault((c, d.event_type, d.day0), best)
        # drop index entries whose stories are older than the fusion window
        if len(by_key) > 50_000:
            cutoff = d.published - FUSION_WINDOW
            for k in list(by_key):
                by_key[k] = [sid for sid in by_key[k] if stories[sid].first.published >= cutoff]
                if not by_key[k]:
                    del by_key[k]
    return [st.docs for st in stories]


def coverage_of(docs: list[Doc], now: dt.datetime) -> dict:
    filings = [d for d in docs if d.group == SourceGroup.filing.value]
    media = [d for d in docs if d.group != SourceGroup.filing.value]   # regulators count as media (spec 6.3)
    first = docs[0]
    ff = min((d.published for d in filings), default=None)
    fm = min((d.published for d in media), default=None)
    if ff and fm:
        # media must lead by MEDIA_FIRST_MIN_LEAD: news timestamps are approximate, and many sites publish
        # auto-generated articles within minutes of the filing they are based on
        lead = (ff - fm).total_seconds() / 60
        first_media = min(media, key=lambda d: (d.published, d.id))
        if first_media.precision == TimePrecision.exact.value:
            media_first = lead >= MEDIA_FIRST_MIN_LEAD
        else:   # date-only news time: media is first only if dated an earlier IST day than the filing
            media_first = fm.astimezone(IST).date() < ff.astimezone(IST).date()
        cov = Coverage.both_media_first if media_first else Coverage.both_filing_first
    else:
        cov = Coverage.filing_only if ff else Coverage.media_only
    return {"first_seen_at": first.published, "first_source": first.group, "first_filing_at": ff, "first_media_at": fm,
            "media_lead_minutes": round((ff - fm).total_seconds() / 60, 1) if ff and fm else None,
            "coverage": cov.value, "coverage_final": now - first.published >= FUSION_WINDOW,
            "time_precision": first.precision}


def primary_event(docs: list[Doc]) -> str | None:
    """Highest-confidence non-routine event in the story; ties go to the filing's type."""
    typed = [d for d in docs if d.event_type]
    if not typed:
        return None
    return sorted(typed, key=lambda d: (-d.event_conf, d.group != SourceGroup.filing.value, d.published))[0].event_type


def day0_cutoff(first: Doc, cal: TradingCalendar) -> dt.datetime:
    dz = map_event_day(first.published, cal)
    if dz is None or dz.intraday:
        return first.published
    open_ist = dt.datetime.combine(dz.day0, MARKET_OPEN, tzinfo=IST)
    return max(first.published, open_ist.astimezone(dt.UTC) - dt.timedelta(seconds=1))


def _weighted_label(rows: list[tuple[float, float, float]]) -> tuple[str | None, float | None, float | None]:
    """rows: (score, prob, weight) -> (label, prob, score)."""
    if not rows:
        return None, None, None
    w = sum(r[2] for r in rows) or 1.0
    score = sum(r[0] * r[2] for r in rows) / w
    label = "positive" if score > SENTIMENT_LABEL_CUT else "negative" if score < -SENTIMENT_LABEL_CUT else "neutral"
    agreeing = [r[1] for r in rows if (r[0] > 0) == (score > 0)] or [0.5]
    return label, round(float(np.mean(agreeing)), 4), round(score, 4)


@dataclass
class FusionReport:
    documents: int = 0
    stories: int = 0
    multi_doc: int = 0
    embedded: int = 0
    coverage: dict = field(default_factory=dict)


@dataclass
class _Lookups:
    conf: dict
    sec_conf: dict
    ent_sent: dict
    sec_sent: dict
    sector_members: dict          # industry -> Nifty 500 symbols, largest trailing turnover first


def turnover_order(sessions: int = 60) -> dict[str, float]:
    """Average traded value over the last `sessions` trading days (for the UI's top-20 cap)."""
    path = PROCESSED_DIR / "prices_adj"
    if not path.exists():
        return {}
    cal = TradingCalendar.from_parquet()
    start = cal.days[max(0, len(cal) - sessions)]
    px = pd.read_parquet(path, columns=["symbol", "date", "turnover"], filters=[("year", ">=", start.year)])
    px = px[pd.to_datetime(px["date"]).dt.date >= start]
    return px.groupby("symbol")["turnover"].mean().to_dict()


def _lookups(session, doc_ids: list[int] | None = None) -> _Lookups:  # noqa: ANN001
    def scoped(q, col):  # noqa: ANN001, ANN202
        return q.where(col.in_(doc_ids)) if doc_ids is not None else q

    conf = defaultdict(float)
    for doc_id, sym, sal, lc in session.execute(scoped(
            select(DocumentEntity.document_id, DocumentEntity.symbol, DocumentEntity.salience,
                   DocumentEntity.link_confidence).where(DocumentEntity.symbol.is_not(None)), DocumentEntity.document_id)):
        conf[(doc_id, sym)] = max(conf[(doc_id, sym)], sal * lc)
    sec_conf = defaultdict(float)
    for doc_id, sec, c, method in session.execute(scoped(
            select(DocumentSector.document_id, DocumentSector.sector, DocumentSector.confidence, DocumentSector.method),
            DocumentSector.document_id)):
        if method != "company":
            sec_conf[(doc_id, sec)] = max(sec_conf[(doc_id, sec)], c)
    ent_sent = {(d, sym): (sc, p) for d, sym, sc, p in session.execute(scoped(
        select(EntitySentiment.document_id, EntitySentiment.symbol, EntitySentiment.score, EntitySentiment.prob),
        EntitySentiment.document_id))}
    sec_sent = {(d, sec): (sc, p) for d, sec, sc, p in session.execute(scoped(
        select(SectorSentiment.document_id, SectorSentiment.sector, SectorSentiment.score, SectorSentiment.prob),
        SectorSentiment.document_id))}
    turnover = turnover_order()
    members = defaultdict(list)
    for sym, ind in session.execute(select(Security.symbol, Security.industry).where(Security.in_nifty500.is_(True))):
        if ind:
            members[ind].append(sym)
    for ind in members:
        members[ind].sort(key=lambda x: -turnover.get(x, 0.0))
    return _Lookups(conf, sec_conf, ent_sent, sec_sent, members)


def story_payload(sid: int, g: list[Doc], cal: TradingCalendar, lk: _Lookups) -> tuple[list[dict], list[dict]]:
    """story_affected and story_sentiment rows for one story."""
    affected, sentiments = [], []
    cutoff = day0_cutoff(g[0], cal)
    companies = {c for d in g for c in d.companies}
    for sym in companies:
        rel = max(lk.conf.get((d.id, sym), 0.0) for d in g)
        affected.append({"story_id": sid, "symbol": sym, "sector": None, "link_kind": "direct",
                         "relevance": round(min(1.0, rel), 4), "via_sector": None, "turnover_rank": None})
        rows_all = [(*lk.ent_sent[(d.id, sym)], lk.conf.get((d.id, sym), 0.2)) for d in g if (d.id, sym) in lk.ent_sent]
        rows_d0 = [(*lk.ent_sent[(d.id, sym)], lk.conf.get((d.id, sym), 0.2)) for d in g
                   if (d.id, sym) in lk.ent_sent and d.published <= cutoff]
        l0, p0, s0 = _weighted_label(rows_d0)
        ll, pl, sl = _weighted_label(rows_all)
        sentiments.append({"story_id": sid, "symbol": sym, "sector": None, "day0_label": l0, "day0_prob": p0,
                           "day0_score": s0, "day0_n_docs": len(rows_d0), "latest_label": ll, "latest_prob": pl,
                           "latest_score": sl})
    if not companies:
        # A company-specific event of an unlisted company (an IPO, an order, results, a deal) is not a
        # sector event: it keeps a weak sector link but lists no exposed stocks. Sector-wide items are
        # policy / regulatory / disruption stories, untyped sector news, and anything from a regulator.
        et = primary_event(g)
        sector_wide = et in SECTOR_WIDE_TYPES or any(d.group == SourceGroup.regulator.value for d in g)
        for sec in {sec for d in g for sec in d.sectors}:
            sc = max(lk.sec_conf.get((d.id, sec), 0.0) for d in g)
            rel = sc if sector_wide else sc * COMPANY_EVENT_SECTOR_WEIGHT
            affected.append({"story_id": sid, "symbol": None, "sector": sec, "link_kind": "sector",
                             "relevance": round(min(1.0, rel), 4), "via_sector": None, "turnover_rank": None})
            # Exposed stocks only when some document gives the sector a concrete, directional effect:
            # in the gold relevance set, 29 of 30 exposures from tag-only or neutral sectors were "not affected".
            directional = sector_wide and any(abs(lk.sec_sent[(d.id, sec)][0] or 0.0) >= EXPOSURE_MIN_SCORE
                                              for d in g if (d.id, sec) in lk.sec_sent)
            for rank, sym in enumerate(lk.sector_members.get(sec, []) if directional else [], 1):
                affected.append({"story_id": sid, "symbol": sym, "sector": None, "link_kind": "sector_exposed",
                                 "relevance": round(sc * SECTOR_EXPOSURE_WEIGHT, 4), "via_sector": sec,
                                 "turnover_rank": rank})
            with_sent = [d for d in g if (d.id, sec) in lk.sec_sent]
            rows_all = [(*lk.sec_sent[(d.id, sec)], lk.sec_conf.get((d.id, sec), 0.5)) for d in with_sent]
            rows_d0 = [r for d, r in zip(with_sent, rows_all, strict=True) if d.published <= cutoff]
            l0, p0, s0 = _weighted_label(rows_d0)
            ll, pl, sl = _weighted_label(rows_all)
            sentiments.append({"story_id": sid, "symbol": None, "sector": sec, "day0_label": l0, "day0_prob": p0,
                               "day0_score": s0, "day0_n_docs": len(rows_d0), "latest_label": ll, "latest_prob": pl,
                               "latest_score": sl})
    return list({(r["story_id"], r["symbol"], r["sector"]): r for r in affected}.values()), sentiments


def _insert_chunks(session, table, rows: list[dict]) -> None:  # noqa: ANN001
    for i in range(0, len(rows), 5000):
        session.execute(insert(table), rows[i:i + 5000])


def _link_events(session, pairs: list[dict]) -> None:  # noqa: ANN001
    ev = Event.__table__
    for i in range(0, len(pairs), 5000):
        session.execute(ev.update().where(ev.c.document_id == bindparam("did")).values(story_id=bindparam("sid")),
                        pairs[i:i + 5000])


def build_stories(threshold: float | None = None) -> FusionReport:
    """Full rebuild from all documents (backfill). Deletes and recreates every
    story; live mode uses fuse_incremental, which never deletes."""
    rep = FusionReport()
    thr = threshold if threshold is not None else get_settings().fusion_threshold
    cal = TradingCalendar.from_parquet()
    docs = load_docs(cal)
    rep.documents = len(docs)
    store = EmbeddingStore()
    rep.embedded = store.add({d.id: fusion_text(d.title, d.body) for d in docs})
    vectors = {d.id: store.get([d.id])[0] for d in docs if store.has(d.id)}
    groups = fuse(docs, vectors, thr)
    now = now_utc()
    with session_scope() as s:
        lk = _lookups(s)
        s.execute(delete(Story))
        s.execute(update(Event).values(story_id=None))
        story_rows = [{**coverage_of(g, now), "primary_event_type": primary_event(g)} for g in groups]
        ids = list(s.scalars(insert(Story).returning(Story.id, sort_by_parameter_order=True), story_rows)) \
            if story_rows else []
        links, ev_updates, affected, sentiments = [], [], [], []
        for sid, g, row in zip(ids, groups, story_rows, strict=True):
            rep.coverage[row["coverage"]] = rep.coverage.get(row["coverage"], 0) + 1
            rep.multi_doc += len(g) > 1
            links += [{"story_id": sid, "document_id": d.id} for d in g]
            ev_updates += [{"did": d.id, "sid": sid} for d in g]
            a, se = story_payload(sid, g, cal, lk)
            affected += a
            sentiments += se
        _insert_chunks(s, StoryDocument, links)
        _insert_chunks(s, StoryAffected, affected)
        _insert_chunks(s, StorySentiment, sentiments)
        _link_events(s, ev_updates)
    rep.stories = len(ids)
    log.info("stories=%d multi_doc=%d coverage=%s", rep.stories, rep.multi_doc, rep.coverage)
    return rep


def fuse_incremental(lookback: dt.timedelta = dt.timedelta(hours=96), threshold: float | None = None) -> list[int]:
    """Live mode: attach new documents to recent stories or start new ones, then
    refresh the touched stories. Never deletes a story (alerts point at them).
    Returns the ids of the stories that changed."""
    thr = threshold if threshold is not None else get_settings().fusion_threshold
    cal = TradingCalendar.from_parquet()
    now = now_utc()
    docs = load_docs(cal, since=now - lookback)
    if not docs:
        return []
    store = EmbeddingStore()
    store.add({d.id: fusion_text(d.title, d.body) for d in docs})
    vectors = {d.id: store.get([d.id])[0] for d in docs if store.has(d.id)}
    ids = [d.id for d in docs]
    assigned: dict[int, int] = {}
    with session_scope() as s:
        for i in range(0, len(ids), 20_000):          # SQLite caps bound variables per statement
            assigned.update(s.execute(select(StoryDocument.document_id, StoryDocument.story_id)
                                      .where(StoryDocument.document_id.in_(ids[i:i + 20_000]))).all())
    new_docs = [d for d in docs if d.id not in assigned]
    if not new_docs:
        return []
    by_story: dict[int, list[Doc]] = defaultdict(list)
    for d in docs:
        if d.id in assigned:
            by_story[assigned[d.id]].append(d)
    ordered = sorted(by_story.items(), key=lambda kv: kv[1][0].published)
    groups = fuse(sorted([d for _, g in ordered for d in g] + new_docs, key=lambda d: (d.published, d.id)),
                  vectors, thr)
    touched: set[int] = set()
    with session_scope() as s:
        for g in groups:
            fresh = [d for d in g if d.id not in assigned]
            if not fresh:
                continue
            existing = sorted({assigned[d.id] for d in g if d.id in assigned})
            if existing:
                sid = existing[0]
            else:
                sid = s.scalar(insert(Story).returning(Story.id),
                               [{**coverage_of(g, now), "primary_event_type": primary_event(g)}])
            _insert_chunks(s, StoryDocument, [{"story_id": sid, "document_id": d.id} for d in fresh])
            _link_events(s, [{"did": d.id, "sid": sid} for d in fresh])
            touched.add(sid)
    refresh_stories(sorted(touched), cal)
    return sorted(touched)


def refresh_stories(story_ids: list[int], cal: TradingCalendar | None = None) -> None:
    """Recompute coverage, primary event, affected stocks and sentiment for stories."""
    if not story_ids:
        return
    cal = cal or TradingCalendar.from_parquet()
    if len(story_ids) > 2000:                         # keep IN (...) lists under SQLite's variable cap
        for i in range(0, len(story_ids), 2000):
            refresh_stories(story_ids[i:i + 2000], cal)
        return
    now = now_utc()
    with session_scope() as s:
        members = s.execute(select(StoryDocument.story_id, StoryDocument.document_id, Document.published_at)
                            .join(Document, Document.id == StoryDocument.document_id)
                            .where(StoryDocument.story_id.in_(story_ids))).all()
    if not members:
        return
    since = min(m.published_at for m in members)
    since = since if since.tzinfo else since.replace(tzinfo=dt.UTC)
    wanted = {m.document_id for m in members}
    docs = {d.id: d for d in load_docs(cal, since=since) if d.id in wanted}
    by_story = defaultdict(list)
    for m in members:
        if m.document_id in docs:
            by_story[m.story_id].append(docs[m.document_id])
    with session_scope() as s:
        lk = _lookups(s, sorted(wanted))
        for sid, g in by_story.items():
            g.sort(key=lambda d: (d.published, d.id))
            s.execute(update(Story).where(Story.id == sid).values(**coverage_of(g, now),
                                                                  primary_event_type=primary_event(g)))
            s.execute(delete(StoryAffected).where(StoryAffected.story_id == sid))
            s.execute(delete(StorySentiment).where(StorySentiment.story_id == sid))
            a, se = story_payload(sid, g, cal, lk)
            _insert_chunks(s, StoryAffected, a)
            _insert_chunks(s, StorySentiment, se)


@dataclass
class ResplitReport:
    checked: int = 0
    split: int = 0
    new_stories: int = 0
    detached_docs: int = 0
    new_story_ids: list[int] = field(default_factory=list)
    touched_ids: list[int] = field(default_factory=list)


def resplit_stories(threshold: float | None = None) -> ResplitReport:
    """Re-check every multi-document story against the current fusion rules and split the ones that
    no longer hold together. Unlike build_stories this keeps story ids: the part holding the story's
    typed filing (else its earliest document) keeps the id, so alerts and gold labels keyed by story
    stay valid; the other parts become new stories. Documents that no longer qualify for any story
    (e.g. price-commentary pages) are detached."""
    rep = ResplitReport()
    thr = threshold if threshold is not None else get_settings().fusion_threshold
    cal = TradingCalendar.from_parquet()
    with session_scope() as s:
        multi = [sid for sid, n in s.execute(select(StoryDocument.story_id, func.count())
                                             .group_by(StoryDocument.story_id)) if n > 1]
        members: dict[int, list[int]] = defaultdict(list)
        for i in range(0, len(multi), 20_000):
            for sid, did in s.execute(select(StoryDocument.story_id, StoryDocument.document_id)
                                      .where(StoryDocument.story_id.in_(multi[i:i + 20_000]))):
                members[sid].append(did)
    wanted = {d for ds in members.values() for d in ds}
    docs = {d.id: d for d in load_docs(cal) if d.id in wanted}
    store = EmbeddingStore()
    store.add({d.id: fusion_text(d.title, d.body) for d in docs.values()})
    vectors = {i: store.get([i])[0] for i in docs if store.has(i)}
    now = now_utc()
    touched: set[int] = set()
    with session_scope() as s:
        for sid, dids in members.items():
            rep.checked += 1
            g = sorted((docs[d] for d in dids if d in docs), key=lambda d: (d.published, d.id))
            gone = [d for d in dids if d not in docs]
            groups = fuse(g, vectors, thr) if g else []
            if len(groups) <= 1 and not gone:
                continue
            if gone:
                s.execute(delete(StoryDocument).where(StoryDocument.document_id.in_(gone)))
                s.execute(update(Event).where(Event.document_id.in_(gone)).values(story_id=None))
                rep.detached_docs += len(gone)
            touched.add(sid)
            if len(groups) <= 1:
                continue
            rep.split += 1
            keep = next((i for i, grp in enumerate(groups)
                         if any(d.group == SourceGroup.filing.value and d.event_type for d in grp)), 0)
            for i, grp in enumerate(groups):
                if i == keep:
                    continue
                new_id = s.scalar(insert(Story).returning(Story.id),
                                  [{**coverage_of(grp, now), "primary_event_type": primary_event(grp)}])
                moved = [d.id for d in grp]
                s.execute(update(StoryDocument).where(StoryDocument.document_id.in_(moved)).values(story_id=new_id))
                s.execute(update(Event).where(Event.document_id.in_(moved)).values(story_id=new_id))
                rep.new_stories += 1
                rep.new_story_ids.append(new_id)
                touched.add(new_id)
    rep.touched_ids = sorted(touched)
    refresh_stories(rep.touched_ids, cal)
    log.info("resplit: checked=%d split=%d new=%d detached=%d", rep.checked, rep.split, rep.new_stories,
             rep.detached_docs)
    return rep


def finalize_coverage() -> int:
    """Mark stories whose 48 h window has closed (run periodically)."""
    with session_scope() as s:
        return s.execute(update(Story).where(Story.coverage_final.is_(False),
                                             Story.first_seen_at <= now_utc() - FUSION_WINDOW)
                         .values(coverage_final=True)).rowcount


def detach_media_noise() -> tuple[int, int]:
    """Remove generic price-commentary articles from existing stories (see MEDIA_NOISE) and
    refresh those stories. Returns (documents detached, stories refreshed)."""
    with session_scope() as s:
        rows = s.execute(select(StoryDocument.id, StoryDocument.story_id, Document.title)
                         .join(Document, Document.id == StoryDocument.document_id)
                         .where(Document.source_group != SourceGroup.filing.value)).all()
        noise = [(sd_id, sid) for sd_id, sid, title in rows if is_media_noise(title)]
        if noise:
            s.execute(delete(StoryDocument).where(StoryDocument.id.in_([n[0] for n in noise])))
    stories = sorted({sid for _, sid in noise})
    if stories:
        refresh_stories(stories)
    return len(noise), len(stories)
