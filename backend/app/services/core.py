"""Query logic for documents, events, stories and alerts (no SQL in routers)."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import not_found
from app.models import (
    Alert,
    Document,
    DocumentEntity,
    Earnings,
    EntitySentiment,
    Event,
    ReactionReturn,
    SectorSentiment,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
)
from app.schemas.api import (
    AffectedOut,
    AlertDetail,
    AlertOut,
    DocumentOut,
    EntityOut,
    EventDetail,
    EventOut,
    ReturnsOut,
    SentimentOut,
    StoryDetail,
    StoryOut,
)

AFFECTED_SHOWN = 20     # sector-exposed stocks shown per sector (spec 6.6: top 20 by turnover)

COVERAGE_NOTES = {
    "filing_only": "Only an exchange filing; no media coverage was found within 48 hours.",
    "media_only": "Only media or regulator coverage; no exchange filing was found within 48 hours.",
    "both_filing_first": "The exchange filing came first; media followed.",
    "both_media_first": "Media reported this before the exchange filing.",
}


def names(s: Session, symbols: set[str]) -> dict[str, str]:
    syms = {x for x in symbols if x}
    if not syms:
        return {}
    return dict(s.execute(select(Security.symbol, Security.name).where(Security.symbol.in_(syms))).all())


def latest_run(s: Session) -> str:
    """Prefer fused-story (phase6) returns when they exist."""
    has6 = s.scalar(select(func.count()).select_from(ReactionReturn).where(ReactionReturn.run_label == "phase6"))
    return "phase6" if has6 else "phase3"


# -- events -------------------------------------------------------------------------------------
def event_detail(s: Session, event_id: int) -> EventDetail:
    ev = s.get(Event, event_id)
    if ev is None:
        raise not_found("event")
    doc = s.get(Document, ev.document_id)
    ents = s.scalars(select(DocumentEntity).where(DocumentEntity.document_id == doc.id)
                     .order_by(DocumentEntity.salience.desc())).all()
    sent = [SentimentOut(symbol=r.symbol, label=r.label, prob=r.prob, score=r.score, method=r.method,
                         calibrated=r.calibrated)
            for r in s.scalars(select(EntitySentiment).where(EntitySentiment.document_id == doc.id))]
    sent += [SentimentOut(sector=r.sector, label=r.label, prob=r.prob, score=r.score, method=r.method,
                          calibrated=r.calibrated)
             for r in s.scalars(select(SectorSentiment).where(SectorSentiment.document_id == doc.id))]
    returns: list[ReturnsOut] = []
    analogs = None
    if ev.story_id:
        q = select(ReactionReturn).where(ReactionReturn.story_id == ev.story_id,
                                         ReactionReturn.run_label == latest_run(s))
        returns = [ReturnsOut.model_validate(r) for r in s.scalars(q)]
        a = s.scalar(select(Alert).where(Alert.story_id == ev.story_id, Alert.symbol == ev.symbol))
        analogs = a.analogs if a else None
    sue = None
    if ev.event_type == "results" and ev.symbol:
        e = s.scalar(select(Earnings).where(Earnings.symbol == ev.symbol, Earnings.filed_at <= ev.event_time
                                            + dt.timedelta(days=2))
                     .order_by(Earnings.period_end.desc()).limit(1))
        if e:
            sue = {"period_end": e.period_end, "basis": e.basis, "sue": e.sue, "metric": e.sue_metric,
                   "reason": e.sue_reason, "eps": e.eps, "pat": e.pat, "revenue": e.revenue}
    return EventDetail(**EventOut.model_validate(ev).model_dump(), document=DocumentOut.model_validate(doc),
                       entities=[EntityOut.model_validate(e) for e in ents], sentiment=sent, returns=returns,
                       analogs=analogs, sue=sue)


def list_events(s: Session, *, symbol: str | None = None, sector: str | None = None, event_type: str | None = None,
                since: dt.datetime | None = None, until: dt.datetime | None = None, exclude_routine: bool = False,
                limit: int = 20, offset: int = 0) -> tuple[list[EventOut], int]:
    conds = []
    if symbol:
        conds.append(Event.symbol == symbol)
    if sector:
        conds.append((Event.sector == sector) | Event.symbol.in_(
            select(Security.symbol).where(Security.industry == sector)))
    if event_type:
        conds.append(Event.event_type == event_type)
    if exclude_routine:
        conds.append(Event.event_type != "routine")
    if since:
        conds.append(Event.event_time >= since)
    if until:
        conds.append(Event.event_time < until)
    # Count stories, not documents (spec non-negotiable 8): a filing, its press release and the news about
    # it are one story, so list one event per (story, company) - the earliest, most confident one.
    ranked = (select(Event.id.label("eid"), func.row_number().over(
        partition_by=(func.coalesce(Event.story_id, -Event.id), Event.symbol),
        order_by=(Event.event_time, Event.extraction_confidence.desc(), Event.id)).label("rn"))
        .where(*conds).subquery())
    q = select(Event).join(ranked, ranked.c.eid == Event.id).where(ranked.c.rn == 1)
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    rows = s.scalars(q.order_by(Event.event_time.desc(), Event.id.desc()).limit(limit).offset(offset)).all()
    return [EventOut.model_validate(r) for r in rows], total


# -- stories -------------------------------------------------------------------------------------
def story_detail(s: Session, story_id: int) -> StoryDetail:
    st = s.get(Story, story_id)
    if st is None:
        raise not_found("story")
    docs = s.scalars(select(Document).join(StoryDocument, StoryDocument.document_id == Document.id)
                     .where(StoryDocument.story_id == story_id).order_by(Document.published_at)).all()
    aff = s.scalars(select(StoryAffected).where(StoryAffected.story_id == story_id)
                    .order_by(StoryAffected.link_kind, StoryAffected.relevance.desc())).all()
    shown = [a for a in aff if a.link_kind != "sector_exposed" or (a.turnover_rank or 999) <= AFFECTED_SHOWN]
    nm = names(s, {a.symbol for a in shown})
    affected = [AffectedOut(symbol=a.symbol, sector=a.sector, link_kind=a.link_kind, relevance=a.relevance,
                            via_sector=a.via_sector, turnover_rank=a.turnover_rank, name=nm.get(a.symbol),
                            label="mentioned" if a.link_kind == "direct" else
                            ("sector" if a.link_kind == "sector" else "sector exposure"))
                for a in shown]
    sent = [{"symbol": r.symbol, "sector": r.sector, "day0_label": r.day0_label, "day0_prob": r.day0_prob,
             "day0_score": r.day0_score, "day0_n_docs": r.day0_n_docs, "latest_label": r.latest_label,
             "latest_prob": r.latest_prob, "latest_score": r.latest_score}
            for r in s.scalars(select(StorySentiment).where(StorySentiment.story_id == story_id))]
    returns = [ReturnsOut.model_validate(r) for r in s.scalars(
        select(ReactionReturn).where(ReactionReturn.story_id == story_id, ReactionReturn.run_label == latest_run(s)))]
    note = COVERAGE_NOTES.get(st.coverage or "", "Coverage not yet labelled.")
    if not st.coverage_final:
        note += " Provisional: the 48-hour coverage window is still open."
    return StoryDetail(**StoryOut.model_validate(st).model_dump(), timeline=[DocumentOut.model_validate(d) for d in docs],
                       affected=affected, affected_total=len(aff), sentiment=sent, returns=returns, coverage_note=note)


# -- alerts --------------------------------------------------------------------------------------
def _headlines(s: Session, story_ids: set[int]) -> dict[int, str]:
    if not story_ids:
        return {}
    """The story's headline: the document that carries its primary event (the filing for a
    filing-led story), else the earliest document."""
    rows = s.execute(select(StoryDocument.story_id, Document.id, Document.title, Document.published_at)
                     .join(Document, Document.id == StoryDocument.document_id)
                     .where(StoryDocument.story_id.in_(story_ids)).order_by(Document.published_at)).all()
    primary = dict(s.execute(select(Story.id, Story.primary_event_type).where(Story.id.in_(story_ids))).all())
    carriers = {(sid, did) for sid, did, et in s.execute(
        select(Event.story_id, Event.document_id, Event.event_type).where(Event.story_id.in_(story_ids)))
        if et == primary.get(sid)}
    out: dict[int, str] = {}
    for sid, did, title, _ in rows:
        if (sid, did) in carriers and sid not in out:
            out[sid] = title
    for sid, _, title, _ in rows:
        out.setdefault(sid, title)
    return out


def _alert_out(a: Alert, nm: dict[str, str], heads: dict[int, str]) -> AlertOut:
    o = AlertOut.model_validate(a)
    o.name, o.headline = nm.get(a.symbol or ""), heads.get(a.story_id)
    parts = a.confidence_parts or {}
    o.direction_basis, o.tone, o.tone_score = parts.get("direction_basis"), parts.get("tone"), parts.get("tone_score")
    o.tone_basis = parts.get("tone_basis")
    return o


def _watchlist_filter(s: Session, user_id: str):  # noqa: ANN202 - SQL condition
    """Alerts that one of the user's watchlists asked for, with that watchlist's thresholds: a watched
    stock (named, or by sector exposure if the list allows it), a named company of a watched sector, or
    a story about a watched sector."""
    from sqlalchemy import and_, false, or_

    from app.models import Watchlist, WatchlistItem

    conds = []
    for w in s.scalars(select(Watchlist).where(Watchlist.user_id == user_id)):
        items = s.scalars(select(WatchlistItem).where(WatchlistItem.watchlist_id == w.id)).all()
        syms = [i.symbol for i in items if i.symbol]
        secs = [i.sector for i in items if i.sector]
        kinds = ["direct", "sector_exposed"] if w.include_sector_exposure else ["direct"]
        parts = []
        if syms:
            parts.append(and_(Alert.symbol.in_(syms), Alert.link_kind.in_(kinds)))
        if secs:
            parts.append(and_(Alert.link_kind == "direct",
                              Alert.symbol.in_(select(Security.symbol).where(Security.industry.in_(secs)))))
            parts.append(and_(Alert.link_kind == "sector", Alert.sector.in_(secs)))
        if parts:
            conds.append(and_(or_(*parts), Alert.relevance >= w.min_relevance, Alert.confidence >= w.min_confidence))
    return or_(*conds) if conds else false()


def list_alerts(s: Session, *, symbol: str | None = None, sector: str | None = None,
                min_confidence: float | None = None, min_relevance: float | None = None,
                since: dt.datetime | None = None, link_kind: str | None = None, user_id: str | None = None,
                limit: int = 20, offset: int = 0) -> tuple[list[AlertOut], int]:
    q = select(Alert)
    if user_id:
        q = q.where(_watchlist_filter(s, user_id))
    if symbol:
        q = q.where(Alert.symbol == symbol)
    if sector:
        q = q.where((Alert.sector == sector) | Alert.symbol.in_(select(Security.symbol).where(Security.industry == sector)))
    if min_confidence is not None:
        q = q.where(Alert.confidence >= min_confidence)
    if min_relevance is not None:
        q = q.where(Alert.relevance >= min_relevance)
    if since:
        q = q.where(Alert.updated_at >= since)
    if link_kind:
        q = q.where(Alert.link_kind == link_kind)
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    rows = s.scalars(q.order_by(Alert.first_alerted_at.desc(), Alert.id.desc()).limit(limit).offset(offset)).all()
    nm = names(s, {a.symbol for a in rows if a.symbol})
    heads = _headlines(s, {a.story_id for a in rows})
    return [_alert_out(a, nm, heads) for a in rows], total


def alert_detail(s: Session, alert_id: int) -> AlertDetail:
    a = s.get(Alert, alert_id)
    if a is None:
        raise not_found("alert")
    base = _alert_out(a, names(s, {a.symbol} if a.symbol else set()), _headlines(s, {a.story_id}))
    return AlertDetail(**base.model_dump(), confidence_parts=a.confidence_parts or {}, analogs=a.analogs,
                       story=story_detail(s, a.story_id))
