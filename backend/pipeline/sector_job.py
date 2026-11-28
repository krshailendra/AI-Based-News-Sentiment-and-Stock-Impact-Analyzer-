"""LLM sector tagging + sector sentiment for macro, regulatory and sector news (spec 3b, 6.7).

`analyze` tags these documents with rules and only calls the LLM within a small
per-run budget, so most regulator and macro-media items had sector tags without
a sentiment. This job runs the `tag_sectors` prompt over every such document
that has no LLM sector rows yet (resumable), writes `document_sectors`
(method=llm) and `sector_sentiment` (uncalibrated, method=llm), then refreshes
the stories those documents belong to, so sector-exposed affected stocks and
story sector sentiment pick the tags up.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import delete, exists, select

from app.db import session_scope
from app.enums import SourceGroup
from app.models import Document, DocumentEntity, DocumentSector, SectorSentiment, StoryDocument
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError
from pipeline.llm.tasks import SectorInput, tag_sectors

log = logging.getLogger("sector_job")
BATCH = 6
FOCUS_SALIENCE = 0.5          # same cut as analyze: a media item about one listed company is not macro


@dataclass
class SectorJobCounts:
    candidates: int = 0
    documents: int = 0
    tags: int = 0
    failed_batches: int = 0
    stopped_on_budget: bool = False
    stories_refreshed: int = 0


def candidates(limit: int | None = None) -> list:
    """Regulator items, and media items without a listed focus company, lacking LLM sector rows."""
    with session_scope() as s:
        has_llm = exists().where(DocumentSector.document_id == Document.id, DocumentSector.method == "llm")
        focus = exists().where(DocumentEntity.document_id == Document.id, DocumentEntity.symbol.is_not(None),
                               DocumentEntity.salience >= FOCUS_SALIENCE)
        q = (select(Document.id, Document.source, Document.title, Document.snippet)
             .where(Document.source_group.in_([SourceGroup.regulator.value, SourceGroup.media.value]), ~has_llm)
             .where((Document.source_group == SourceGroup.regulator.value) | ~focus)
             .order_by(Document.published_at.desc()))
        if limit:
            q = q.limit(limit)
        return s.execute(q).all()


def run(limit: int | None = None, client: LLMClient | None = None) -> SectorJobCounts:
    from pipeline.nlp.stories import refresh_stories
    from pipeline.teacher import ModelRotation

    client = client or LLMClient()
    call = ModelRotation(client, prefer=client.settings.groq_model_strong)
    sc = SectorJobCounts()
    docs = candidates(limit)
    sc.candidates = len(docs)
    touched: list[int] = []
    for i in range(0, len(docs), BATCH):
        chunk = docs[i:i + BATCH]
        try:
            out, res = call(tag_sectors, [SectorInput(str(d.id), d.source, f"{d.title}\n{d.snippet or ''}")
                                          for d in chunk])
        except BudgetExhaustedError as exc:
            log.warning("tag-sectors stopped: %s", exc)
            sc.stopped_on_budget = True
            break
        except (ValidationFailedError, LLMError) as exc:
            log.warning("tag-sectors batch failed: %s", exc)
            sc.failed_batches += 1
            continue
        method = "llm" if res.method == "llm" else "mock"
        sec_rows, ss_rows = [], []
        for d in chunk:
            item = out.get(str(d.id))
            for t in {t.sector: t for t in (item.sectors if item else [])}.values():
                sec_rows.append({"document_id": d.id, "sector": t.sector, "confidence": t.confidence,
                                 "method": method, "evidence": (t.evidence or "")[:300] or None})
                score = t.confidence if t.sentiment == "positive" else -t.confidence if t.sentiment == "negative" else 0.0
                ss_rows.append({"document_id": d.id, "sector": t.sector, "label": t.sentiment, "prob": t.confidence,
                                "score": score, "calibrated": False, "method": method, "model_version": res.model})
        ids = [d.id for d in chunk]
        with session_scope() as s:
            # the LLM tags replace rule tags for these documents (an empty answer keeps a marker row out:
            # documents with no sector effect simply have no LLM rows and are retried only if asked)
            if sec_rows:
                tagged = sorted({r["document_id"] for r in sec_rows})
                s.execute(delete(DocumentSector).where(DocumentSector.document_id.in_(tagged),
                                                       DocumentSector.method != "company"))
                for r in sec_rows:        # an LLM tag supersedes a company-derived row for the same sector
                    s.execute(delete(DocumentSector).where(DocumentSector.document_id == r["document_id"],
                                                           DocumentSector.sector == r["sector"]))
                s.execute(delete(SectorSentiment).where(SectorSentiment.document_id.in_(tagged)))
                s.execute(DocumentSector.__table__.insert(), sec_rows)
                s.execute(SectorSentiment.__table__.insert(), ss_rows)
            touched += list(s.scalars(select(StoryDocument.story_id).where(StoryDocument.document_id.in_(ids))))
        sc.documents += len(chunk)
        sc.tags += len(sec_rows)
    touched = sorted(set(touched))
    if touched:
        refresh_stories(touched)
        sc.stories_refreshed = len(touched)
    return sc
