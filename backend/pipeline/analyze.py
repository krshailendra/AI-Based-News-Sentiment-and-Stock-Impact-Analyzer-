"""Phase 6 document analysis: entities, media event typing, sectors and
sentiment for every document, resumable via documents.analyzed_at.

Filings: the filer is known; other companies in the subject/attachment are
added as body mentions. Media and regulator items: title + snippet (and the
full text, fetched at analysis time and discarded, for recent items).
LLM calls (entity disambiguation, sector tagging) run only within a per-run
budget; everything else is rules, the trained models or the lexicon fallback.
"""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import delete, select, update

from app.db import session_scope
from app.enums import DocStatus, EventType, ExtractionMethod, MentionType, SourceGroup
from app.models import (
    Alias,
    Document,
    DocumentEntity,
    DocumentSector,
    DocumentText,
    EntitySentiment,
    Event,
    SectorSentiment,
    Security,
)
from app.timeutil import now_utc
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError
from pipeline.llm.tasks import DisambiguationInput, SectorInput, disambiguate_entities, tag_sectors
from pipeline.nlp.entities import CONF_LLM, EntityLinker, Mention
from pipeline.nlp.events_rules import ACCEPT, type_media
from pipeline.nlp.sectors import rule_sectors
from pipeline.nlp.sentiment import predict_sentiment
from pipeline.teacher import mark_target

log = logging.getLogger("analyze")

BATCH = 2000
SENTIMENT_MIN_SALIENCE = 0.5          # filer / headline / body_repeated mentions get a sentiment row
FILING_TEXT_CHARS = 4000


def build_linker() -> EntityLinker:
    with session_scope() as s:
        aliases = [(a, sym, k) for a, sym, k in s.execute(select(Alias.alias, Alias.symbol, Alias.kind))]
        names = dict(s.execute(select(Security.symbol, Security.name)).all())
    return EntityLinker(aliases, names)


@dataclass
class AnalyzeCounts:
    documents: int = 0
    mentions: int = 0
    unlisted: int = 0
    ambiguous: int = 0
    llm_resolved: int = 0
    sectors: int = 0
    sentiments: int = 0
    media_typed: int = 0
    llm_calls: int = 0
    llm_budget_hit: bool = False
    by_group: Counter = field(default_factory=Counter)


def analyze(limit: int | None = None, groups: list[str] | None = None, llm_budget: int = 0,
            linker: EntityLinker | None = None, client: LLMClient | None = None) -> AnalyzeCounts:
    ac = AnalyzeCounts()
    linker = linker or build_linker()
    client = client or (LLMClient() if llm_budget else None)
    with session_scope() as s:
        industry = dict(s.execute(select(Security.symbol, Security.industry)).all())
        names = dict(s.execute(select(Security.symbol, Security.name)).all())
    while True:
        with session_scope() as s:
            q = (select(Document.id, Document.source, Document.source_group, Document.title, Document.snippet,
                        Document.filer_symbol, Document.status)
                 .where(Document.analyzed_at.is_(None)).order_by(Document.published_at.desc()).limit(BATCH))
            if groups:
                q = q.where(Document.source_group.in_(groups))
            docs = s.execute(q).all()
            texts = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                                   .where(DocumentText.document_id.in_([d.id for d in docs]),
                                          DocumentText.text.is_not(None))).all())
            routine = set(s.scalars(select(Event.document_id).where(Event.document_id.in_([d.id for d in docs]),
                                                                    Event.event_type == EventType.routine.value)))
        if not docs:
            break
        _process(docs, texts, routine, linker, industry, names, client, llm_budget, ac)
        if limit and ac.documents >= limit:
            break
    return ac


def _process(docs, texts, routine, linker, industry, names, client, llm_budget, ac: AnalyzeCounts) -> None:
    ent_rows, sec_rows, es_rows, ss_rows, ev_rows, typed, untyped = [], [], [], [], [], [], []
    ambiguous_jobs: list[tuple[int, object]] = []
    macro_docs: list = []
    links: dict[int, list[Mention]] = {}
    for d in docs:
        body = (texts.get(d.id) or "")[:FILING_TEXT_CHARS] if d.source_group == SourceGroup.filing.value \
            else (d.snippet or "")
        res = linker.link(d.title, body, filer=d.filer_symbol)
        links[d.id] = res.mentions
        ambiguous_jobs += [(d.id, a) for a in res.ambiguous if a.in_title]
        ac.by_group[d.source_group] += 1
        # media/regulator event typing (filings were typed in Phase 2)
        if d.source_group != SourceGroup.filing.value:   # re-typed on every pass (old rule events are replaced)
            hits = [h for h in type_media(d.title) if h.confidence >= ACCEPT]
            focus = [m.symbol for m in links[d.id] if m.symbol and m.salience >= SENTIMENT_MIN_SALIENCE]
            for h in hits:
                for sym in focus or [None]:
                    ev_rows.append({"document_id": d.id, "symbol": sym, "sector": industry.get(sym) if sym else None,
                                    "event_type": h.event_type.value, "extraction_method": ExtractionMethod.rule.value,
                                    "extraction_confidence": h.confidence, "rule_id": h.rule_id,
                                    "needs_review": False, "event_time": None})
            (typed if hits else untyped).append(d.id)
        # macro / regulatory documents: sectors from rules (and the LLM within budget)
        listed_focus = any(m.symbol and m.salience >= 0.5 for m in links[d.id])
        if d.source_group == SourceGroup.regulator.value or (d.source_group == SourceGroup.media.value
                                                              and not listed_focus):
            hits = rule_sectors(f"{d.title}\n{d.snippet or ''}")
            for h in hits:
                sec_rows.append({"document_id": d.id, "sector": h.sector, "confidence": h.confidence,
                                 "method": "rule", "evidence": h.evidence})
                if h.sentiment:
                    p = 0.6
                    ss_rows.append({"document_id": d.id, "sector": h.sector, "label": h.sentiment, "prob": p,
                                    "score": p if h.sentiment == "positive" else -p, "calibrated": False,
                                    "method": "rule", "model_version": None})
            if d.source_group == SourceGroup.regulator.value and not hits:
                macro_docs.append(d)

    # LLM: ambiguous headline names, then sector tags for regulator items (within budget)
    if client is not None and llm_budget > 0:
        _resolve_ambiguous(client, ambiguous_jobs, names, links, llm_budget, ac)
        _llm_sectors(client, macro_docs, sec_rows, ss_rows, llm_budget, ac)

    # sentiment toward each focus company (filings: only non-routine ones are studied)
    sent_inputs, sent_keys = [], []
    by_doc = {d.id: d for d in docs}
    for doc_id, mentions in links.items():
        d = by_doc[doc_id]
        if d.source_group == SourceGroup.filing.value and doc_id in routine:
            continue
        for m in mentions:
            if m.symbol and m.salience >= SENTIMENT_MIN_SALIENCE:
                body = texts.get(doc_id) or d.snippet or ""
                sent_inputs.append((d.source, mark_target(f"{d.title}\n{body[:1500]}", names.get(m.symbol, m.symbol),
                                                          m.symbol)))
                sent_keys.append((doc_id, m.symbol))
    for (doc_id, sym), r in zip(sent_keys, predict_sentiment(sent_inputs), strict=True):
        es_rows.append({"document_id": doc_id, "symbol": sym, "label": r.label, "prob": r.prob, "score": r.score,
                        "calibrated": r.calibrated, "method": r.method, "model_version": r.model_version})

    for doc_id, mentions in links.items():
        for m in mentions:
            ent_rows.append({"document_id": doc_id, "symbol": m.symbol, "org_name": m.org_name[:256],
                             "mention_type": m.mention_type.value, "salience": m.salience,
                             "link_confidence": m.link_confidence, "is_listed": m.is_listed})
            ac.mentions += 1 if m.symbol else 0
            ac.unlisted += 0 if m.symbol else 1
            if m.symbol and industry.get(m.symbol) and m.salience >= SENTIMENT_MIN_SALIENCE:
                sec_rows.append({"document_id": doc_id, "sector": industry[m.symbol], "confidence": m.link_confidence,
                                 "method": "company", "evidence": None})

    ids = [d.id for d in docs]
    published = {d.id: None for d in docs}
    with session_scope() as s:
        for d_id, ts in s.execute(select(Document.id, Document.published_at).where(Document.id.in_(ids))):
            published[d_id] = ts
        s.execute(delete(DocumentEntity).where(DocumentEntity.document_id.in_(ids)))
        s.execute(delete(DocumentSector).where(DocumentSector.document_id.in_(ids)))
        s.execute(delete(EntitySentiment).where(EntitySentiment.document_id.in_(ids)))
        s.execute(delete(SectorSentiment).where(SectorSentiment.document_id.in_(ids)))
        s.execute(delete(Event).where(Event.document_id.in_([i for i in ids if by_doc[i].source_group != "filing"]),
                                      Event.extraction_method == ExtractionMethod.rule.value))
        if ent_rows:
            s.execute(DocumentEntity.__table__.insert(), ent_rows)
        dedup_sec = list({(r["document_id"], r["sector"]): r for r in sec_rows}.values())
        if dedup_sec:
            s.execute(DocumentSector.__table__.insert(), dedup_sec)
        if es_rows:
            s.execute(EntitySentiment.__table__.insert(), list({(r["document_id"], r["symbol"]): r for r in es_rows}.values()))
        dedup_ss = list({(r["document_id"], r["sector"]): r for r in ss_rows}.values())
        if dedup_ss:
            s.execute(SectorSentiment.__table__.insert(), dedup_ss)
        for r in ev_rows:
            r["event_time"] = published[r["document_id"]]
        if ev_rows:
            s.execute(Event.__table__.insert(), list({(r["document_id"], r["event_type"], r["symbol"]): r
                                                      for r in ev_rows}.values()))
        if typed:
            s.execute(update(Document).where(Document.id.in_(typed)).values(status=DocStatus.typed.value))
        if untyped:
            s.execute(update(Document).where(Document.id.in_(untyped)).values(status=DocStatus.needs_model.value))
        s.execute(update(Document).where(Document.id.in_(ids)).values(analyzed_at=now_utc()))
    ac.documents += len(docs)
    ac.sectors += len(dedup_sec)
    ac.sentiments += len(es_rows)
    ac.media_typed += len(typed)
    ac.ambiguous += len(ambiguous_jobs)


def _resolve_ambiguous(client, jobs, names, links, budget, ac: AnalyzeCounts) -> None:
    for i in range(0, len(jobs), 8):
        if ac.llm_calls >= budget:
            ac.llm_budget_hit = True
            return
        chunk = jobs[i:i + 8]
        inputs = [DisambiguationInput(f"{doc_id}:{k}", a.alias, a.sentence, [(c, names.get(c, c)) for c in a.candidates])
                  for k, (doc_id, a) in enumerate(chunk)]
        try:
            out, res = disambiguate_entities(client, inputs)
        except BudgetExhaustedError:
            ac.llm_budget_hit = True
            return
        except (ValidationFailedError, LLMError) as exc:
            log.warning("disambiguation batch failed: %s", exc)
            continue
        ac.llm_calls += 0 if res.cache_hit else 1
        for inp, (doc_id, _alias) in zip(inputs, chunk, strict=True):
            choice = out.get(inp.id)
            if choice and choice.symbol != "none" and res.method == "llm":
                links[doc_id].append(Mention(choice.symbol, names.get(choice.symbol, choice.symbol),
                                             MentionType.headline, round(CONF_LLM * choice.confidence, 3), True, "llm"))
                ac.llm_resolved += 1


def _llm_sectors(client, docs, sec_rows, ss_rows, budget, ac: AnalyzeCounts) -> None:
    for i in range(0, len(docs), 6):
        if ac.llm_calls >= budget:
            ac.llm_budget_hit = True
            return
        chunk = docs[i:i + 6]
        try:
            out, res = tag_sectors(client, [SectorInput(str(d.id), d.source, f"{d.title}\n{d.snippet or ''}")
                                            for d in chunk])
        except BudgetExhaustedError:
            ac.llm_budget_hit = True
            return
        except (ValidationFailedError, LLMError) as exc:
            log.warning("sector tagging batch failed: %s", exc)
            continue
        ac.llm_calls += 0 if res.cache_hit else 1
        method = "llm" if res.method == "llm" else "mock"
        for d in chunk:
            item = out.get(str(d.id))
            for t in item.sectors if item else []:
                sec_rows.append({"document_id": d.id, "sector": t.sector, "confidence": t.confidence,
                                 "method": method, "evidence": t.evidence[:300] or None})
                score = t.confidence if t.sentiment == "positive" else -t.confidence if t.sentiment == "negative" else 0.0
                ss_rows.append({"document_id": d.id, "sector": t.sector, "label": t.sentiment, "prob": t.confidence,
                                "score": score, "calibrated": False, "method": method, "model_version": None})


def reset_analysis(groups: list[str] | None = None) -> int:
    """Mark documents for re-analysis (after alias or rule changes)."""
    with session_scope() as s:
        q = update(Document).values(analyzed_at=None)
        if groups:
            q = q.where(Document.source_group.in_(groups))
        return s.execute(q).rowcount

