"""Gold-set queues for the labelling tool (spec 8, guideline 15).

A queue is data/gold/queue/<task>.jsonl: stratified samples, each with the
text to show, the LLM pre-label and a fixed dev/test split. The human's
decisions go to data/gold/<task>.jsonl (written by labeling/server.py).
Gold labels are human-confirmed; raw LLM labels are never gold.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import random
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from app.config import DATA_DIR
from app.db import session_scope
from app.enums import EventType, Source
from app.models import Document, DocumentEntity, DocumentText, Event, Security
from app.timeutil import to_ist
from pipeline.ingest.http import PoliteClient
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError
from pipeline.llm.tasks import (
    ClassifyInput,
    SentimentInput,
    classify_events,
    extract_fields,
    teacher_label_sentiment,
)
from pipeline.nlp.text_extract import fetch_and_extract, pdf_cache_path, text_hash
from pipeline.teacher import mark_target

log = logging.getLogger("gold")

GOLD_DIR = DATA_DIR / "gold"
QUEUE_DIR = GOLD_DIR / "queue"
SEED = 20240101
DISPLAY_CHARS = 3500
EVENT_OPTIONS = [e.value for e in EventType] + ["none"]
SENTIMENT_OPTIONS = ["positive", "negative", "neutral"]
FIELD_TYPES = {"acquisition", "merger", "divestment", "management_change"}   # spec 4b, 4c field accuracy


def gold_ids(task: str) -> set[str]:
    """Item ids already in a gold queue (excluded from training data)."""
    path = QUEUE_DIR / f"{task}.jsonl"
    if not path.exists():
        return set()
    return {json.loads(line)["item_id"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def _write_queue(task: str, items: list[dict], method: str) -> Path:
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    path = QUEUE_DIR / f"{task}.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False, default=str) + "\n")
    meta = {"task": task, "items": len(items), "built_at": dt.datetime.now(dt.UTC).isoformat(),
            "sampling": method, "seed": SEED,
            "split": {s: sum(1 for i in items if i["split"] == s) for s in ("dev", "test")}}
    (QUEUE_DIR / f"{task}.meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return path


def _split(item_id: str) -> str:
    """Deterministic 50/50 dev/test split by item id hash."""
    return "dev" if int(hashlib.sha256(item_id.encode()).hexdigest(), 16) % 2 == 0 else "test"


def _ensure_texts(doc_rows: list) -> dict[int, str]:
    """Extract attachment text for sampled filings that do not have it yet."""
    with session_scope() as s:
        have = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                              .where(DocumentText.document_id.in_([r.id for r in doc_rows]))).all())
    missing = [r for r in doc_rows if r.id not in have and r.attachment_url]
    if missing:
        with PoliteClient(warm_nse=True) as client:
            for r in missing:
                ext = fetch_and_extract(client, r.attachment_url, pdf_cache_path(r.source_id, r.published_at, r.attachment_url))
                with session_scope() as s:
                    s.add(DocumentText(document_id=r.id, status=ext.status.value, method="pdf", pages=ext.pages,
                                       chars=ext.chars, text=ext.text, error=ext.error))
                have[r.id] = ext.text
    return {k: v for k, v in have.items() if v}


@dataclass
class QueueReport:
    task: str
    items: int
    prelabelled: int
    path: Path


def build_events_queue(n_filings: int = 300, min_per_type: int = 8, client: LLMClient | None = None,
                       n_media: int = 150) -> QueueReport:
    """Filings stratified by rule-assigned type (incl. untyped) and year; rare
    types get at least `min_per_type` where available. Plus `n_media` media and
    regulator documents, stratified the same way (spec 8: 300 + 150)."""
    rng = random.Random(SEED)
    with session_scope() as s:
        rows = s.execute(
            select(Document.id, Document.source, Document.source_id, Document.category, Document.title,
                   Document.published_at, Document.attachment_url, Document.filer_symbol, Event.event_type)
            .outerjoin(Event, Event.document_id == Document.id)
            .where(Document.source == Source.nse_announcement.value)).all()
    strata: dict[str, list] = defaultdict(list)
    seen: set[int] = set()
    for r in rows:
        if r.id in seen:
            continue
        seen.add(r.id)
        strata[r.event_type or "untyped"].append(r)
    picked: list = []
    for _, members in sorted(strata.items()):
        rng.shuffle(members)
        picked.extend(members[:min_per_type])
    rest = [r for members in strata.values() for r in members[min_per_type:]]
    rng.shuffle(rest)
    picked.extend(rest[:max(0, n_filings - len(picked))])
    picked = picked[:n_filings]
    texts = _ensure_texts(picked)
    with session_scope() as s:
        mrows = s.execute(
            select(Document.id, Document.source, Document.source_id, Document.category, Document.title,
                   Document.published_at, Document.attachment_url, Document.filer_symbol, Event.event_type,
                   Document.snippet)
            .outerjoin(Event, Event.document_id == Document.id)
            .where(Document.source_group.in_(["media", "regulator"]))).all()
    mstrata: dict[str, list] = defaultdict(list)
    mseen: set[int] = set()
    for r in mrows:
        if r.id not in mseen:
            mseen.add(r.id)
            mstrata[r.event_type or "untyped"].append(r)
    mpicked: list = []
    for _, members in sorted(mstrata.items()):
        rng.shuffle(members)
        mpicked.extend(members[:min_per_type])
    mrest = [r for members in mstrata.values() for r in members[min_per_type:]]
    rng.shuffle(mrest)
    mpicked = (mpicked + mrest)[:n_media]
    texts.update({r.id: r.snippet or "" for r in mpicked})
    picked = picked + mpicked

    client = client or LLMClient()
    from pipeline.teacher import ModelRotation
    call = ModelRotation(client)
    prelabels: dict[str, tuple] = {}
    inputs = [ClassifyInput(f"doc:{r.id}", r.source, r.category, r.title, texts.get(r.id, "")) for r in picked]
    for i in range(0, len(inputs), 8):
        try:
            out, res = call(classify_events, inputs[i:i + 8])
            prelabels.update({k: (v.event_type, res.method) for k, v in out.items()})
        except (BudgetExhaustedError, ValidationFailedError, LLMError) as exc:
            log.warning("gold prelabel batch skipped: %s", exc)

    items = []
    for r in picked:
        iid = f"doc:{r.id}"
        body = texts.get(r.id, "")
        pre = prelabels.get(iid)
        item = {"item_id": iid, "task": "events", "split": _split(iid), "source": r.source, "symbol": r.filer_symbol,
                "category": r.category, "title": r.title, "published_ist": to_ist(r.published_at).strftime("%d %b %Y %H:%M"),
                "text": body[:DISPLAY_CHARS], "text_hash": text_hash(f"{r.title}\n{body}"),
                "rule_label": r.event_type, "prelabel": pre[0] if pre else None,
                "prelabel_method": pre[1] if pre else None, "options": EVENT_OPTIONS, "fields": None}
        if pre and pre[0] in FIELD_TYPES and body:
            try:
                ef = extract_fields(client, pre[0], r.title, body)
                item["fields"] = ef.fields.model_dump(mode="json")
            except (BudgetExhaustedError, ValidationFailedError, LLMError) as exc:
                log.warning("gold field prelabel skipped for %s: %s", iid, exc)
        items.append(item)
    path = _write_queue("events", items, f"{n_filings} filings + {n_media} media/regulator documents, each "
                                         f"stratified by rule type (min {min_per_type}/type) + random fill")
    return QueueReport("events", len(items), sum(1 for i in items if i["prelabel"]), path)


def build_sentiment_queue(n_pairs: int = 300, client: LLMClient | None = None, n_media: int = 110) -> QueueReport:
    """(filing, filer) pairs stratified by event type, plus `n_media` (media or
    regulator document, linked company) pairs (spec 8: 300 pairs, >= 100 media)."""
    rng = random.Random(SEED + 1)
    with session_scope() as s:
        rows = s.execute(
            select(Document.id, Document.source, Document.source_id, Document.title, Document.published_at,
                   Document.attachment_url, Document.filer_symbol, Security.name, Event.event_type)
            .join(Event, Event.document_id == Document.id)
            .join(Security, Security.symbol == Document.filer_symbol)
            .where(Event.event_type.not_in([EventType.routine.value, EventType.board_meeting_notice.value]))).all()
    by_type: dict[str, list] = defaultdict(list)
    for r in rows:
        by_type[r.event_type].append(r)
    per = max(1, n_pairs // max(1, len(by_type)))
    picked = []
    for _, members in sorted(by_type.items()):
        rng.shuffle(members)
        picked.extend(members[:per])
    leftovers = [r for members in by_type.values() for r in members[per:]]
    rng.shuffle(leftovers)
    picked = (picked + leftovers)[:max(0, n_pairs - n_media)]
    texts = _ensure_texts(picked)
    with session_scope() as s:
        mrows = list(s.execute(
            select(Document.id, Document.source, Document.source_id, Document.title, Document.published_at,
                   Document.attachment_url, DocumentEntity.symbol.label("filer_symbol"), Security.name,
                   Document.snippet)
            .join(DocumentEntity, DocumentEntity.document_id == Document.id)
            .join(Security, Security.symbol == DocumentEntity.symbol)
            .where(Document.source_group.in_(["media", "regulator"]), DocumentEntity.salience >= 0.5)).all())
    rng.shuffle(mrows)
    mpicked = mrows[:n_media]
    texts.update({r.id: r.snippet or "" for r in mpicked})
    event_of = {r.id: r.event_type for r in picked}
    picked = picked + mpicked

    client = client or LLMClient()
    from pipeline.teacher import ModelRotation
    call = ModelRotation(client)
    inputs, prelabels = [], {}
    for r in picked:
        body = f"{r.title}\n{texts.get(r.id, '')}"
        inputs.append(SentimentInput(f"doc:{r.id}|sym:{r.filer_symbol}", r.name, mark_target(body, r.name, r.filer_symbol)))
    for i in range(0, len(inputs), 8):
        try:
            out, res = call(teacher_label_sentiment, inputs[i:i + 8])
            prelabels.update({k: (v.label, res.method, v.evidence) for k, v in out.items()})
        except (BudgetExhaustedError, ValidationFailedError, LLMError) as exc:
            log.warning("gold sentiment prelabel batch skipped: %s", exc)
    items = []
    for r, inp in zip(picked, inputs, strict=True):
        pre = prelabels.get(inp.id)
        items.append({"item_id": inp.id, "task": "sentiment", "split": _split(inp.id), "source": r.source,
                      "symbol": r.filer_symbol, "target": r.name, "event_type": event_of.get(r.id), "title": r.title,
                      "published_ist": to_ist(r.published_at).strftime("%d %b %Y %H:%M"),
                      "text": inp.text[:DISPLAY_CHARS], "text_hash": text_hash(inp.text),
                      "prelabel": pre[0] if pre else None, "prelabel_method": pre[1] if pre else None,
                      "prelabel_evidence": pre[2] if pre else None, "options": SENTIMENT_OPTIONS})
    path = _write_queue("sentiment", items, f"{n_pairs - n_media} (filing, filer) pairs stratified by event type + "
                                            f"{n_media} random (media/regulator document, linked company) pairs")
    return QueueReport("sentiment", len(items), sum(1 for i in items if i["prelabel"]), path)



def fill_prelabels(task: str, client: LLMClient | None = None) -> QueueReport:
    """Add missing LLM pre-labels (and, for events, field pre-fills) to an existing queue,
    only for items that have no human decision yet. Resumable: run again after the Groq
    daily quota resets. Items, ids and splits are unchanged."""
    from pipeline.llm.tasks import FIELDS_BY_TYPE
    from pipeline.teacher import ModelRotation

    path = QUEUE_DIR / f"{task}.jsonl"
    items = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    decided = set()
    gold_path = GOLD_DIR / f"{task}.jsonl"
    if gold_path.exists():
        decided = {json.loads(x)["item_id"] for x in gold_path.read_text(encoding="utf-8").splitlines() if x.strip()}
    todo = [i for i in items if i["item_id"] not in decided and not i.get("prelabel")]
    client = client or LLMClient()
    call = ModelRotation(client)
    stop = False
    for k in range(0, len(todo), 8):
        chunk = todo[k:k + 8]
        try:
            if task == "events":
                out, res = call(classify_events, [ClassifyInput(i["item_id"], i["source"], i.get("category"),
                                                                i["title"], i.get("text", "")) for i in chunk])
                for i in chunk:
                    if i["item_id"] in out:
                        i["prelabel"], i["prelabel_method"] = out[i["item_id"]].event_type, res.method
            elif task == "sentiment":
                out, res = call(teacher_label_sentiment, [SentimentInput(i["item_id"], i["target"], i["text"])
                                                          for i in chunk])
                for i in chunk:
                    if i["item_id"] in out:
                        v = out[i["item_id"]]
                        i["prelabel"], i["prelabel_method"], i["prelabel_evidence"] = v.label, res.method, v.evidence
            else:
                raise ValueError(f"no LLM pre-labels for task {task}")
        except BudgetExhaustedError as exc:
            log.warning("fill-prelabels stopped: %s", exc)
            stop = True
            break
        except (ValidationFailedError, LLMError) as exc:
            log.warning("fill-prelabels batch skipped: %s", exc)
    if task == "events":
        for i in items:
            if i["item_id"] in decided or i.get("fields"):
                continue
            et = i.get("prelabel") or i.get("rule_label")
            if et not in FIELD_TYPES:
                continue
            if not stop and i.get("text"):
                try:
                    i["fields"] = extract_fields(client, et, i["title"], i["text"]).fields.model_dump(mode="json")
                    continue
                except BudgetExhaustedError:
                    stop = True
                except (ValidationFailedError, LLMError) as exc:
                    log.warning("field pre-fill skipped for %s: %s", i["item_id"], exc)
            # no LLM: an empty form so the human can still enter the fields
            i["fields"] = dict.fromkeys(FIELDS_BY_TYPE[EventType(et)].model_fields)
    with path.open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False, default=str) + "\n")
    return QueueReport(task, len(items), sum(1 for i in items if i.get("prelabel")), path)
