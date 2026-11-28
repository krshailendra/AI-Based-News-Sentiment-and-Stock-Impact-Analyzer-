"""XBRL parsing on REAL NSE result files (TCS): pre-2025 results format and
the 2025+ Integrated Filing format."""
import datetime as dt

from pipeline.ingest.results import parse_xbrl


def test_old_format_tcs_q3_fy25(phase0):
    r = parse_xbrl((phase0 / "tcs_results_sample.xml").read_text(encoding="utf-8"))
    assert r.period_start == dt.date(2024, 10, 1) and r.period_end == dt.date(2024, 12, 31) and r.is_quarter
    assert r.basis == "consolidated"
    assert r.eps == 34.21 and r.pat == 124_440_000_000 and r.revenue == 639_730_000_000
    assert r.shares == 3_620_000_000
    # EPS x shares (34.21 x 3.62 bn = 123.8 bn) vs PAT 124.44 bn (incl. minority): within 5%
    assert r.unit_check_ok is True


def test_integrated_filing_format_tcs_q2_fy27(phase0):
    r = parse_xbrl((phase0 / "tcs_integrated_sample.xml").read_text(encoding="utf-8"))
    assert (r.period_start, r.period_end) == (dt.date(2026, 7, 1), dt.date(2026, 9, 30)) and r.is_quarter
    assert r.basis == "consolidated" and r.eps == 38.37 and r.pat == 139_340_000_000
    assert r.revenue == 731_880_000_000


def test_missing_tags_give_none_not_errors():
    r = parse_xbrl("<xbrl></xbrl>")
    assert r.eps is None and r.pat is None and not r.is_quarter and r.unit_check_ok is None
