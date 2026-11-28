"""Story fusion, coverage and day-0 cutoff. Documents and vectors are SYNTHETIC."""
import datetime as dt

import numpy as np
import pytest

from pipeline.nlp.stories import Doc, coverage_of, day0_cutoff, fuse, primary_event
from pipeline.prices.calendar import TradingCalendar

UTC = dt.UTC
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CAL = TradingCalendar([dt.date(2025, 3, d) for d in (3, 4, 5, 6, 7, 10)])


def doc(i, group, hours, companies=("TCS",), et=None, conf=0.0, sectors=()):
    t = dt.datetime(2025, 3, 4, 4, 0, tzinfo=UTC) + dt.timedelta(hours=hours)   # 09:30 IST + hours
    return Doc(i, group, t, "exact", f"doc {i}", "", set(companies), set(sectors), et, conf, None)


def vec(*xs):
    v = np.array(xs, dtype=float)
    return v / np.linalg.norm(v)


SAME, OTHER = vec(1, 0.1, 0), vec(0, 0, 1)


def test_filing_and_article_about_the_same_thing_fuse():
    docs = [doc(1, "filing", 0, et="order_win", conf=0.9), doc(2, "media", 3)]
    groups = fuse(docs, {1: SAME, 2: SAME})
    assert [[d.id for d in g] for g in groups] == [[1, 2]]


def test_window_company_and_similarity_all_required():
    base = doc(1, "filing", 0, et="order_win", conf=0.9)
    late = doc(2, "media", 49)                              # outside 48 h
    other_company = doc(3, "media", 1, companies=("INFY",))
    dissimilar = doc(4, "media", 2)
    groups = fuse([base, other_company, dissimilar, late], {1: SAME, 2: SAME, 3: SAME, 4: OTHER})
    assert len(groups) == 4                                # one document per story here


def test_a_document_joins_at_most_one_story():
    docs = [doc(1, "media", 0, companies=("TCS",)), doc(2, "media", 1, companies=("INFY",)),
            doc(3, "media", 2, companies=("TCS", "INFY"))]
    groups = fuse(docs, {1: SAME, 2: SAME, 3: SAME})
    ids = [d.id for g in groups for d in g]
    assert sorted(ids) == [1, 2, 3] and len(ids) == len(set(ids))


def test_exact_duplicate_filings_fuse_without_embeddings():
    a, b = doc(1, "filing", 0, et="results", conf=0.95), doc(2, "filing", 1, et="results", conf=0.95)
    a.day0 = b.day0 = dt.date(2025, 3, 4)
    assert len(fuse([a, b], {})) == 1


@pytest.mark.parametrize(("groups", "expected"), [
    (["filing"], "filing_only"), (["media"], "media_only"), (["regulator"], "media_only"),
    (["filing", "media"], "both_filing_first"), (["media", "filing"], "both_media_first"),
])
def test_coverage_labels(groups, expected):
    docs = [doc(i, g, i) for i, g in enumerate(groups)]
    assert coverage_of(docs, docs[0].published + dt.timedelta(days=3))["coverage"] == expected


def test_media_lead_and_final_flag():
    docs = [doc(1, "media", 0), doc(2, "filing", 2)]
    c = coverage_of(docs, docs[0].published + dt.timedelta(hours=10))
    assert c["media_lead_minutes"] == 120.0 and c["coverage_final"] is False    # window still open


def test_primary_event_ties_go_to_the_filing():
    docs = [doc(1, "media", 0, et="order_win", conf=0.9), doc(2, "filing", 1, et="acquisition", conf=0.9)]
    assert primary_event(docs) == "acquisition"
    assert primary_event([doc(3, "media", 0)]) is None


def test_day0_cutoff_never_includes_post_open_documents():
    intraday = doc(1, "filing", 0)                         # 09:30 IST on a trading day
    assert day0_cutoff(intraday, CAL) == intraday.published
    evening = Doc(2, "filing", dt.datetime(2025, 3, 4, 18, 0, tzinfo=IST).astimezone(UTC), "exact", "", "",
                  {"TCS"}, set(), None, 0.0, None)
    cut = day0_cutoff(evening, CAL)
    assert cut < dt.datetime(2025, 3, 5, 9, 15, tzinfo=IST)     # before the next session opens
