"""NSE announcement parsing/storage, IST handling and PDF text extraction."""
import datetime as dt
import json
import re

import pymupdf
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.enums import TextStatus
from app.models import Base, Document, DocumentEntity, Security
from app.timeutil import IST, parse_ist, to_ist
from pipeline.ingest.nse_announcements import parse_records, store
from pipeline.nlp.text_extract import extract_pdf_bytes


def _phase0_records(phase0) -> list[dict]:
    # The Phase 0 fixture was saved truncated; read back the complete real records.
    text = (phase0 / "announcements.json").read_text(encoding="utf-8")
    return [json.loads(o) for o in re.findall(r"\{[^{}]*\}", text)]


def test_parse_ist_to_utc():
    ts = parse_ist("27-Nov-2026 16:47:02")
    assert ts == dt.datetime(2026, 11, 27, 11, 17, 2, tzinfo=dt.UTC)
    assert to_ist(ts).hour == 16 and to_ist(ts).utcoffset() == IST.utcoffset(None)
    assert parse_ist("2026-11-27 16:47:01") == dt.datetime(2026, 11, 27, 11, 17, 1, tzinfo=dt.UTC)
    assert parse_ist("not a date") is None and parse_ist(None) is None


def test_parse_real_records(phase0):
    records = _phase0_records(phase0)
    items, rejected = parse_records(records)
    assert rejected == 0 and len(items) == len(records) >= 3
    titan = next(i for i in items if i.symbol == "TITAN")
    assert titan.source_id == "106872860"
    assert titan.category == "Analysts/Institutional Investor Meet/Con. Call Updates"
    assert titan.published_at == dt.datetime(2026, 11, 27, 11, 17, 2, tzinfo=dt.UTC)   # exchdisstime
    assert titan.attachment_url.endswith(".pdf")
    assert titan.industry == "Gems Jewellery And Watches"


def test_parse_rejects_incomplete_records():
    items, rejected = parse_records([{"seq_id": "1", "symbol": "", "exchdisstime": "27-Nov-2026 10:00:00",
                                      "attchmntText": "x"},
                                     {"seq_id": "2", "symbol": "ABC", "exchdisstime": "garbage", "attchmntText": "x"}])
    assert items == [] and rejected == 2


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)  # test-only; the app uses Alembic
    with Session(engine) as s:
        s.add(Security(symbol="TITAN", name="Titan Company Limited", in_nifty500=True))
        s.commit()
        yield s


def test_store_is_idempotent_and_links_filer(session, phase0, tmp_path):
    items, _ = parse_records(_phase0_records(phase0))
    raw = tmp_path / "ann.json"
    assert store(session, items, raw) == len(items)
    session.commit()
    assert store(session, items, raw) == 0           # second load inserts nothing
    session.commit()
    assert session.scalar(select(func.count()).select_from(Document)) == len(items)
    ents = session.scalars(select(DocumentEntity)).all()
    assert len(ents) == len(items)
    titan = next(e for e in ents if e.org_name == "Titan Company Limited")
    assert titan.symbol == "TITAN" and titan.is_listed and titan.mention_type == "filer"
    unknown = next(e for e in ents if e.org_name == "JSW Steel Limited")
    assert unknown.symbol is None and not unknown.is_listed   # not in this test master
    doc = session.scalars(select(Document).where(Document.source_id == "106872860")).one()
    assert len(doc.snippet) <= 300 and doc.filer_symbol == "TITAN"


def _pdf(text: str | None) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_textbox(pymupdf.Rect(72, 72, 520, 760), text, fontsize=10)  # wraps lines
    data = doc.tobytes()
    doc.close()
    return data


def test_pdf_with_text_layer_is_extracted():
    body = ("Outcome of Board Meeting held today. The Board approved the appointment of "
            "Mr. A. Kumar as Chief Financial Officer with effect from 1 December 2026. ") * 5
    ext = extract_pdf_bytes(_pdf(body[:900]))
    assert ext.status == TextStatus.ok and "Chief Financial Officer" in ext.text and ext.pages == 1


def test_pdf_without_text_layer_is_skipped():
    ext = extract_pdf_bytes(_pdf(None))          # stands in for a scanned page
    assert ext.status == TextStatus.no_text_layer and ext.text is None


def test_non_pdf_body_is_rejected():
    assert extract_pdf_bytes(b"<html>Access Denied</html>").status == TextStatus.not_pdf


def test_corrupt_pdf_is_a_failure_not_a_crash():
    ext = extract_pdf_bytes(b"%PDF-1.7 this is not really a pdf")
    assert ext.status == TextStatus.failed
