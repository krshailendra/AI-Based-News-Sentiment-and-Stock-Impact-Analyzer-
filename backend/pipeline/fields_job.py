"""Field extraction for typed events (spec 6.4 cascade step 3, guideline 13).

Runs on events whose document has extracted attachment text and no fields yet.
Values survive only if their quote is found in the document. Output that fails
validation twice marks the event `needs_review`; the raw output is saved under
data/review/ for inspection.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select, update

from app.config import DATA_DIR
from app.db import session_scope
from app.enums import EventType, TextStatus
from app.models import Document, DocumentText, Event
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError
from pipeline.llm.tasks import extract_fields

log = logging.getLogger("fields_job")

REVIEW_DIR = DATA_DIR / "review"
# results fields come from XBRL (earnings table); scheduling/routine items have nothing to extract.
SKIP_TYPES = {EventType.results.value, EventType.routine.value, EventType.board_meeting_notice.value}


@dataclass
class FieldCounts:
    attempted: int = 0
    extracted: int = 0
    needs_review: int = 0
    dropped_values: int = 0
    stopped_on_budget: bool = False
    by_type: Counter = field(default_factory=Counter)


def run_field_extraction(limit: int, client: LLMClient | None = None, types: list[str] | None = None,
                         document_ids: list[int] | None = None) -> FieldCounts:
    """`document_ids` restricts the run (e.g. the gold-set filings, so field accuracy can be measured)."""
    from pipeline.teacher import teacher_models

    client = client or LLMClient()
    models = [client.settings.groq_model_strong] + [m for m in teacher_models(client) if m != client.settings.groq_model_strong]
    mi = 0
    fc = FieldCounts()
    with session_scope() as s:
        q = (select(Event.id, Event.event_type, Document.title, DocumentText.text)
             .join(Document, Document.id == Event.document_id)
             .join(DocumentText, DocumentText.document_id == Document.id)
             .where(Event.fields.is_(None), Event.needs_review.is_(False), Event.event_type.not_in(SKIP_TYPES),
                    DocumentText.status == TextStatus.ok.value)
             .order_by(Document.published_at.desc())
             .limit(limit))
        if types:
            q = q.where(Event.event_type.in_(types))
        if document_ids:
            q = q.where(Event.document_id.in_(document_ids))
        todo = s.execute(q).all()
    for row in todo:
        fc.attempted += 1
        try:
            while True:
                try:
                    out = extract_fields(client, row.event_type, row.title, row.text, model_name=models[mi])
                    break
                except BudgetExhaustedError:
                    mi += 1                      # next model when one's daily quota is spent
                    if mi >= len(models):
                        raise
        except BudgetExhaustedError as exc:
            log.warning("extract-fields stopped: %s", exc)
            fc.stopped_on_budget = True
            break
        except ValidationFailedError as exc:
            REVIEW_DIR.mkdir(parents=True, exist_ok=True)
            (REVIEW_DIR / f"fields_event_{row.id}.json").write_text(
                json.dumps({"event_id": row.id, "event_type": row.event_type, "error": str(exc), "raw": exc.raw},
                           indent=1), encoding="utf-8")
            with session_scope() as s:
                s.execute(update(Event).where(Event.id == row.id).values(needs_review=True))
            fc.needs_review += 1
            continue
        except LLMError as exc:
            log.warning("extract-fields event=%s failed: %s", row.id, exc)
            continue
        payload = out.fields.model_dump(mode="json", exclude_none=True)
        payload["_meta"] = {"method": out.result.method, "model": out.result.model,
                            "prompt_version": out.result.prompt_version, "dropped_unsupported": out.dropped}
        with session_scope() as s:
            s.execute(update(Event).where(Event.id == row.id).values(fields=payload))
        fc.extracted += 1
        fc.dropped_values += len(out.dropped)
        fc.by_type[row.event_type] += 1
    return fc


def run_rule_fields(since=None) -> FieldCounts:  # noqa: ANN001 - datetime or None
    """Cascade step 1 for fields: regex extraction from the subject and the first part of the text, for
    management changes and deals that have no fields yet. Works without attachment text (subject only).
    Events it cannot fill are left for the LLM step (run_field_extraction)."""
    from app.models import Security
    from pipeline.nlp.fields_rules import RULE_TYPES, rule_fields

    fc = FieldCounts()
    with session_scope() as s:
        names = dict(s.execute(select(Security.symbol, Security.name)).all())
        todo = s.execute(select(Event.id, Event.event_type, Document.title, Document.filer_symbol, DocumentText.text)
                         .join(Document, Document.id == Event.document_id)
                         .outerjoin(DocumentText, DocumentText.document_id == Document.id)
                         .where(Event.fields.is_(None), Event.event_type.in_(RULE_TYPES),
                                *([Document.published_at >= since] if since is not None else []))).all()
    updates = []
    for row in todo:
        fc.attempted += 1
        try:
            out = rule_fields(row.event_type, row.title or "", row.text, names.get(row.filer_symbol or ""))
        except ValueError as exc:            # a value outside the schema's bounds: skip, never guess
            log.info("rule fields event=%s skipped: %s", row.id, exc)
            continue
        if out is None:
            continue
        payload = out.model_dump(mode="json", exclude_none=True)
        payload["_meta"] = {"method": "rule", "source": "subject+text" if row.text else "subject"}
        updates.append({"id": row.id, "fields": payload})
        fc.extracted += 1
        fc.by_type[row.event_type] += 1
    with session_scope() as s:
        for i in range(0, len(updates), 5000):
            s.execute(update(Event), updates[i:i + 5000])
    fill_counterparty_listed()
    return fc


def fill_counterparty_listed() -> int:
    """counterparty_listed from the security master (every NSE and BSE equity): a lookup, not a guess.
    Fills only deals that name a counterparty and do not state it yet."""
    from app.models import Alias, Security
    from pipeline.ingest.securities import normalise_name

    with session_scope() as s:
        listed = {normalise_name(n) for (n,) in s.execute(select(Security.name)) if n}
        listed |= {normalise_name(a) for (a,) in s.execute(select(Alias.alias).where(Alias.kind == "official"))}
        rows = s.execute(select(Event.id, Event.fields).where(Event.event_type.in_(["acquisition", "merger", "divestment"]),
                                                              Event.fields.is_not(None))).all()
    updates = []
    for eid, f in rows:
        cp = (f or {}).get("counterparty")
        if not cp or "counterparty_listed" in f:
            continue
        key = normalise_name(cp.get("value", "") if isinstance(cp, dict) else str(cp))
        if key:
            updates.append({"id": eid, "fields": {**f, "counterparty_listed": key in listed}})
    with session_scope() as s:
        for i in range(0, len(updates), 5000):
            s.execute(update(Event), updates[i:i + 5000])
    return len(updates)
