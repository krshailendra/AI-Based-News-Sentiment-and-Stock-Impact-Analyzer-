"""BSE corporate announcements from BSE's official RSS feed (real capture, 2026-11-28)."""
import datetime as dt

from app.db import session_scope
from app.models import Document, DocumentEntity, Event, Security
from pipeline.announcements import type_documents
from pipeline.ingest import bse_announcements as bse
from pipeline.ingest.securities import is_equity_isin


def test_parse_real_feed(phase0):
    items = bse.parse_feed((phase0 / "bse_announcements_rss_20261128.xml").read_bytes())
    assert len(items) == 49
    first = items[0]
    assert first.scrip_code == "544367" and first.company == "Quality Power Electrical Equipments Ltd"
    assert first.subject.startswith("Corrigendum to the Intimation")
    assert first.attachment_url.endswith(".pdf")
    # 28-Nov-2026 00:43:08 IST
    assert first.published_at == dt.datetime(2026, 11, 27, 19, 13, 8, tzinfo=dt.UTC)
    assert any("&" in i.subject and "&amp;" not in i.subject for i in items)


def test_store_keeps_equity_codes_and_types_them(phase0, tmp_path):
    items = bse.parse_feed((phase0 / "bse_announcements_rss_20261128.xml").read_bytes())
    with session_scope() as s:
        s.add_all([Security(symbol="QPOWER", name="Quality Power Electrical Equipments Limited", bse_code="544367"),
                   Security(symbol="MUFIN", name="Mufin Green Finance Limited", bse_code="542774")])
    with session_scope() as s:
        new, skipped = bse.store(s, items, tmp_path / "feed.xml")
        type_documents(s, only_new=True)
    assert new == 2 and skipped == 47          # debt codes (97xxxx) and unknown codes are skipped
    with session_scope() as s:
        docs = {d.filer_symbol: d for d in s.query(Document).all()}
        assert docs["MUFIN"].source == "bse_announcement" and docs["MUFIN"].source_group == "filing"
        assert {e.event_type for e in s.query(Event).filter(Event.document_id == docs["MUFIN"].id)} == {"credit_rating"}
        assert s.query(DocumentEntity).filter(DocumentEntity.mention_type == "filer").count() == 2
    with session_scope() as s:                 # idempotent
        assert bse.store(s, items, tmp_path / "feed.xml")[0] == 0


def test_equity_isin_filter():
    assert is_equity_isin("INE609B01018")
    assert not is_equity_isin("INE123A07AB1")   # debenture
    assert not is_equity_isin("INF204KB10R1")   # mutual fund unit
    assert not is_equity_isin(None)
