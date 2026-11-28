"""Regression tests for the 2026-11-28 audit: rule-based fields, coverage timing rules, fusion gates,
order counterparties, one event row per story."""
import datetime as dt

import numpy as np

from app.db import session_scope
from app.models import Document, Event, Security, Story
from app.services.core import list_events
from pipeline.nlp.entities import EntityLinker, MentionType
from pipeline.nlp.fields_rules import rule_fields
from pipeline.nlp.stories import Doc, coverage_of, fuse

T0 = dt.datetime(2026, 11, 20, 6, 0, tzinfo=dt.UTC)       # 11:30 IST


def _doc(i, group, minutes, precision="exact", et=None, companies=("TCS",)):
    return Doc(i, group, T0 + dt.timedelta(minutes=minutes), precision, f"doc {i}", "", set(companies), set(), et,
               0.9 if et else 0.0, None)


# -- fields ---------------------------------------------------------------------------------------
def test_management_fields_from_subject():
    f = rule_fields("management_change", "Appointment of Ms. Surneet Kaur as Company Secretary & Compliance Officer "
                                         "w.e.f. December 01, 2026", None)
    assert f.person.value == "Surneet Kaur"
    assert (f.role, f.action) == ("company_secretary", "appointed")
    assert f.effective_date.value == dt.date(2026, 12, 1)
    g = rule_fields("management_change", "Resignation of Mr Bala Pavan Kumar Tsunduru Chief Growth Officer", None)
    assert g.person.value == "Bala Pavan Kumar Tsunduru" and g.action == "resigned"


def test_deal_fields_keep_quotes_and_pick_the_buyer_for_divestments():
    f = rule_fields("acquisition", "Acquisition of 51% stake in ABC Technologies Private Limited for a total "
                                   "consideration of Rs. 120 crore", None)
    assert f.counterparty.value == "ABC Technologies Private Limited"
    assert f.stake_pct.value == 51.0 and f.consideration.inr == 1_200_000_000
    assert f.consideration.quote == "Rs. 120 crore"
    d = rule_fields("divestment", "Sale of 100% stake in PQR Foods Private Limited to Global Foods Inc. for a "
                                  "consideration of Rs 45.5 crore", None)
    assert d.counterparty.value == "Global Foods Inc"


def test_no_fields_when_the_text_states_none():
    assert rule_fields("acquisition", "Disclosure under Regulation 30", None) is None


# -- coverage timing ------------------------------------------------------------------------------
def test_media_within_minutes_of_the_filing_counts_as_filing_first():
    docs = [_doc(1, "media", 0), _doc(2, "filing", 5)]          # auto-generated article, 5 min earlier
    assert coverage_of(docs, T0 + dt.timedelta(days=3))["coverage"] == "both_filing_first"
    docs = [_doc(1, "media", 0), _doc(2, "filing", 60)]
    assert coverage_of(docs, T0 + dt.timedelta(days=3))["coverage"] == "both_media_first"


def test_date_only_media_is_first_only_on_an_earlier_day():
    same_day = [_doc(1, "media", 0, precision="approximate"), _doc(2, "filing", 300)]
    assert coverage_of(same_day, T0 + dt.timedelta(days=3))["coverage"] == "both_filing_first"
    day_before = [_doc(1, "media", -24 * 60, precision="approximate"), _doc(2, "filing", 300)]
    assert coverage_of(day_before, T0 + dt.timedelta(days=3))["coverage"] == "both_media_first"


# -- fusion gates ---------------------------------------------------------------------------------
def test_different_known_event_types_do_not_fuse():
    v = np.ones(4) / 2
    docs = [_doc(1, "media", 0, et="credit_rating"), _doc(2, "media", 30, et="regulatory_action")]
    assert len(fuse(docs, {1: v, 2: v}, 0.73)) == 2


def test_chaining_through_a_middle_document_is_blocked():
    a, b, c = np.array([1.0, 0, 0]), np.array([0.8, 0.6, 0]), np.array([0.28, 0.96, 0])
    docs = [_doc(1, "media", 0), _doc(2, "media", 10), _doc(3, "media", 20)]
    groups = fuse(docs, {1: a, 2: b, 3: c}, 0.73)        # c ~ b (0.80) but far from a (0.28)
    assert [len(g) for g in groups] == [2, 1]


# -- entities -------------------------------------------------------------------------------------
def test_customer_in_an_order_headline_is_not_the_subject():
    linker = EntityLinker([("KSB", "KSB", "symbol"), ("JSW Energy", "JSWENERGY", "official")],
                          {"KSB": "KSB Limited", "JSWENERGY": "JSW Energy Limited"})
    found = {m.symbol: m.mention_type for m in linker.link("KSB wins boiler feed pump order for JSW Energy").mentions}
    assert found["KSB"] == MentionType.headline and found["JSWENERGY"] == MentionType.body_once


# -- one row per story ----------------------------------------------------------------------------
def test_event_lists_count_stories_not_documents():
    with session_scope() as s:
        s.add(Security(symbol="TCS", name="Tata Consultancy Services Limited", industry="Information Technology",
                       in_nifty500=True, exchanges="NSE"))
        st = Story(first_seen_at=T0, first_source="filing", time_precision="exact", primary_event_type="order_win",
                   coverage="both_filing_first", coverage_final=True)
        s.add(st)
        s.flush()
        for i, grp in enumerate(["filing", "media", "media"]):
            d = Document(source="nse_announcement" if grp == "filing" else "rss", source_group=grp, source_id=f"d{i}",
                         title=f"TCS order {i}", published_at=T0, fetched_at=T0, status="new")
            s.add(d)
            s.flush()
            s.add(Event(document_id=d.id, story_id=st.id, symbol="TCS", event_type="order_win",
                        extraction_method="rule", extraction_confidence=0.9, event_time=T0 + dt.timedelta(minutes=i)))
        s.flush()
        items, total = list_events(s, symbol="TCS")
    assert total == 1 and len(items) == 1
