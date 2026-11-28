"""Quarterly results from NSE XBRL (spec 6.5, guideline 16), for SUE.

Two listings, both verified 2026-11-27:
- /api/corporates-financial-results?index=equities&symbol=S&period=Quarterly
  (results filed up to early 2025, history back to 2005)
- /api/integrated-filing-results?symbol=S&page=P&size=N
  (SEBI "Integrated Filing (Financial)" from Q3 FY25 onward)
Each row links an XBRL file. Tag local names are the same in both eras
(prefix `in-bse-fin:` before, `in-capmkt:` after); context `OneD` is the quarter.
The first-filed version of each (quarter, basis) is kept, so later
restatements never enter SUE (no lookahead).
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from app.timeutil import parse_ist
from pipeline.ingest.http import PoliteClient, RequestFailedError, is_json, raw_path

log = logging.getLogger("ingest.results")

OLD_API = "https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol={sym}&period=Quarterly"
NEW_API = "https://www.nseindia.com/api/integrated-filing-results?symbol={sym}&page={page}&size={size}"
REFERER_OLD = "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"
REFERER_NEW = "https://www.nseindia.com/companies-listing/corporate-integrated-filing"
EPS_TAGS = ["BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
            "BasicEarningsLossPerShareFromContinuingOperations", "BasicEarningsPerShareAfterExtraordinaryItems",
            "BasicEarningsPerShareBeforeExtraordinaryItems"]
PAT_TAGS = ["ProfitLossForPeriod", "ProfitLossForThePeriod", "ProfitLossAfterTaxAndBeforeExtraordinaryItems",
            "ProfitLossForPeriodFromContinuingOperations"]
REVENUE_TAGS = ["RevenueFromOperations", "TotalRevenueFromOperations", "InterestEarned", "Revenue", "Income"]
UNIT_TOLERANCE = 0.05          # |EPS x shares / PAT - 1| above this is flagged (guideline 16)


@dataclass(frozen=True)
class ResultFiling:
    symbol: str
    period_end: dt.date
    basis: str               # consolidated | standalone
    filed_at: dt.datetime
    xbrl_url: str


def _basis(value: str | None) -> str | None:
    v = (value or "").lower()
    if v.startswith("consol"):
        return "consolidated"
    if v.startswith(("non-consol", "standalone", "non consol")):
        return "standalone"
    return None


def _date(value: str | None) -> dt.date | None:
    for fmt in ("%d-%b-%Y", "%d-%B-%Y"):
        try:
            return dt.datetime.strptime((value or "").strip().title(), fmt).date()
        except ValueError:
            continue
    return None


def list_filings(client: PoliteClient, symbol: str, since: dt.date) -> list[ResultFiling]:
    """Quarterly results filings with an XBRL file, both eras, earliest version per (quarter, basis)."""
    import json

    out: list[ResultFiling] = []
    cache = raw_path("results_lists", f"{symbol}_old.json")
    path, _ = client.fetch_to_cache(OLD_API.format(sym=symbol), cache, referer=REFERER_OLD, accept="application/json",
                                    is_nse=True, min_bytes=2, validate=is_json)
    if path is not None:
        rows = json.loads(path.read_text(encoding="utf-8"))
        rows = rows if isinstance(rows, list) else rows.get("data", [])
        for r in rows:
            end, basis, url = _date(r.get("toDate")), _basis(r.get("consolidated")), r.get("xbrl") or ""
            filed = parse_ist(r.get("broadCastDate")) or parse_ist(r.get("exchdisstime"))
            if end and basis and filed and url.endswith(".xml") and end >= since:
                out.append(ResultFiling(symbol, end, basis, filed, url))
    page, size = 1, 40
    while True:
        cache = raw_path("results_lists", f"{symbol}_integrated_p{page}.json")
        try:
            path, _ = client.fetch_to_cache(NEW_API.format(sym=symbol, page=page, size=size), cache,
                                            referer=REFERER_NEW, accept="application/json", is_nse=True,
                                            min_bytes=2, validate=is_json)
        except RequestFailedError as exc:
            log.warning("integrated filings %s page %d: %s", symbol, page, exc)
            break
        if path is None:
            break
        data = json.loads(path.read_text(encoding="utf-8"))
        for r in data.get("data", []):
            url = r.get("xbrl") or ""
            if "GOVERNANCE" in url.upper() or not url.endswith(".xml"):
                continue
            end, basis = _date(r.get("qe_Date")), _basis(r.get("consolidated"))
            filed = parse_ist(r.get("broadcast_Date")) or parse_ist(r.get("creation_Date"))
            if end and basis and filed and end >= since:
                out.append(ResultFiling(symbol, end, basis, filed, url))
        if page * size >= int(data.get("totalCount") or 0):
            break
        page += 1
    first: dict[tuple, ResultFiling] = {}
    for f in sorted(out, key=lambda f: f.filed_at):
        first.setdefault((f.period_end, f.basis), f)
    return sorted(first.values(), key=lambda f: (f.period_end, f.basis))


def _value(xml: str, tags: list[str], context: str = "OneD") -> str | None:
    for tag in tags:
        m = re.search(rf"<[A-Za-z\-]+:{tag}\b[^>]*contextRef=\"{context}\"[^>]*>([^<]*)<", xml)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def _num(v: str | None) -> float | None:
    try:
        return float(v.replace(",", "")) if v is not None else None
    except ValueError:
        return None


@dataclass(frozen=True)
class XbrlResult:
    period_start: dt.date | None
    period_end: dt.date | None
    basis: str | None
    eps: float | None
    pat: float | None
    revenue: float | None
    shares: float | None
    unit_check_ok: bool | None
    is_quarter: bool


def parse_xbrl(xml: str) -> XbrlResult:
    start = _value(xml, ["DateOfStartOfReportingPeriod"])
    end = _value(xml, ["DateOfEndOfReportingPeriod"])
    ps = dt.date.fromisoformat(start) if start else None
    pe = dt.date.fromisoformat(end) if end else None
    eps, pat = _num(_value(xml, EPS_TAGS)), _num(_value(xml, PAT_TAGS))
    paid, fv = _num(_value(xml, ["PaidUpValueOfEquityShareCapital"])), _num(_value(xml, ["FaceValueOfEquityShareCapital"]))
    shares = paid / fv if paid and fv else None
    check = None
    if eps and pat and shares and abs(pat) > 0:
        check = abs(eps * shares / pat - 1) <= UNIT_TOLERANCE
    is_quarter = bool(ps and pe and 80 <= (pe - ps).days <= 95)
    return XbrlResult(ps, pe, _basis(_value(xml, ["NatureOfReportStandaloneConsolidated"])), eps, pat,
                      _num(_value(xml, REVENUE_TAGS)), shares, check, is_quarter)


def fetch_xbrl(client: PoliteClient, f: ResultFiling) -> tuple[XbrlResult | None, Path | None]:
    cache = raw_path("results_xbrl", f"{f.symbol}_{f.period_end:%Y%m%d}_{f.basis}.xml", when=f.period_end)
    try:
        path, _ = client.fetch_to_cache(f.xbrl_url, cache, referer="https://www.nseindia.com/", accept="*/*",
                                        is_nse=True, min_bytes=500, allow_status=(404,),
                                        validate=lambda b: b.lstrip()[:1] == b"<")
    except RequestFailedError as exc:
        log.warning("xbrl %s: %s", f.xbrl_url, exc)
        return None, None
    if path is None:
        return None, None
    return parse_xbrl(path.read_text(encoding="utf-8", errors="replace")), path
