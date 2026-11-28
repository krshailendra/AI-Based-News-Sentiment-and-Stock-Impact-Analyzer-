"""NSE corporate announcements: backfill (one request per day) and live polling.

API (Phase 0): GET /api/corporate-announcements?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY
Fields used: seq_id, symbol, sm_name, sm_isin, smIndustry, desc (category),
attchmntText (subject), attchmntFile (PDF), exchdisstime (dissemination time).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import insert_ignore
from app.enums import DocStatus, MentionType, Source, SourceGroup, TimePrecision
from app.models import Document, DocumentEntity, Security
from app.timeutil import now_utc, parse_ist, today_ist
from pipeline.ingest.http import PoliteClient, is_json, raw_path

log = logging.getLogger("ingest.nse_announcements")

API = "https://www.nseindia.com/api/corporate-announcements"
REFERER = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
SNIPPET_MAX = 300


def day_url(day: dt.date) -> str:
    return f"{API}?index=equities&from_date={day:%d-%m-%Y}&to_date={day:%d-%m-%Y}"


def fetch_day(client: PoliteClient, day: dt.date) -> Path | None:
    """Past days are cached permanently. Today's file is a live snapshot that
    each poll overwrites (the backfill re-fetches it once the day has closed)."""
    if day < today_ist():
        path = raw_path("nse_announcements", f"ann_{day:%Y%m%d}.json", when=day)
        got, _ = client.fetch_to_cache(day_url(day), path, referer=REFERER, accept="application/json",
                                       is_nse=True, min_bytes=2, validate=is_json)
        return got
    path = raw_path("nse_announcements", f"ann_{day:%Y%m%d}_live.json", when=day)
    resp = client.fetch(day_url(day), referer=REFERER, accept="application/json", is_nse=True)
    if not is_json(resp.content):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(resp.content)
    return path


def clean_text(value: str) -> str:
    """NSE's JSON contains U+FFFD where a non-breaking space was mis-encoded
    upstream; treat it (and zero-width characters) as whitespace."""
    for bad in ("�", "​", "﻿"):
        value = value.replace(bad, " ")
    return " ".join(value.split())


@dataclass
class ParsedAnnouncement:
    source_id: str
    symbol: str
    company: str
    isin: str | None
    industry: str | None
    category: str | None
    title: str
    attachment_url: str | None
    published_at: dt.datetime


def parse_records(records: list[dict]) -> tuple[list[ParsedAnnouncement], int]:
    """Validate raw API records. Returns (parsed, rejected_count)."""
    out: list[ParsedAnnouncement] = []
    rejected = 0
    for r in records:
        seq = str(r.get("seq_id") or "").strip()
        symbol = (r.get("symbol") or "").strip()
        published = parse_ist(r.get("exchdisstime")) or parse_ist(r.get("an_dt")) or parse_ist(r.get("sort_date"))
        title = clean_text(r.get("attchmntText") or r.get("desc") or "")
        if not seq or not symbol or published is None or not title:
            rejected += 1
            continue
        attach = (r.get("attchmntFile") or "").strip() or None
        out.append(ParsedAnnouncement(
            source_id=seq,
            symbol=symbol,
            company=clean_text(r.get("sm_name") or "") or symbol,
            isin=(r.get("sm_isin") or "").strip() or None,
            industry=clean_text(r.get("smIndustry") or "") or None,
            category=clean_text(r.get("desc") or "") or None,
            title=title,
            attachment_url=attach if attach and attach.lower().startswith("http") else None,
            published_at=published,
        ))
    return out, rejected


def load_file(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else data.get("data", [])


def store(session: Session, items: list[ParsedAnnouncement], raw: Path) -> int:
    """Insert new filings (idempotent on (source, source_id)) plus their filer
    entity. Returns the number of new documents."""
    if not items:
        return 0
    fetched = now_utc()
    rows = [{
        "source": Source.nse_announcement.value,
        "source_group": SourceGroup.filing.value,
        "source_id": it.source_id,
        "url": it.attachment_url,
        "attachment_url": it.attachment_url,
        "category": it.category,
        "title": it.title,
        "snippet": it.title[:SNIPPET_MAX],
        "industry_hint": it.industry,
        "filer_symbol": it.symbol,
        "published_at": it.published_at,
        "time_precision": TimePrecision.exact.value,
        "fetched_at": fetched,
        "raw_path": str(raw),
        "status": DocStatus.new.value,
    } for it in items]
    new_ids = insert_ignore(session, Document, rows, conflict_cols=["source", "source_id"], returning=Document.id)
    if not new_ids:
        return 0

    by_source_id = {it.source_id: it for it in items}
    known = set(session.scalars(select(Security.symbol).where(Security.symbol.in_({it.symbol for it in items}))))
    docs = session.execute(select(Document.id, Document.source_id).where(Document.id.in_(new_ids))).all()
    entities = []
    for doc_id, source_id in docs:
        it = by_source_id[source_id]
        listed = it.symbol in known
        entities.append(DocumentEntity(
            document_id=doc_id, symbol=it.symbol if listed else None, org_name=it.company,
            mention_type=MentionType.filer.value, salience=1.0, link_confidence=1.0, is_listed=listed,
        ))
    session.add_all(entities)
    return len(new_ids)
