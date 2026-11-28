"""Entity linking. Aliases are a small SYNTHETIC set shaped like the real
master; headlines follow real Indian business-news phrasing."""
import pytest

from app.enums import MentionType
from pipeline.nlp.entities import EntityLinker

ALIASES = [
    ("Tata Consultancy Services Limited", "TCS", "official"), ("tata consultancy services", "TCS", "normalised"),
    ("TCS", "TCS", "symbol"), ("532540", "TCS", "symbol"),
    ("Tata Steel Limited", "TATASTEEL", "official"), ("tata steel", "TATASTEEL", "normalised"),
    ("TATASTEEL", "TATASTEEL", "symbol"),
    ("Tata", "TCS", "manual"), ("Tata", "TATASTEEL", "manual"),
    ("Larsen & Toubro Limited", "LT", "official"), ("larsen and toubro", "LT", "normalised"),
    ("L&T", "LT", "manual"), ("LT", "LT", "symbol"),
    ("Oil India Limited", "OIL", "official"), ("oil india", "OIL", "normalised"), ("OIL", "OIL", "symbol"),
    ("Infosys Limited", "INFY", "official"), ("infosys", "INFY", "normalised"), ("INFY", "INFY", "symbol"),
]
NAMES = {"TCS": "Tata Consultancy Services Limited", "TATASTEEL": "Tata Steel Limited",
         "LT": "Larsen & Toubro Limited", "OIL": "Oil India Limited", "INFY": "Infosys Limited"}


@pytest.fixture(scope="module")
def linker():
    return EntityLinker(ALIASES, NAMES)


def _by_symbol(res):
    return {m.symbol: m for m in res.mentions if m.symbol}


def test_headline_and_body_mentions(linker):
    res = linker.link("Tata Steel shares jump after Q2 profit beats estimates",
                      "Tata Steel said volumes rose. Infosys was flat. Tata Steel also cut debt.")
    m = _by_symbol(res)
    assert m["TATASTEEL"].mention_type == MentionType.headline and m["TATASTEEL"].salience == 0.8
    assert m["INFY"].mention_type == MentionType.body_once and m["INFY"].salience == 0.2
    assert "TCS" not in m                      # "Tata Steel" is the longer, unique match


def test_repeated_body_mention(linker):
    m = _by_symbol(linker.link("Markets close higher", "Infosys gained. Analysts upgraded Infosys."))
    assert m["INFY"].mention_type == MentionType.body_repeated


def test_short_name_and_symbol_and_bse_code(linker):
    m = _by_symbol(linker.link("L&T bags mega order", "Shares of TCS (BSE: 532540) rose."))
    assert m["LT"].method == "manual" and m["LT"].link_confidence == 0.9
    assert m["TCS"].method in ("symbol", "bse_code")


def test_symbols_that_are_common_words_are_not_matched(linker):
    m = _by_symbol(linker.link("OIL prices rise on supply worries", ""))
    assert "OIL" not in m                       # bare word, not the company
    assert "OIL" in _by_symbol(linker.link("Oil India Limited reports higher output", ""))


def test_group_name_is_ambiguous_and_goes_to_disambiguation(linker):
    res = linker.link("Tata group plans new semiconductor unit", "")
    assert not _by_symbol(res)
    assert res.ambiguous and res.ambiguous[0].candidates == ["TATASTEEL", "TCS"]


def test_regulator_name_containing_a_company_name_is_not_linked():
    lk = EntityLinker(ALIASES + [("Bank of India", "BANKINDIA", "official"), ("bank of india", "BANKINDIA", "normalised")],
                      {**NAMES, "BANKINDIA": "Bank of India"})
    # real RBI release title (2026-11-27 feed)
    res = lk.link("Reserve Bank of India (Payment Banks - Know Your Customer) Amendment Directions, 2026", "")
    assert "BANKINDIA" not in _by_symbol(res)
    assert "BANKINDIA" in _by_symbol(lk.link("Bank of India raises lending rates", ""))


def test_group_name_settled_by_an_exact_symbol(linker):
    res = linker.link("Tata group firm TATASTEEL cuts debt", "")
    assert set(_by_symbol(res)) == {"TATASTEEL"} and not res.ambiguous


def test_filer_is_always_present_with_full_salience(linker):
    m = _by_symbol(linker.link("Outcome of Board Meeting", "", filer="TCS"))
    assert m["TCS"].mention_type == MentionType.filer and m["TCS"].salience == 1.0


def test_unlisted_and_fuzzy_organisations(linker):
    res = linker.link("Infosys Limitd acquires Zeta Analytics Private Limited", "")
    m = _by_symbol(res)
    unlisted = [x for x in res.mentions if not x.is_listed]
    assert any("Zeta Analytics" in u.org_name for u in unlisted)
    assert "INFY" in m
