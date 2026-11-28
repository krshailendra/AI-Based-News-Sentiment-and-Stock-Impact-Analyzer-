"""Phase 2 jobs: announcements backfill + live poll, rule typing, attachment
text extraction, and the counts/coverage report."""
from __future__ import annotations

import datetime as dt
import logging
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import delete, extract, func, select, update
from sqlalchemy.orm import Session

from app.config import DATA_DIR
from app.db import session_scope
from app.enums import DocStatus, EventType, ExtractionMethod, Source, TextStatus
from app.models import Document, DocumentText, Event, Security
from app.timeutil import today_ist
from pipeline.ingest import nse_announcements as nse
from pipeline.ingest.http import PoliteClient, RequestFailedError
from pipeline.nlp.events_rules import ACCEPT, type_filing
from pipeline.nlp.text_extract import fetch_and_extract, pdf_cache_path, text_hash

log = logging.getLogger("announcements")

# Event types whose fields need the attachment text (spec 6.3). `results` fields
# come from the XBRL results API in Phase 4, so their PDFs are not needed here.
NEEDS_TEXT = {
    EventType.acquisition, EventType.merger, EventType.divestment, EventType.management_change,
    EventType.auditor_resignation, EventType.order_win, EventType.credit_rating, EventType.fundraise,
    EventType.regulatory_action, EventType.litigation, EventType.capex_expansion,
    EventType.operational_disruption, EventType.guidance_update, EventType.pledge,
}
REPORT_PATH = DATA_DIR / "reports" / "phase2_announcements.md"


def _days(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


# -- ingestion ------------------------------------------------------------------
@dataclass
class IngestCounts:
    days: int = 0
    records: int = 0
    new_docs: int = 0
    rejected: int = 0
    failed_days: list[dt.date] = field(default_factory=list)


def ingest_range(start: dt.date, end: dt.date) -> IngestCounts:
    c = IngestCounts()
    with PoliteClient(warm_nse=True) as client:
        for day in _days(start, end):
            try:
                path = nse.fetch_day(client, day)
            except RequestFailedError as exc:
                log.warning("announcements day=%s failed: %s", day, exc)
                c.failed_days.append(day)
                continue
            if path is None:
                c.failed_days.append(day)
                continue
            records = nse.load_file(path)
            items, rejected = nse.parse_records(records)
            with session_scope() as s:
                new = nse.store(s, items, path)
                if new:
                    type_documents(s, only_new=True)
            c.days += 1
            c.records += len(records)
            c.rejected += rejected
            c.new_docs += new
            if c.days % 30 == 0:
                log.info("progress day=%s docs_new=%d records=%d", day, c.new_docs, c.records)
    return c


def poll_today() -> IngestCounts:
    today = today_ist()
    return ingest_range(today, today)


def poll_bse() -> IngestCounts:
    """Latest BSE announcements from BSE's official RSS feed (live only; no history)."""
    from pipeline.ingest import bse_announcements as bse

    c = IngestCounts()
    try:
        with PoliteClient(warm_url=bse.BSE_HOME) as client:
            body, path = bse.fetch_feed(client)
    except RequestFailedError as exc:
        log.warning("bse announcements feed failed: %s", exc)
        c.failed_days.append(today_ist())
        return c
    items = bse.parse_feed(body)
    with session_scope() as s:
        new, skipped = bse.store(s, items, path)
        if new:
            type_documents(s, only_new=True)
    c.days, c.records, c.new_docs, c.rejected = 1, len(items), new, skipped
    return c


# -- rule typing ------------------------------------------------------------------
@dataclass
class TypeCounts:
    documents: int = 0
    typed: int = 0
    needs_model: int = 0
    events: int = 0
    by_type: Counter = field(default_factory=Counter)


def type_documents(session: Session, *, only_new: bool = False) -> TypeCounts:
    """Apply the rules to filings and (re)write their rule events. Idempotent:
    existing rule events for the processed documents are replaced."""
    tc = TypeCounts()
    q = select(Document.id, Document.category, Document.title, Document.filer_symbol, Document.published_at).where(
        Document.source.in_([Source.nse_announcement.value, Source.bse_announcement.value]))
    if only_new:
        q = q.where(Document.status == DocStatus.new.value)
    sectors = dict(session.execute(select(Security.symbol, Security.sector)).all())
    batch: list[tuple] = list(session.execute(q).all())
    for i in range(0, len(batch), 5000):
        chunk = batch[i:i + 5000]
        ids = [r.id for r in chunk]
        session.execute(delete(Event).where(Event.document_id.in_(ids),
                                            Event.extraction_method == ExtractionMethod.rule.value))
        events, typed_ids, model_ids = [], [], []
        for r in chunk:
            hits = type_filing(r.category, r.title)
            accepted = [h for h in hits if h.confidence >= ACCEPT]
            symbol = r.filer_symbol if r.filer_symbol in sectors else None
            for h in accepted:
                events.append({
                    "document_id": r.id, "symbol": symbol, "sector": sectors.get(symbol),
                    "event_type": h.event_type.value, "extraction_method": ExtractionMethod.rule.value,
                    "extraction_confidence": h.confidence, "rule_id": h.rule_id,
                    "needs_review": False, "event_time": r.published_at,
                })
                tc.by_type[h.event_type.value] += 1
            (typed_ids if accepted else model_ids).append(r.id)
        if events:
            session.execute(Event.__table__.insert(), events)
        if typed_ids:
            session.execute(update(Document).where(Document.id.in_(typed_ids)).values(status=DocStatus.typed.value))
        if model_ids:
            session.execute(update(Document).where(Document.id.in_(model_ids)).values(status=DocStatus.needs_model.value))
        tc.documents += len(chunk)
        tc.typed += len(typed_ids)
        tc.needs_model += len(model_ids)
        tc.events += len(events)
    return tc


# -- attachment text ---------------------------------------------------------------
@dataclass
class ExtractCounts:
    attempted: int = 0
    by_status: Counter = field(default_factory=Counter)


def extract_texts(start: dt.date, end: dt.date, *, nifty500_only: bool = True, limit: int | None = None,
                  include_ambiguous: bool = True) -> ExtractCounts:
    """Download + extract attachments for filings whose event type needs fields
    (or that rules could not type), skipping ones already processed."""
    ec = ExtractCounts()
    start_ts = dt.datetime.combine(start, dt.time.min, tzinfo=dt.UTC)
    end_ts = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, tzinfo=dt.UTC)
    with session_scope() as s:
        has_text = select(DocumentText.document_id)
        needs_type = select(Event.document_id).where(Event.event_type.in_([t.value for t in NEEDS_TEXT]))
        cond = Document.id.in_(needs_type)
        if include_ambiguous:
            cond = cond | (Document.status == DocStatus.needs_model.value)
        q = (select(Document.id, Document.source_id, Document.attachment_url, Document.published_at)
             .where(Document.source.in_([Source.nse_announcement.value, Source.bse_announcement.value]), Document.attachment_url.is_not(None),
                    Document.published_at >= start_ts, Document.published_at < end_ts,
                    Document.id.not_in(has_text), cond)
             .order_by(Document.published_at.desc()))
        if nifty500_only:
            q = q.where(Document.filer_symbol.in_(select(Security.symbol).where(Security.in_nifty500.is_(True))))
        if limit:
            q = q.limit(limit)
        todo = list(s.execute(q).all())
    log.info("extract-texts candidates=%d", len(todo))
    with PoliteClient(warm_nse=True) as client:
        for n, row in enumerate(todo, 1):
            ext = fetch_and_extract(client, row.attachment_url, pdf_cache_path(row.source_id, row.published_at, row.attachment_url))
            with session_scope() as s:
                s.add(DocumentText(document_id=row.id, status=ext.status.value, method="pdf", pages=ext.pages,
                                   chars=ext.chars, text=ext.text, error=ext.error))
                if ext.text:
                    s.execute(update(Document).where(Document.id == row.id).values(text_hash=text_hash(ext.text)))
            ec.attempted += 1
            ec.by_status[ext.status.value] += 1
            if n % 100 == 0:
                log.info("extract-texts progress %d/%d %s", n, len(todo), dict(ec.by_status))
    return ec


# -- report -------------------------------------------------------------------------
def build_report() -> str:
    with session_scope() as s:
        year = extract("year", Document.published_at)
        total_by_year = dict(s.execute(
            select(year, func.count()).where(Document.source == Source.nse_announcement.value).group_by(year)).all())
        status_by_year = s.execute(
            select(year, Document.status, func.count()).where(Document.source == Source.nse_announcement.value)
            .group_by(year, Document.status)).all()
        ev_year = extract("year", Event.event_time)
        type_by_year = s.execute(
            select(ev_year, Event.event_type, func.count()).where(Event.extraction_method == ExtractionMethod.rule.value)
            .group_by(ev_year, Event.event_type)).all()
        nifty = select(Security.symbol).where(Security.in_nifty500.is_(True))
        n500_total = s.scalar(select(func.count()).select_from(Document).where(Document.filer_symbol.in_(nifty)))
        n500_typed = s.scalar(select(func.count()).select_from(Document).where(
            Document.filer_symbol.in_(nifty), Document.status == DocStatus.typed.value))
        text_status = dict(s.execute(select(DocumentText.status, func.count()).group_by(DocumentText.status)).all())
        top_untyped = s.execute(
            select(Document.category, func.count()).where(Document.status == DocStatus.needs_model.value)
            .group_by(Document.category).order_by(func.count().desc()).limit(15)).all()

    total_by_year = {str(k): v for k, v in total_by_year.items()}
    status_by_year = [(str(y), st, n) for y, st, n in status_by_year]
    type_by_year = [(str(y), t, n) for y, t, n in type_by_year]
    years = sorted(total_by_year)
    typed = Counter({y: 0 for y in years})
    for y, st, n in status_by_year:
        if st == DocStatus.typed.value:
            typed[y] += n
    total = sum(total_by_year.values())
    typed_total = sum(typed.values())
    lines = ["# Phase 2: NSE announcements, counts and rule coverage", "",
             f"Generated {dt.datetime.now(dt.UTC):%Y-%m-%d %H:%M} UTC from the local database.", "",
             "## Filings and rule coverage by year", "",
             "| Year | Filings | Typed by rules | Rule coverage |", "|---|---:|---:|---:|"]
    for y in years:
        lines.append(f"| {y} | {total_by_year[y]:,} | {typed[y]:,} | {typed[y] / total_by_year[y]:.1%} |")
    if total:
        lines.append(f"| **All** | **{total:,}** | **{typed_total:,}** | **{typed_total / total:.1%}** |")
    if n500_total:
        lines += ["", f"Nifty 500 filers only: {n500_typed:,} of {n500_total:,} filings typed by rules "
                  f"({n500_typed / n500_total:.1%})."]
    lines += ["", "Rule coverage = share of filings where at least one rule fired with confidence >= "
              f"{ACCEPT}. The rest go to the classifier / LLM (cascade steps 2-3).", "",
              "## Rule-typed events by type and year", ""]
    types = sorted({t for _, t, _ in type_by_year})
    grid = {(y, t): n for y, t, n in type_by_year}
    lines.append("| Event type | " + " | ".join(years) + " | Total |")
    lines.append("|---|" + "---:|" * (len(years) + 1))
    for t in types:
        row = [grid.get((y, t), 0) for y in years]
        lines.append(f"| {t} | " + " | ".join(f"{v:,}" for v in row) + f" | {sum(row):,} |")
    lines += ["", "## Most common categories the rules left untyped", "",
              "| NSE category | Filings |", "|---|---:|"]
    lines += [f"| {c or '(none)'} | {n:,} |" for c, n in top_untyped]
    attempted = sum(text_status.values())
    lines += ["", "## Attachment text extraction", ""]
    if attempted:
        ok = text_status.get(TextStatus.ok.value, 0)
        lines += [f"Attempted {attempted:,} PDFs: {ok:,} extracted ({ok / attempted:.1%}).", "",
                  "| Status | PDFs |", "|---|---:|"]
        lines += [f"| {k} | {v:,} |" for k, v in sorted(text_status.items())]
    else:
        lines.append("No attachments processed yet.")
    report = "\n".join(lines) + "\n"
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(report, encoding="utf-8")
    return report
