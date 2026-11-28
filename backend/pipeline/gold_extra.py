"""Gold-set queues beyond events and sentiment (spec 8):

  entities   200 documents: which listed companies does the text really mention?
  sector     100 (document, sector) pairs: is the sector affected, and how?
  fusion     200 document pairs near the fusion threshold: same story or not?
  relevance  100 story-stock pairs (incl. sector exposure): how affected is the stock?
  search     15 queries x pooled top results of keyword, semantic and hybrid search

Same queue format as pipeline/gold.py, so labeling/server.py serves them
unchanged. The labeller sees the system's output only where the spec asks for
pre-labels to confirm or fix (entities, sector); for fusion, relevance and
search no suggestion is shown, so the human judgement is not anchored on the
system being measured. Splits: fusion is 50/50 dev/test (dev tunes the
threshold); the others tune nothing and are all test.
"""
from __future__ import annotations

import datetime as dt
import logging
import random
from collections import defaultdict

import numpy as np
from sqlalchemy import select

from app.db import session_scope
from app.models import (
    Document,
    DocumentEntity,
    DocumentSector,
    DocumentText,
    Event,
    SectorSentiment,
    Security,
    StoryAffected,
    StoryDocument,
)
from app.timeutil import to_ist
from pipeline.gold import SEED, QueueReport, _split, _write_queue
from pipeline.nlp.text_extract import text_hash

log = logging.getLogger("gold")
SHOW = 1200                     # characters of each document shown in pair / story views

ENTITY_OPTIONS = ["checked"]
SECTOR_OPTIONS = ["positive", "negative", "neutral", "not_affected"]
FUSION_OPTIONS = ["same_story", "different_story"]
RELEVANCE_OPTIONS = ["strongly_affected", "somewhat_affected", "not_affected"]
SEARCH_OPTIONS = ["relevant", "not_relevant"]

SEARCH_QUERIES = [
    "order win from NTPC",
    "RBI repo rate decision",
    "credit rating downgrade",
    "acquisition of stake in a subsidiary",
    "resignation of chief financial officer",
    "SEBI order imposing penalty",
    "bonus issue and stock split",
    "share buyback offer",
    "fire at manufacturing plant",
    "qualified institutional placement to raise funds",
    "statutory auditor resignation",
    "Reliance Industries quarterly results",
    "defence order from Ministry of Defence",
    "capacity expansion capex plan",
    "merger scheme approved by NCLT",
]


def _ist(ts: dt.datetime) -> str:
    return to_ist(ts).strftime("%d %b %Y %H:%M")


def _bodies(ids: list[int]) -> dict[int, str]:
    with session_scope() as s:
        texts = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                               .where(DocumentText.document_id.in_(ids), DocumentText.text.is_not(None))).all())
        snippets = dict(s.execute(select(Document.id, Document.snippet).where(Document.id.in_(ids))).all())
    return {i: (texts.get(i) or snippets.get(i) or "") for i in ids}


def _doc_rows(ids: list[int]) -> dict[int, object]:
    with session_scope() as s:
        return {r.id: r for r in s.execute(select(Document.id, Document.source, Document.title, Document.published_at,
                                                  Document.filer_symbol, Document.url)
                                           .where(Document.id.in_(ids))).all()}


def _block(label: str, d, body: str) -> str:  # noqa: ANN001
    return f"{label} · {d.source} · {_ist(d.published_at)} IST\n{d.title}\n\n{body[:SHOW].strip()}"


# -- entities ---------------------------------------------------------------------------------
def build_entities_queue(n: int = 200, media_share: int = 100) -> QueueReport:
    rng = random.Random(SEED + 2)
    with session_scope() as s:
        media = [r[0] for r in s.execute(select(Document.id).where(Document.source_group.in_(["media", "regulator"]),
                                                                   Document.analyzed_at.is_not(None)))]
        # filings whose text names a company other than the filer: those are the hard cases
        multi = [r[0] for r in s.execute(select(DocumentEntity.document_id).where(
            DocumentEntity.mention_type != "filer", DocumentEntity.symbol.is_not(None)).distinct().limit(20000))]
        plain = [r[0] for r in s.execute(select(Event.document_id).where(Event.event_type != "routine")
                                         .distinct().limit(20000))]
    rng.shuffle(media), rng.shuffle(multi), rng.shuffle(plain)
    picked = media[:media_share]
    rest = n - len(picked)
    seen = set(picked)
    picked += [d for d in multi if d not in seen][:rest // 2]
    seen = set(picked)
    picked += [d for d in plain if d not in seen][:n - len(picked)]
    docs, bodies = _doc_rows(picked), _bodies(picked)
    with session_scope() as s:
        ents = defaultdict(list)
        for doc_id, sym, org, mt in s.execute(select(DocumentEntity.document_id, DocumentEntity.symbol,
                                                     DocumentEntity.org_name, DocumentEntity.mention_type)
                                              .where(DocumentEntity.document_id.in_(picked))):
            ents[doc_id].append((sym, org, mt))
    items = []
    for doc_id in picked:
        d = docs.get(doc_id)
        if d is None:
            continue
        listed = sorted({sym for sym, _, _ in ents[doc_id] if sym})
        unlisted = sorted({org for sym, org, _ in ents[doc_id] if not sym})
        iid = f"doc:{doc_id}"
        items.append({
            "item_id": iid, "task": "entities", "split": "test", "source": d.source, "symbol": d.filer_symbol,
            "title": d.title, "published_ist": _ist(d.published_at), "text": bodies.get(doc_id, "")[:3500],
            "text_hash": text_hash(f"{d.title}\n{bodies.get(doc_id, '')}"),
            "question": "Listed companies mentioned",
            "instructions": ("Edit the list so it holds exactly the NSE symbols of the listed Indian companies this "
                             "text mentions (comma-separated). Remove wrong ones, add missing ones, then press Enter. "
                             "Leave it empty if no listed company is mentioned."),
            "context": f"System found: {', '.join(listed) or 'none'}"
                       + (f" · unlisted names: {', '.join(unlisted[:6])}" if unlisted else ""),
            "prelabel": "checked", "prelabel_method": "system", "options": ENTITY_OPTIONS,
            "fields": {"companies": ", ".join(listed)}, "predicted": listed,
        })
    path = _write_queue("entities", items, f"{media_share} media/regulator items + filings naming another company "
                                           "+ random non-routine filings; all test (nothing is tuned on it)")
    return QueueReport("entities", len(items), len(items), path)


# -- sector tagging + sector sentiment ---------------------------------------------------------------
def build_sector_queue(n: int = 100) -> QueueReport:
    rng = random.Random(SEED + 3)
    with session_scope() as s:
        rows = s.execute(select(DocumentSector.document_id, DocumentSector.sector, DocumentSector.method,
                                DocumentSector.evidence)
                         .join(Document, Document.id == DocumentSector.document_id)
                         .where(DocumentSector.method != "company",
                                Document.source_group.in_(["media", "regulator"]))).all()
        sent = {(r.document_id, r.sector): r.label for r in s.execute(
            select(SectorSentiment.document_id, SectorSentiment.sector, SectorSentiment.label))}
    by_method = defaultdict(list)
    for r in rows:
        by_method[r.method].append(r)
    picked = []
    for _, members in sorted(by_method.items()):
        rng.shuffle(members)
        picked += members[:n // max(1, len(by_method))]
    left = [r for r in rows if r not in picked]
    rng.shuffle(left)
    picked = (picked + left)[:n]
    ids = sorted({r.document_id for r in picked})
    docs, bodies = _doc_rows(ids), _bodies(ids)
    items = []
    for r in picked:
        d = docs[r.document_id]
        iid = f"doc:{r.document_id}|sec:{r.sector}"
        pre = sent.get((r.document_id, r.sector))
        items.append({
            "item_id": iid, "task": "sector", "split": "test", "source": d.source, "symbol": None,
            "title": d.title, "published_ist": _ist(d.published_at), "text": bodies.get(r.document_id, "")[:3500],
            "text_hash": text_hash(f"{d.title}\n{bodies.get(r.document_id, '')}|{r.sector}"),
            "sector": r.sector, "question": f"Effect on the {r.sector} sector",
            "instructions": ("Would listed companies in this sector be affected by this news, and which way? Pick "
                             "not affected if the text gives no concrete reason. Add sectors the system missed "
                             "(comma-separated) in the field below, if any."),
            "context": f"Tagged by {r.method}" + (f" · evidence: “{r.evidence}”" if r.evidence else ""),
            "prelabel": pre, "prelabel_method": r.method if pre else None, "options": SECTOR_OPTIONS,
            "fields": {"missed_sectors": ""}, "tag_method": r.method,
        })
    path = _write_queue("sector", items, "media/regulator (document, sector) tags, equal share per tagging method "
                                         "(rule / llm); all test")
    return QueueReport("sector", len(items), sum(1 for i in items if i["prelabel"]), path)


# -- story fusion pairs ---------------------------------------------------------------------------------
def build_fusion_queue(n: int = 200, since: dt.date = dt.date(2025, 6, 1), window_h: int = 48) -> QueueReport:
    from pipeline.nlp.embeddings import EmbeddingStore, fusion_text
    from pipeline.nlp.stories import load_docs
    from pipeline.prices.calendar import TradingCalendar

    rng = random.Random(SEED + 4)
    docs = load_docs(TradingCalendar.from_parquet(), since=dt.datetime.combine(since, dt.time(), dt.UTC))
    by_company = defaultdict(list)
    for d in docs:
        for c in d.companies:
            by_company[c].append(d)
    win = dt.timedelta(hours=window_h)
    pairs: dict[tuple[int, int], tuple] = {}
    media = [d for d in docs if d.group != "filing"]
    filings = [d for d in docs if d.group == "filing"]
    rng.shuffle(filings)
    for anchor in media + filings[:6000]:
        for c in anchor.companies:
            for other in by_company[c]:
                if other.id != anchor.id and abs(other.published - anchor.published) <= win:
                    key = (min(anchor.id, other.id), max(anchor.id, other.id))
                    pairs.setdefault(key, (anchor, other) if anchor.id < other.id else (other, anchor))
    store = EmbeddingStore()
    need = {d.id: fusion_text(d.title, d.body) for pr in pairs.values() for d in pr if not store.has(d.id)}
    if need:
        store.add(need)
    scored = []
    for (a_id, b_id), (a, b) in pairs.items():
        va, vb = store.get([a_id, b_id])
        sim = float(va @ vb / (np.linalg.norm(va) * np.linalg.norm(vb) + 1e-9))
        scored.append((sim, a, b))
    # near the threshold: equal draws from four similarity bands, half of them involving media
    bands = [(0.45, 0.55), (0.55, 0.65), (0.65, 0.75), (0.75, 0.88)]
    picked = []
    for lo, hi in bands:
        band = [x for x in scored if lo <= x[0] < hi]
        with_media = [x for x in band if x[1].group != "filing" or x[2].group != "filing"]
        only_f = [x for x in band if x[1].group == "filing" and x[2].group == "filing"]
        rng.shuffle(with_media), rng.shuffle(only_f)
        quota = n // len(bands)
        take = with_media[:quota // 2]
        take += only_f[:quota - len(take)]
        take += with_media[quota // 2:quota // 2 + (quota - len(take))]
        picked += take
    ids = sorted({d.id for _, a, b in picked for d in (a, b)})
    rows = _doc_rows(ids)
    with session_scope() as s:
        story_of = dict(s.execute(select(StoryDocument.document_id, StoryDocument.story_id)
                                  .where(StoryDocument.document_id.in_(ids))).all())
    items = []
    for sim, a, b in picked:
        iid = f"pair:{a.id}-{b.id}"
        ra, rb = rows[a.id], rows[b.id]
        items.append({
            "item_id": iid, "task": "fusion", "split": _split(iid), "source": f"{ra.source}+{rb.source}",
            "symbol": ", ".join(sorted(a.companies & b.companies)), "title": "Are these two documents about the same story?",
            "published_ist": None, "text": _block("A", ra, a.body) + "\n\n" + "─" * 40 + "\n\n" + _block("B", rb, b.body),
            "text_hash": text_hash(f"{a.id}-{b.id}"), "question": "Same story?",
            "instructions": ("Same story = the same underlying event or announcement (e.g. a filing and the news "
                             "article about it, or two articles on the same deal). Two different events of the same "
                             "company are different stories."),
            "context": None, "prelabel": None, "prelabel_method": None, "options": FUSION_OPTIONS,
            "doc_a": a.id, "doc_b": b.id, "similarity": round(sim, 4),
            "system_same": story_of.get(a.id) is not None and story_of.get(a.id) == story_of.get(b.id),
        })
    path = _write_queue("fusion", items, f"pairs sharing a company within ±{window_h} h since {since}, equal draws "
                                         "from similarity bands 0.45-0.88, half involving media; 50/50 dev/test")
    return QueueReport("fusion", len(items), 0, path)


# -- affected-stock relevance ---------------------------------------------------------------------------
def build_relevance_queue(n: int = 100, sector_share: int = 30) -> QueueReport:
    rng = random.Random(SEED + 5)
    with session_scope() as s:
        rows = s.execute(select(StoryAffected.story_id, StoryAffected.symbol, StoryAffected.link_kind,
                                StoryAffected.relevance, StoryAffected.via_sector)
                         .where(StoryAffected.symbol.is_not(None))).all()
        names = {r.symbol: (r.name, r.industry) for r in s.execute(select(Security.symbol, Security.name,
                                                                          Security.industry))}
    sector = [r for r in rows if r.link_kind == "sector_exposed"]
    direct = [r for r in rows if r.link_kind == "direct"]
    rng.shuffle(sector)
    picked = sector[:sector_share]
    # direct links: spread across relevance bands so low-relevance links are tested too
    bands = defaultdict(list)
    for r in direct:
        bands[min(4, int(r.relevance * 5))].append(r)
    per = max(1, (n - len(picked)) // max(1, len(bands)))
    for _, members in sorted(bands.items()):
        rng.shuffle(members)
        picked += members[:per]
    rest = [r for r in direct if r not in picked]
    rng.shuffle(rest)
    picked = (picked + rest)[:n]
    sids = sorted({r.story_id for r in picked})
    with session_scope() as s:
        members = defaultdict(list)
        for sid, did in s.execute(select(StoryDocument.story_id, StoryDocument.document_id)
                                  .where(StoryDocument.story_id.in_(sids))):
            members[sid].append(did)
    all_ids = sorted({d for ds in members.values() for d in ds})
    docs, bodies = _doc_rows(all_ids), _bodies(all_ids)
    items = []
    for r in picked:
        ds = sorted((docs[d] for d in members[r.story_id] if d in docs), key=lambda d: d.published_at)[:4]
        text = ("\n\n" + "─" * 40 + "\n\n").join(_block(f"Document {k + 1}", d, bodies.get(d.id, ""))
                                                for k, d in enumerate(ds))
        name, industry = names.get(r.symbol, (r.symbol, None))
        iid = f"story:{r.story_id}|sym:{r.symbol}"
        items.append({
            "item_id": iid, "task": "relevance", "split": "test", "source": ds[0].source if ds else "",
            "symbol": r.symbol, "title": f"{name} ({r.symbol})" + (f" · {industry}" if industry else ""),
            "published_ist": _ist(ds[0].published_at) if ds else None, "text": text,
            "text_hash": text_hash(iid), "question": "How affected is this stock by the story?",
            "instructions": ("Judge from the story text: strongly = the story is mainly about this company or directly "
                             "changes its business; somewhat = an indirect or minor effect (e.g. a peer or sector "
                             "move); not affected = no plausible effect on this stock."),
            "context": "Linked " + ("directly (named in the story)" if r.link_kind == "direct"
                                    else f"through sector exposure ({r.via_sector})"),
            "prelabel": None, "prelabel_method": None, "options": RELEVANCE_OPTIONS,
            "story_id": r.story_id, "link_kind": r.link_kind,
        })
    path = _write_queue("relevance", items, f"{sector_share} sector-exposed links + direct links spread across "
                                            "relevance bands; system relevance hidden from the labeller; all test")
    return QueueReport("relevance", len(items), 0, path)


# -- search ---------------------------------------------------------------------------------------------
def build_search_queue(top: int = 5) -> QueueReport:
    from pipeline.search import search

    items = []
    for k, q in enumerate(SEARCH_QUERIES):
        pool: list[int] = []
        for mode in ("hybrid", "keyword", "semantic"):
            hits, _ = search(q, mode=mode, limit=top)
            pool += [h["document_id"] for h in hits if h["document_id"] not in pool]
        docs, bodies = _doc_rows(pool), _bodies(pool)
        for did in pool:
            d = docs.get(did)
            if d is None:
                continue
            iid = f"q:{k}|doc:{did}"
            items.append({
                "item_id": iid, "task": "search", "split": "test", "source": d.source, "symbol": d.filer_symbol,
                "title": d.title, "published_ist": _ist(d.published_at), "text": bodies.get(did, "")[:2500],
                "text_hash": text_hash(iid), "question": f"Relevant to the search “{q}”?",
                "instructions": "Relevant = a user who typed this query would want to see this document.",
                "context": f"Query {k + 1} of {len(SEARCH_QUERIES)}: “{q}”",
                "prelabel": None, "prelabel_method": None, "options": SEARCH_OPTIONS,
                "query_index": k, "query": q, "document_id": did,
            })
    path = _write_queue("search", items, f"{len(SEARCH_QUERIES)} fixed queries; pooled top {top} of hybrid, keyword "
                                         "and semantic search (shown in random-free pool order); all test")
    return QueueReport("search", len(items), 0, path)
