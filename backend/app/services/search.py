"""Hydrates hybrid-search hits (pipeline/search.py) into API results."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentEntity, Event
from app.schemas.api import DocumentOut, SearchHit
from pipeline import search as engine


def search(s: Session, q: str, mode: str, filters: engine.Filters, limit: int, offset: int,
           sort: str = "recent") -> tuple[list[SearchHit], int]:
    hits, total = engine.search(q, mode=mode, filters=filters, limit=limit, offset=offset, sort=sort)
    ids = [h["document_id"] for h in hits]
    if not ids:
        return [], total
    docs = {d.id: d for d in s.scalars(select(Document).where(Document.id.in_(ids)))}
    syms: dict[int, list[str]] = defaultdict(list)
    for did, sym in s.execute(select(DocumentEntity.document_id, DocumentEntity.symbol)
                              .where(DocumentEntity.document_id.in_(ids), DocumentEntity.symbol.is_not(None))
                              .order_by(DocumentEntity.salience.desc())):
        if sym not in syms[did]:
            syms[did].append(sym)
    types: dict[int, list[str]] = defaultdict(list)
    for did, et in s.execute(select(Event.document_id, Event.event_type).where(Event.document_id.in_(ids))):
        if et not in types[did]:
            types[did].append(et)
    out = []
    for h in hits:
        d = docs.get(h["document_id"])
        if d is None:
            continue
        out.append(SearchHit(document=DocumentOut.model_validate(d), score=h["score"],
                             snippet=h["snippet"] or d.snippet, keyword_rank=h["keyword_rank"],
                             semantic_rank=h["semantic_rank"], symbols=syms[d.id][:8], event_types=types[d.id]))
    return out, total
