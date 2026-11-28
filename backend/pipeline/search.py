"""Hybrid search (spec 5, 6.11): SQLite FTS5 keyword search + bge-small semantic
search, merged by reciprocal rank fusion, with filters.

Index body: filings use their extracted attachment text (public disclosures);
media and regulator items use the <=300-character snippet only.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass

import numpy as np
from sqlalchemy import case, func, select, text

from app.db import session_scope
from app.models import Document, DocumentEntity, DocumentSector, EntitySentiment, Event
from pipeline.nlp.embeddings import EmbeddingStore, embed, fusion_text
from pipeline.nlp.embeddings import available as embeddings_available

log = logging.getLogger("search")
RRF_K = 60
CANDIDATES = 300
INDEX_TEXT_CHARS = 4000
_TOKEN = re.compile(r"[A-Za-z0-9&]+")


def fts_query(q: str) -> str | None:
    """User input -> safe FTS5 query: quoted terms, AND-ed. No FTS syntax passes through."""
    terms = [t for t in _TOKEN.findall(q) if len(t) > 1 or t.isdigit()]
    return " ".join(f'"{t}"' for t in terms[:12]) or None


def index_documents(batch: int = 5000) -> int:
    """Add unindexed documents to FTS5 (and re-index filings whose text arrived later)."""
    n = 0
    with session_scope() as s:
        conn = s.connection()
        while True:
            rows = conn.execute(text(
                "SELECT d.id, d.title, d.snippet, d.source_group, t.text FROM documents d "
                "LEFT JOIN document_texts t ON t.document_id = d.id "
                "WHERE d.id NOT IN (SELECT rowid FROM documents_fts) LIMIT :n"), {"n": batch}).all()
            if not rows:
                break
            conn.execute(text("INSERT INTO documents_fts(rowid, title, body) VALUES (:id, :title, :body)"),
                         [{"id": r.id, "title": r.title,
                           "body": ((r.text or "")[:INDEX_TEXT_CHARS] if r.source_group == "filing" and r.text
                                    else (r.snippet or ""))} for r in rows])
            n += len(rows)
        stale = conn.execute(text(
            "SELECT t.document_id, d.title, t.text FROM document_texts t JOIN documents d ON d.id = t.document_id "
            "JOIN documents_fts f ON f.rowid = t.document_id WHERE t.text IS NOT NULL AND d.source_group = 'filing' "
            "AND length(f.body) < 50")).all()
        for r in stale:
            conn.execute(text("DELETE FROM documents_fts WHERE rowid = :id"), {"id": r.document_id})
            conn.execute(text("INSERT INTO documents_fts(rowid, title, body) VALUES (:id, :t, :b)"),
                         {"id": r.document_id, "t": r.title, "b": r.text[:INDEX_TEXT_CHARS]})
    return n


def embed_documents(batch: int = 20000) -> int:
    """Embeddings for semantic search (same vectors as story fusion). Filings typed only
    as `routine` (trading-window closures, newspaper ads, ...) are left to keyword
    search: they are ~60% of filings and would crowd out the useful neighbours."""
    store = EmbeddingStore()
    with session_scope() as s:
        routine_only = (select(Event.document_id).group_by(Event.document_id)
                        .having(func.sum(case((Event.event_type == "routine", 0), else_=1)) == 0))
        rows = s.execute(select(Document.id, Document.title, Document.snippet)
                         .where(~((Document.source_group == "filing") & Document.id.in_(routine_only)))).all()
    todo = {r.id: fusion_text(r.title, r.snippet) for r in rows if not store.has(r.id)}
    done = 0
    items = list(todo.items())
    for i in range(0, len(items), batch):
        done += store.add(dict(items[i:i + batch]))
        log.info("embedded %d / %d", done, len(items))
    return done


@dataclass
class Filters:
    symbol: str | None = None
    sector: str | None = None
    event_type: str | None = None
    sentiment: str | None = None
    source: str | None = None          # source or source group (filing | media | regulator)
    date_from: dt.date | None = None
    date_to: dt.date | None = None

    def active(self) -> bool:
        return any(v is not None for v in vars(self).values())


def _allowed(f: Filters) -> set[int] | None:
    if not f.active():
        return None
    with session_scope() as s:
        q = select(Document.id)
        if f.source:
            q = q.where((Document.source == f.source) | (Document.source_group == f.source))
        if f.date_from:
            q = q.where(Document.published_at >= dt.datetime.combine(f.date_from, dt.time.min, tzinfo=dt.UTC))
        if f.date_to:
            q = q.where(Document.published_at < dt.datetime.combine(f.date_to + dt.timedelta(days=1), dt.time.min,
                                                                    tzinfo=dt.UTC))
        if f.symbol:
            q = q.where(Document.id.in_(select(DocumentEntity.document_id).where(DocumentEntity.symbol == f.symbol)))
        if f.sector:
            q = q.where(Document.id.in_(select(DocumentSector.document_id).where(DocumentSector.sector == f.sector)))
        if f.event_type:
            q = q.where(Document.id.in_(select(Event.document_id).where(Event.event_type == f.event_type)))
        if f.sentiment:
            sub = select(EntitySentiment.document_id).where(EntitySentiment.label == f.sentiment)
            if f.symbol:
                sub = sub.where(EntitySentiment.symbol == f.symbol)
            q = q.where(Document.id.in_(sub))
        return set(s.scalars(q))


def keyword(q: str, allowed: set[int] | None) -> list[tuple[int, float, str]]:
    query = fts_query(q)
    if not query:
        return []
    with session_scope() as s:
        rows = s.connection().execute(text(
            "SELECT rowid, bm25(documents_fts) AS score, snippet(documents_fts, -1, '[', ']', '…', 14) AS snip "
            "FROM documents_fts WHERE documents_fts MATCH :q ORDER BY score LIMIT :n"),
            {"q": query, "n": CANDIDATES * (5 if allowed is not None else 1)}).all()
    return [(r.rowid, float(r.score), r.snip) for r in rows if allowed is None or r.rowid in allowed][:CANDIDATES]


_store: EmbeddingStore | None = None


def semantic(q: str, allowed: set[int] | None) -> list[tuple[int, float]]:
    global _store
    if _store is None:
        _store = EmbeddingStore()
    if not _store.has_any():
        return []
    ids, sims = _store.similarity(embed([q])[0])
    if allowed is not None:
        mask = np.fromiter((i in allowed for i in ids), dtype=bool, count=len(ids))
        sims = np.where(mask, sims, -np.inf)
    top = np.argsort(-sims)[:CANDIDATES]
    return [(ids[i], float(sims[i])) for i in top if np.isfinite(sims[i])]


RECENT_SEM_TOP = 50          # "newest first": closest-meaning matches kept, at most this many ...
RECENT_SEM_MARGIN = 0.08     # ... and within this cosine distance of the best match for the query


def search(q: str, mode: str = "hybrid", filters: Filters | None = None, limit: int = 20,
           offset: int = 0, sort: str = "recent") -> tuple[list[dict], int]:
    """Returns ([{document_id, score, snippet, keyword_rank, semantic_rank}], total).
    sort="relevance": reciprocal-rank fusion of keyword and semantic ranks (best match first).
    sort="recent": the matching set, newest first. Every keyword match contains the query words; for
    meaning matches only the closest ones count (semantic search always returns its nearest
    neighbours, however weak, and a date sort would otherwise float weak recent ones to the top)."""
    filters = filters or Filters()
    allowed = _allowed(filters)
    if mode != "keyword" and not embeddings_available():
        mode = "keyword"            # lite deployment: no embedder; /api/health reports semantic_search=false
    kw = keyword(q, allowed) if mode in ("keyword", "hybrid") else []
    sem: list[tuple[int, float]] = []
    if mode == "semantic":
        sem = semantic(q, allowed)
    elif mode == "hybrid":
        try:
            sem = semantic(q, allowed)
        except Exception as exc:  # noqa: BLE001 - embedder offline or still downloading: keyword still answers
            log.warning("semantic half of hybrid search unavailable (%s); keyword results only", exc)
    scores: dict[int, float] = {}
    snippets = {d: snip for d, _, snip in kw}
    kw_rank = {d: r for r, (d, _, _) in enumerate(kw, 1)}
    sem_rank = {d: r for r, (d, _) in enumerate(sem, 1)}
    for d, r in kw_rank.items():
        scores[d] = scores.get(d, 0.0) + 1.0 / (RRF_K + r)
    for d, r in sem_rank.items():
        scores[d] = scores.get(d, 0.0) + 1.0 / (RRF_K + r)
    ranked = sorted(scores, key=lambda d: -scores[d])
    if sort == "recent":
        if sem:
            best = sem[0][1]
            close = {d for d, sim in sem[:RECENT_SEM_TOP] if sim >= best - RECENT_SEM_MARGIN}
            ranked = [d for d in ranked if d in kw_rank or d in close]
        with session_scope() as s:
            when: dict[int, dt.datetime] = {}
            for i in range(0, len(ranked), 900):
                when.update(s.execute(select(Document.id, Document.published_at)
                                      .where(Document.id.in_(ranked[i:i + 900]))).all())
        ranked.sort(key=lambda d: (when.get(d) or dt.datetime.min, scores[d]), reverse=True)
    page = ranked[offset:offset + limit]
    return ([{"document_id": d, "score": round(scores[d], 6), "snippet": snippets.get(d),
              "keyword_rank": kw_rank.get(d), "semantic_rank": sem_rank.get(d)} for d in page], len(ranked))

