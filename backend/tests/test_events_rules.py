"""Rule-based event typing. Category strings are real NSE `desc` values;
subjects follow NSE's 'X has informed the Exchange about ...' wording."""
import pytest

from app.enums import EventType as E
from pipeline.nlp.events_rules import is_typed, type_filing

CASES = [
    # (category, subject, expected first event type or None)
    ("Analysts/Institutional Investor Meet/Con. Call Updates",
     "Titan Company Limited has informed the Exchange about Schedule of Analysts / Institutional Investors Meeting",
     E.routine),
    ("Copy of Newspaper Publication",
     "JSW Steel Limited has informed the Exchange about Copy of Newspaper Publication", E.routine),
    ("Financial Result Updates",
     "ABC Limited has submitted to the Exchange the financial results for the period ended September 30, 2026",
     E.results),
    ("Outcome of Board Meeting",
     "ABC Limited has informed the Exchange regarding Outcome of Board Meeting held on November 12, 2026: "
     "approved unaudited financial results and declared interim dividend", E.results),
    ("Board Meeting Intimation",
     "ABC Limited has informed the Exchange about Board Meeting to be held on 12-Nov-2026 to consider financial results",
     E.board_meeting_notice),
    ("Change in Directorate",
     "ABC Limited has informed the Exchange regarding appointment of Mr. X as Chief Financial Officer",
     E.management_change),
    ("Resignation",
     "ABC Limited has informed the Exchange regarding resignation of the statutory auditor", E.auditor_resignation),
    ("Credit Rating", "ABC Limited has informed the Exchange about Credit Rating", E.credit_rating),
    ("General Updates", "ABC Limited has informed the Exchange regarding receipt of order worth Rs 450 crore from NHAI",
     E.order_win),
    ("General Updates", "ABC Limited has informed the Exchange regarding acquisition of 51% stake in XYZ Pvt Ltd",
     E.acquisition),
    ("Disclosure under SEBI Takeover Regulations",
     "Disclosure under Regulation 31(1) and 31(2) of SEBI (SAST) Regulations, 2011 - creation of pledge", E.pledge),
    ("Trading Window", "ABC Limited has informed the Exchange about Closure of Trading Window", E.routine),
    ("General Updates", "ABC Limited has informed the Exchange regarding fire at its Dahej plant",
     E.operational_disruption),
    ("Updates", "ABC Limited has informed the Exchange regarding a court order passed by the High Court", E.litigation),
    ("Updates", "ABC Limited has informed the Exchange regarding a General Update", None),
    # --- regressions from real NSE filings (May 2024 / Nov 2026 sample) --------------
    ("Disclosure under SEBI Takeover Regulations",
     "Vedanta Limited has Submitted to the Exchange a copy of Disclosure under Regulation 31(4) of the Securities "
     "and Exchange Board of India (Substantial Acquisition of Shares and Takeovers) Regulations, 2011", E.routine),
    ("Monitoring Agency Report", "Monitoring Agency Report for the quarter ended March 31, 2024 with respect to QIP",
     E.routine),
    ("Suspension of Trading", "Members of the Exchange are hereby informed that the trading in Equity Shares of "
     "Abhishek Corporation Limited shall remain to be suspended", E.regulatory_action),
    ("Amalgamation/Merger", "Mahindra & Mahindra Limited has informed the Exchange about receipt of Certified Copy "
     "of Order passed by Hon ble National Company Law Tribunal", E.merger),
    ("Press Release", "Hinduja Global Solutions Limited has informed the Exchange regarding a press release titled "
     "HGS launches comprehensive cybersecurity services", None),
    ("Change in Director(s)", "ABC Limited has informed the Exchange about Change in Director(s)", E.management_change),
    ("Acquisition", "Apollo Tyres Limited has informed the Exchange about Acquisition", E.acquisition),
    ("Bagging/Receiving of orders/contracts",
     "Larsen & Toubro Limited has informed the Exchange about Bagging/Receiving of orders/contracts", E.order_win),
    ("Board Meeting Intimation", "ABC Limited has informed the Exchange about Board Meeting to be held on 12-Nov-2026 "
     "to consider Financial Results and Dividend", E.board_meeting_notice),
    ("Updates", "Megastar Foods Limited has informed the Exchange regarding 'Intimation of receipt of Show Cause "
     "Notice from SEBI'.", E.regulatory_action),
]


@pytest.mark.parametrize(("category", "subject", "expected"), CASES)
def test_rule_typing(category, subject, expected):
    hits = type_filing(category, subject)
    if expected is None:
        assert hits == [] and not is_typed(hits)
    else:
        assert hits and hits[0].event_type == expected
        assert is_typed(hits)


def test_board_outcome_carries_results_and_dividend():
    hits = type_filing("Outcome of Board Meeting",
                       "Outcome of Board Meeting: approved unaudited financial results and declared interim dividend")
    assert [h.event_type for h in hits] == [E.results, E.dividend]


def test_one_event_per_filing_outside_results():
    # an order-win filing that also mentions a 'business update' yields one event only
    hits = type_filing("General Updates", "Receipt of Development Order from BrahMos Aerospace - Business Update")
    assert [h.event_type for h in hits] == [E.order_win]


def test_court_order_is_not_an_order_win():
    hits = type_filing("Updates", "ABC Limited has informed the Exchange regarding a court order passed by the High Court")
    assert E.order_win not in [h.event_type for h in hits]


def test_routine_only_when_nothing_substantive():
    # an investor meet notice that mentions results is still routine (earnings call schedule)
    hits = type_filing("Analysts/Institutional Investor Meet/Con. Call Updates",
                       "Schedule of earnings call to discuss financial results for Q2 FY27")
    assert [h.event_type for h in hits] == [E.routine]
