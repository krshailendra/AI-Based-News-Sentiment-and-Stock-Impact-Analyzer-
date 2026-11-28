"""Teacher labelling (guideline 13/15): resumable batches of LLM labels used ONLY
as training data. Stops cleanly when the Groq daily budget is spent; the next
run continues where this one stopped.

Tasks:
  events     filings the rules could not type (cascade step 3 / classifier data)
  sentiment  (document, filer) pairs for the per-company sentiment model
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import String, and_, cast, func, literal, select
from sqlalchemy.orm import Session

from app.db import insert_ignore, session_scope
from app.enums import DocStatus, EventType
from app.models import Document, DocumentEntity, DocumentText, Event, Security, TeacherLabel
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError, load_prompt
from pipeline.llm.tasks import ClassifyInput, SentimentInput, classify_events, teacher_label_sentiment

log = logging.getLogger("teacher")

BATCH = 8
SNIPPET_CHARS = 700


@dataclass
class TeacherCounts:
    requested: int = 0
    labelled: int = 0
    batches: int = 0
    failed_batches: int = 0
    stopped_on_budget: bool = False
    labels: Counter = field(default_factory=Counter)


def _doc_text(session: Session, doc_ids: list[int]) -> dict[int, str]:
    rows = session.execute(select(DocumentText.document_id, DocumentText.text)
                           .where(DocumentText.document_id.in_(doc_ids), DocumentText.text.is_not(None))).all()
    return {d: t for d, t in rows}


def mark_target(text: str, company: str, symbol: str | None) -> str:
    """Wrap mentions of the target in <t>...</t>; prefix it when not found."""
    names = [company] + ([symbol] if symbol else [])
    short = re.sub(r"\s+(limited|ltd\.?)$", "", company, flags=re.I).strip()
    if short and short != company:
        names.append(short)
    out, hit = text, False
    for name in sorted(set(n for n in names if n), key=len, reverse=True):
        pattern = re.compile(rf"(?<![\w<]){re.escape(name)}(?![\w>])", re.I)
        out, n = pattern.subn(lambda m: f"<t>{m.group(0)}</t>", out)
        if n:
            hit = True
            break
    return out if hit else f"<t>{company}</t>: {text}"


def doc_key():
    """'doc:<id>' as a portable SQL expression (|| on SQLite and Postgres)."""
    return literal("doc:").concat(cast(Document.id, String))


def doc_sym_key():
    return doc_key().concat(literal("|sym:")).concat(Document.filer_symbol)


def _already(session: Session, task: str, version: str) -> select:
    """Items already labelled by any teacher model under this prompt version."""
    return select(TeacherLabel.item_key).where(TeacherLabel.task == task, TeacherLabel.prompt_version == version)


def teacher_models(client: LLMClient) -> list[str]:
    """Models tried in order; the next one is used when a model's daily token quota is spent."""
    st = client.settings
    names = [m.strip() for m in st.groq_teacher_models.split(",") if m.strip()] or         [st.groq_model_fast, "openai/gpt-oss-20b", st.groq_model_strong]
    return list(dict.fromkeys(names))


class ModelRotation:
    """Calls fn(client, inputs, model=...) and moves to the next model on BudgetExhaustedError."""

    def __init__(self, client: LLMClient, prefer: str | None = None) -> None:
        models = teacher_models(client)
        if prefer:                       # e.g. the strong model first for long structured outputs
            models = [prefer] + [m for m in models if m != prefer]
        self.client, self.models, self.i = client, models, 0

    def __call__(self, fn, inputs):  # noqa: ANN001, ANN204
        while True:
            if self.i >= len(self.models):
                raise BudgetExhaustedError("all teacher models have spent their daily quota")
            try:
                return fn(self.client, inputs, model=self.models[self.i])
            except BudgetExhaustedError as exc:
                log.warning("teacher model %s exhausted (%s); trying the next one", self.models[self.i], exc)
                self.i += 1


def _save(rows: list[dict]) -> None:
    with session_scope() as s:
        insert_ignore(s, TeacherLabel, rows, conflict_cols=["task", "item_key", "prompt_version", "model"])


def label_events(limit: int, client: LLMClient | None = None) -> TeacherCounts:
    client = client or LLMClient()
    tc = TeacherCounts()
    prompt = load_prompt("classify_event")
    call = ModelRotation(client)
    with session_scope() as s:
        done = _already(s, "event_type", prompt.version)
        # rules left these untyped; spread across categories and years via random order
        q = (select(Document.id, Document.source, Document.category, Document.title)
             .where(Document.status == DocStatus.needs_model.value,
                    doc_key().not_in(done))
             .order_by(func.random()).limit(limit))
        items = s.execute(q).all()
        texts = _doc_text(s, [r.id for r in items])
    tc.requested = len(items)
    for i in range(0, len(items), BATCH):
        chunk = items[i:i + BATCH]
        inputs = [ClassifyInput(f"doc:{r.id}", r.source, r.category, r.title, texts.get(r.id, "")[:SNIPPET_CHARS])
                  for r in chunk]
        try:
            out, res = call(classify_events, inputs)
        except BudgetExhaustedError as exc:
            log.warning("teacher-label events stopped: %s", exc)
            tc.stopped_on_budget = True
            break
        except (ValidationFailedError, LLMError) as exc:
            log.warning("teacher-label events batch failed: %s", exc)
            tc.failed_batches += 1
            continue
        rows = [{"task": "event_type", "item_key": k, "document_id": int(k.split(":")[1]), "symbol": None,
                 "sector": None, "label": v.event_type, "fields": {"confidence": v.confidence},
                 "model": res.model, "prompt_version": res.prompt_version, "method": res.method}
                for k, v in out.items()]
        _save(rows)
        tc.batches += 1
        tc.labelled += len(rows)
        tc.labels.update(r["label"] for r in rows)
    return tc


def label_sentiment(limit: int, client: LLMClient | None = None, media_share: int = 600) -> TeacherCounts:
    """(filing, filer) pairs, stratified across event types so rare types appear, plus up to
    `media_share` (media/regulator document, linked company) pairs."""
    client = client or LLMClient()
    tc = TeacherCounts()
    prompt = load_prompt("teacher_label_sentiment")
    call = ModelRotation(client)
    with session_scope() as s:
        done = _already(s, "sentiment", prompt.version)
        types = [t.value for t in EventType if t not in (EventType.routine, EventType.macro_policy)]
        per_type = max(1, limit // len(types))
        items = []
        for et in types:
            q = (select(Document.id, Document.title, Document.filer_symbol, Security.name, Event.event_type)
                 .join(Event, Event.document_id == Document.id)
                 .join(Security, Security.symbol == Document.filer_symbol)
                 .where(and_(Event.event_type == et, Document.source_group == "filing"),
                        doc_sym_key().not_in(done))
                 .order_by(func.random()).limit(per_type))
            items.extend(s.execute(q).all())
        items = items[:limit]
        # media and regulator pairs (spec 8: training data includes all three sources)
        media_key = doc_key().concat(literal("|sym:")).concat(DocumentEntity.symbol)
        media = s.execute(
            select(Document.id, Document.title, DocumentEntity.symbol.label("filer_symbol"), Security.name,
                   Document.snippet)
            .join(DocumentEntity, DocumentEntity.document_id == Document.id)
            .join(Security, Security.symbol == DocumentEntity.symbol)
            .where(Document.source_group.in_(["media", "regulator"]), DocumentEntity.salience >= 0.5,
                   media_key.not_in(done))
            .order_by(func.random()).limit(max(0, media_share))).all()
        texts = _doc_text(s, [r.id for r in items])
        snippets = {r.id: r.snippet or "" for r in media}
        items = list(media) + list(items)
    tc.requested = len(items)
    for i in range(0, len(items), BATCH):
        chunk = items[i:i + BATCH]
        inputs = []
        for r in chunk:
            extra = snippets[r.id] if r.id in snippets else texts.get(r.id, "")
            body = f"{r.title}\n{extra[:SNIPPET_CHARS]}".strip()
            inputs.append(SentimentInput(f"doc:{r.id}|sym:{r.filer_symbol}", r.name, mark_target(body, r.name,
                                                                                                 r.filer_symbol)))
        try:
            out, res = call(teacher_label_sentiment, inputs)
        except BudgetExhaustedError as exc:
            log.warning("teacher-label sentiment stopped: %s", exc)
            tc.stopped_on_budget = True
            break
        except (ValidationFailedError, LLMError) as exc:
            log.warning("teacher-label sentiment batch failed: %s", exc)
            tc.failed_batches += 1
            continue
        rows = []
        for k, v in out.items():
            doc_part, sym_part = k.split("|")
            rows.append({"task": "sentiment", "item_key": k, "document_id": int(doc_part.split(":")[1]),
                         "symbol": sym_part.split(":")[1], "sector": None, "label": v.label,
                         "fields": {"evidence": v.evidence}, "model": res.model,
                         "prompt_version": res.prompt_version, "method": res.method})
        _save(rows)
        tc.batches += 1
        tc.labelled += len(rows)
        tc.labels.update(r["label"] for r in rows)
    return tc
