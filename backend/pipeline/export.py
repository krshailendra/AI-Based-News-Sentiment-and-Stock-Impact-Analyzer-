"""Training-data export for the Kaggle/Colab notebooks (guideline 15).

events_v<N>.jsonl     weak (rule) + teacher labels per document
sentiment_v<N>.jsonl  teacher labels per (document, company), target marked with <t>...</t>
Each file gets a manifest (row counts, label distribution, date range, git commit).
Gold items (by item id and text hash) are excluded so they can never leak into training.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import random
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from sqlalchemy import select

from app.config import DATA_DIR, REPO_ROOT
from app.db import session_scope
from app.enums import ExtractionMethod
from app.models import Document, DocumentText, Event, Security, StoryDocument, TeacherLabel
from pipeline.gold import GOLD_DIR, QUEUE_DIR
from pipeline.nlp.text_extract import text_hash
from pipeline.teacher import mark_target

log = logging.getLogger("export")

OUT_DIR = DATA_DIR / "training"
TEXT_CHARS = 2000          # notebooks truncate to the model's max length anyway
SEED = 20240101
VERSION = "v1"


def _git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else "not-a-git-repo"
    except (OSError, subprocess.SubprocessError):
        return "git-unavailable"


def _gold_exclusions() -> tuple[set[str], set[str]]:
    ids, hashes = set(), set()
    for path in list(QUEUE_DIR.glob("*.jsonl")) + list(GOLD_DIR.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                ids.add(rec["item_id"].split("|")[0])
                if rec.get("text_hash"):
                    hashes.add(rec["text_hash"])
    return ids, hashes


def _write(name: str, rows: list[dict], extra: dict) -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{name}_{VERSION}.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    dates = sorted(r["date"] for r in rows)
    manifest = {"file": path.name, "rows": len(rows), "labels": dict(Counter(r["label"] for r in rows).most_common()),
                "label_sources": dict(Counter(r["label_source"] for r in rows)),
                "sources": dict(Counter(r["source"] for r in rows)),
                "date_range": [dates[0], dates[-1]] if dates else None,
                "exported_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                "git_commit": _git_commit(), "seed": SEED, **extra}
    (OUT_DIR / f"{name}_{VERSION}.manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def export_events(cap_per_label: int = 2500) -> dict:
    """One row per document. Label = rule primary type (weak label) or, for
    documents the rules left untyped, the teacher label. Capped per label so
    `routine` does not swamp rare types."""
    gold_ids, gold_hashes = _gold_exclusions()
    rng = random.Random(SEED)
    with session_scope() as s:
        texts = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                               .where(DocumentText.text.is_not(None))).all())
        story_of = dict(s.execute(select(StoryDocument.document_id, StoryDocument.story_id)).all())
        rule = s.execute(select(Event.document_id, Event.event_type, Event.extraction_confidence, Event.id)
                         .where(Event.extraction_method == ExtractionMethod.rule.value)).all()
        teacher = s.execute(select(TeacherLabel.document_id, TeacherLabel.label)
                            .where(TeacherLabel.task == "event_type")).all()
        docs = {d.id: d for d in s.execute(select(Document.id, Document.source, Document.category, Document.title,
                                                  Document.published_at, Document.filer_symbol)).all()}
    primary: dict[int, tuple[str, str]] = {}
    for r in sorted(rule, key=lambda r: (-r.extraction_confidence, r.id)):
        primary.setdefault(r.document_id, (r.event_type, "rule"))
    for doc_id, label in teacher:
        primary.setdefault(doc_id, (label, "teacher"))

    by_label: dict[str, list[dict]] = defaultdict(list)
    excluded = 0
    for doc_id, (label, source_kind) in primary.items():
        d = docs.get(doc_id)
        if d is None:
            continue
        body = texts.get(doc_id) or ""
        th = text_hash(f"{d.title}\n{body}")
        if f"doc:{doc_id}" in gold_ids or th in gold_hashes:
            excluded += 1
            continue
        by_label[label].append({
            "item_id": f"doc:{doc_id}", "group_id": f"story:{story_of[doc_id]}" if doc_id in story_of else f"doc:{doc_id}",
            "date": d.published_at.date().isoformat(), "source": d.source, "category": d.category or "",
            "symbol": d.filer_symbol or "", "text": f"{d.title}\n{body[:TEXT_CHARS]}".strip(), "label": label,
            "label_source": source_kind, "text_hash": th,
        })
    rows = []
    for _, members in sorted(by_label.items()):
        rng.shuffle(members)
        rows.extend(members[:cap_per_label])
    rows.sort(key=lambda r: r["date"])
    return _write("events", rows, {"cap_per_label": cap_per_label, "excluded_gold": excluded,
                                   "available_per_label": {k: len(v) for k, v in by_label.items()}})


def export_sentiment() -> dict:
    gold_ids, gold_hashes = _gold_exclusions()
    with session_scope() as s:
        rows_db = s.execute(select(TeacherLabel.item_key, TeacherLabel.document_id, TeacherLabel.symbol,
                                   TeacherLabel.label, Document.source, Document.title, Document.published_at,
                                   Security.name, Document.snippet)
                            .join(Document, Document.id == TeacherLabel.document_id)
                            .join(Security, Security.symbol == TeacherLabel.symbol)
                            .where(TeacherLabel.task == "sentiment")).all()
        texts = dict(s.execute(select(DocumentText.document_id, DocumentText.text)
                               .where(DocumentText.text.is_not(None))).all())
        story_of = dict(s.execute(select(StoryDocument.document_id, StoryDocument.story_id)).all())
    rows, excluded = [], 0
    for r in rows_db:
        body = f"{r.title}\n{(texts.get(r.document_id) or r.snippet or '')[:TEXT_CHARS]}".strip()
        marked = mark_target(body, r.name, r.symbol)
        th = text_hash(marked)
        if f"doc:{r.document_id}" in gold_ids or th in gold_hashes:
            excluded += 1
            continue
        rows.append({"item_id": r.item_key,
                     "group_id": f"story:{story_of[r.document_id]}" if r.document_id in story_of else f"doc:{r.document_id}",
                     "company": r.symbol, "date": r.published_at.date().isoformat(), "source": r.source,
                     "target": r.name, "text": marked, "label": r.label, "label_source": "teacher", "text_hash": th})
    rows.sort(key=lambda r: r["date"])
    return _write("sentiment", rows, {"excluded_gold": excluded})


def export_gold_dev(task: str) -> Path | None:
    """The human-labelled dev split, formatted for the notebook's evaluation cell."""
    path = GOLD_DIR / f"{task}.jsonl"
    queue = QUEUE_DIR / f"{task}.jsonl"
    if not path.exists() or not queue.exists():
        return None
    items = {json.loads(x)["item_id"]: json.loads(x) for x in queue.read_text(encoding="utf-8").splitlines() if x.strip()}
    latest: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            latest[rec["item_id"]] = rec
    out = OUT_DIR / f"gold_{task}_dev.jsonl"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    n = 0
    with out.open("w", encoding="utf-8") as fh:
        for iid, rec in latest.items():
            if rec.get("skipped") or rec.get("split") != "dev" or iid not in items:
                continue
            it = items[iid]
            text = it["text"] if task == "sentiment" else f"{it['title']}\n{it['text']}".strip()
            fh.write(json.dumps({"item_id": iid, "source": it["source"], "text": text, "label": rec["label"]},
                                ensure_ascii=False) + "\n")
            n += 1
    log.info("gold dev export task=%s rows=%d -> %s", task, n, out)
    return out
