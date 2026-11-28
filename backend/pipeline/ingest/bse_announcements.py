"""BSE corporate announcements from BSE's official RSS feed (DATA_SOURCES §10c).

BSE publishes "Corporate Announcements RSS" for feed readers at
https://www.bseindia.com/data/xml/announcements.aspx (listed on bseindia.com/rss-feed).
It carries the latest ~50 announcements: company name with scrip code, subject,
the attachment PDF and the IST timestamp. No history, so it is a live stream:
the worker polls it every cycle and keeps everything it has not seen.

BSE's JSON announcements API stays out of scope (bot-manager protected, §10);
history for dual-listed companies comes from NSE, where they file the same
disclosure. Debt scrip codes (no equity listing in the security master) are skipped.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import insert_ignore
from app.enums import DocStatus, MentionType, Source, SourceGroup, TimePrecision
from app.models import Document, DocumentEntity, Security
from app.timeutil import IST, now_utc
from pipeline.ingest.http import PoliteClient, raw_path

log = logging.getLogger("bse_announcements")

FEED_URL = "https://www.bseindia.com/data/xml/announcements.aspx"
BSE_HOME = "https://www.bseindia.com/"
SNIPPET_MAX = 300
_TITLE = re.compile(r"^(?P<company>.*?)\s*\((?P<code>\d{5,6})\)\s*$")


@dataclass(frozen=True)
class BseItem:
    scrip_code: str
    company: str
    subject: str
    attachment_url: str | None
    published_at: dt.datetime

    @property
    def source_id(self) -> str:
        att = (self.attachment_url or "").rsplit("/", 1)[-1].removesuffix(".pdf")
        return f"{self.scrip_code}:{att or self.published_at.isoformat()}"


def parse_feed(body: bytes) -> list[BseItem]:
    """Parse the RSS body. Items without a scrip code or a timestamp are dropped."""
    root = ET.fromstring(body.decode("utf-8-sig"))
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        m = _TITLE.match(title)
        code = (it.findtext("scripcode") or (m.group("code") if m else "")).strip()
        subject = " ".join((it.findtext("description") or "").split())
        when = (it.findtext("pubDate") or "").strip()
        try:
            ts = dt.datetime.strptime(when, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).astimezone(dt.UTC)
        except ValueError:
            continue
        if not code or not subject:
            continue
        out.append(BseItem(code, m.group("company") if m else title, subject,
                           (it.findtext("link") or "").strip() or None, ts))
    return out


def fetch_feed(client: PoliteClient) -> tuple[bytes, Path]:
    resp = client.fetch(FEED_URL, referer="https://www.bseindia.com/rss-feed",
                        accept="application/rss+xml, application/xml;q=0.9, */*;q=0.5")
    now = now_utc()
    path = raw_path("bse_announcements", f"bse_ann_{now:%Y%m%dT%H%M%S}.xml", when=now.date())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(resp.content)
    return resp.content, path


def store(session: Session, items: list[BseItem], raw: Path) -> tuple[int, int]:
    """Insert new equity announcements (idempotent on (source, source_id)) with the
    filer entity. Returns (new documents, items skipped as non-equity codes)."""
    codes = {it.scrip_code for it in items}
    sec = {code: (sym, name) for sym, name, code in session.execute(
        select(Security.symbol, Security.name, Security.bse_code).where(Security.bse_code.in_(codes)))}
    keep = [it for it in items if it.scrip_code in sec]
    skipped = len(items) - len(keep)
    if not keep:
        return 0, skipped
    fetched = now_utc()
    rows = [{
        "source": Source.bse_announcement.value, "source_group": SourceGroup.filing.value,
        "source_id": it.source_id, "url": it.attachment_url, "attachment_url": it.attachment_url,
        "category": None, "title": it.subject, "snippet": it.subject[:SNIPPET_MAX], "industry_hint": None,
        "filer_symbol": sec[it.scrip_code][0], "published_at": it.published_at,
        "time_precision": TimePrecision.exact.value, "fetched_at": fetched, "raw_path": str(raw),
        "status": DocStatus.new.value,
    } for it in {i.source_id: i for i in keep}.values()]
    new_ids = insert_ignore(session, Document, rows, conflict_cols=["source", "source_id"], returning=Document.id)
    if new_ids:
        by_id = {r.source_id: r for r in keep}
        docs = session.execute(select(Document.id, Document.source_id).where(Document.id.in_(new_ids))).all()
        session.add_all([DocumentEntity(document_id=doc_id, symbol=sec[by_id[sid].scrip_code][0],
                                        org_name=sec[by_id[sid].scrip_code][1], mention_type=MentionType.filer.value,
                                        salience=1.0, link_confidence=1.0, is_listed=True)
                         for doc_id, sid in docs])
    return len(new_ids), skipped
