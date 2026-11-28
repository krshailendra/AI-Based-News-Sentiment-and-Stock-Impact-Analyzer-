"""Rule-based field extraction (spec 6.4), the first step of the cascade before the LLM.

Management changes and deals are usually stated in the filing subject and its first paragraph
("Appointment of Ms. X as Company Secretary w.e.f. December 01, 2026", "acquisition of 51% stake in
Y Private Limited for Rs. 120 crore"). Each value keeps the exact text it came from as its `quote`
(guideline 13: every number is traceable to the document). Only fields the text states are filled.
"""
from __future__ import annotations

import datetime as dt
import re

from pydantic import BaseModel

from app.schemas.event_fields import Amount, Date, DealFields, ManagementChangeFields, Percent, Text

DEAL_TYPES = {"acquisition", "merger", "divestment"}
RULE_TYPES = DEAL_TYPES | {"management_change", "credit_rating"}

_PERSON = re.compile(r"\b(?:Mr|Ms|Mrs|Dr|Shri|Smt|Prof|CA|CS)\.?\s+((?:[A-Z][A-Za-z'-]*\.?\s?){1,6})")
# a name ends where the role or the sentence starts ("Mr X Chief Growth Officer", "Ms Y as CFO")
_NAME_STOP = re.compile(r"\s(?:Chief|Managing|Director|Company|Secretary|Independent|Executive|Additional|Whole|Non|"
                        r"as|Senior|Officer|CFO|CEO|MD|KMP|Chairman|Chairperson|Auditor|Compliance|President|Head|"
                        r"from|with|of|the|and|on|DIN|Group|Vice|General|Manager)\b.*$")
_ROLES: list[tuple[str, re.Pattern[str]]] = [
    ("MD", re.compile(r"\bmanaging director\b|\bMD\b", re.I)),
    ("CEO", re.compile(r"\bchief executive officer\b|\bCEO\b", re.I)),
    ("CFO", re.compile(r"\bchief financial officer\b|\bCFO\b", re.I)),
    ("company_secretary", re.compile(r"\bcompany secretary\b|\bcompliance officer\b", re.I)),
    ("chairman", re.compile(r"\bchair(?:man|person|woman)\b", re.I)),
    ("auditor", re.compile(r"\bauditors?\b", re.I)),
    ("director", re.compile(r"\bdirectors?\b", re.I)),
    ("KMP", re.compile(r"\bkey managerial personnel\b|\bKMP\b|\bsenior management(?: personnel)?\b|\bchief \w+ officer\b",
                       re.I)),
]
_ACTIONS: list[tuple[str, re.Pattern[str]]] = [
    ("resigned", re.compile(r"\bresign(?:s|ed|ation)?\b", re.I)),
    ("retired", re.compile(r"\bretire(?:s|d|ment)?\b|\bsuperannuation\b", re.I)),
    ("removed", re.compile(r"\bremov(?:al|ed)\b", re.I)),
    ("appointed", re.compile(r"\b(?:re-?)?appoint(?:s|ed|ment)?\b|\bdesignat(?:ed|ion)\b|\belevat(?:ed|ion)\b|"
                             r"\binduct(?:ed|ion)\b|\bnamed as\b", re.I)),
    ("other", re.compile(r"\bcessation\b|\bceased?\b|\bcompletion of (?:his|her|the) (?:term|tenure)\b", re.I)),
]
_MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December|"
           "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec")
_DATE = (rf"(\d{{1,2}})(?:st|nd|rd|th)?[\s,-]+({_MONTHS})[\s,.-]+(\d{{4}})"
         rf"|({_MONTHS})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})"
         r"|(\d{1,2})[./-](\d{1,2})[./-](\d{4})")
_EFFECTIVE = re.compile(r"(?:w\.?\s?e\.?\s?f\.?|with effect from|effective (?:from|date)?|close of business hours? on)"
                        rf"\s*:?\s*(?:the\s+)?({_DATE})", re.I)
_PCT = re.compile(r"(\d{1,3}(?:\.\d{1,4})?)\s?(?:%|per\s?cent|percent)", re.I)
_STAKE_CTX = re.compile(r"stake|equity|share ?capital|shareholding|voting|paid[- ]up|shares", re.I)
_AMOUNT = re.compile(r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lacs?|million|mn|billion|bn)?\b", re.I)
_UNITS = {"crore": "crore", "crores": "crore", "cr": "crore", "cr.": "crore", "lakh": "lakh", "lakhs": "lakh",
          "lac": "lakh", "lacs": "lakh", "million": "million", "mn": "million", "billion": "billion", "bn": "billion"}
_CONSIDERATION_CTX = re.compile(r"consideration|for a (?:total|cash)|purchase price|valu(?:e|ation)|deal|"
                                r"cost of acquisition|aggregate|amounting|investment of|for an amount", re.I)
# company names are case-sensitive (capitalised words + a legal suffix); keywords use (?i:...)
_COMPANY = (r"(?:M/s\.?\s+)?([A-Z][\w&.'()-]*(?:\s+(?:[A-Z][\w&.'()-]*|and|of|&)){0,7}\s+"
            r"(?:Private\s+Limited|Pvt\.?\s+Ltd\.?|Limited|Ltd\.?|LLP|Inc\.?|GmbH|B\.?V\.?|Pte\.?\s+Ltd\.?|LLC|plc|S\.?A\.?))")
_COUNTERPARTY: dict[str, list[re.Pattern[str]]] = {
    "acquisition": [re.compile(
        r"(?i:\b(?:acquisition of|acquire|acquiring|stake in|investment in|shares of|equity of))\s+"
        r"(?:(?i:(?:up to|upto|about|approx\.?)\s*)?[\d.]+\s?%\s+(?i:(?:stake|equity|shareholding)\s+)?"
        r"(?i:(?:in|of)\s+)?(?i:the\s+)?(?i:equity\s+)?(?i:share capital of\s+)?)?" + _COMPANY)],
    # divestment: the counterparty is the buyer
    "divestment": [re.compile(r"(?i:\b(?:to|in favour of))\s+" + _COMPANY),
                   re.compile(r"(?i:\b(?:sale|divest\w*|disinvest\w*|transfer) of)\s+(?:[\d.]+\s?%\s+)?"
                              r"(?i:(?:stake|shares|equity|shareholding)\s+)?(?i:(?:in|of)\s+)?" + _COMPANY)],
    "merger": [re.compile(r"(?i:\b(?:amalgamation|merger) of)\s+" + _COMPANY),
               re.compile(r"(?i:\bwith)\s+" + _COMPANY)],
}


def _quote(text: str, m: re.Match) -> str:
    return text[m.start():m.end()].strip()[:400]


def _parse_date(m: re.Match | None) -> dt.date | None:
    if m is None:
        return None
    g = m.groups()
    try:
        if g[0]:
            return dt.datetime.strptime(f"{int(g[0])} {g[1][:3]} {g[2]}", "%d %b %Y").date()
        if g[3]:
            return dt.datetime.strptime(f"{int(g[4])} {g[3][:3]} {g[5]}", "%d %b %Y").date()
        if g[6]:
            return dt.date(int(g[8]), int(g[7]), int(g[6]))        # Indian filings write dd-mm-yyyy
    except ValueError:
        return None
    return None


def _first(patterns: list[tuple[str, re.Pattern[str]]], *texts: str) -> str | None:
    for t in texts:
        for value, rx in patterns:
            if rx.search(t):
                return value
    return None


def management_fields(title: str, text: str) -> ManagementChangeFields | None:
    head = text[:2500]
    out: dict = {}
    m = _PERSON.search(title) or _PERSON.search(head)
    if m:
        name = _NAME_STOP.sub("", re.sub(r"\s+", " ", m.group(1))).strip(" .,")
        if len(name.replace(".", " ").split()) >= 2 and len(name) <= 80:
            out["person"] = Text(value=name, quote=_quote(m.string, m))
    role = _first(_ROLES, title, head)
    if role:
        out["role"] = role
    action = _first(_ACTIONS, title, head)
    if action:
        out["action"] = action
    for t in (title, head):
        e = _EFFECTIVE.search(t)
        if e:
            d = _parse_date(re.match(_DATE, e.group(1)))
            if d and dt.date(2000, 1, 1) <= d <= dt.date(2100, 1, 1):
                out["effective_date"] = Date(value=d, quote=_quote(t, e))
                break
    return ManagementChangeFields(**out) if out.get("person") or out.get("action") else None


def _unit(raw: str | None) -> str:
    if not raw:
        return "rupees"
    r = raw.lower()
    return _UNITS.get(r) or _UNITS.get(r.rstrip("s")) or _UNITS.get(r.rstrip(".")) or "rupees"


def deal_fields(event_type: str, title: str, text: str, filer_name: str | None = None) -> DealFields | None:
    head = text[:3000]
    out: dict = {}
    for t in (title, head):
        for m in _PCT.finditer(t):
            ctx = t[max(0, m.start() - 60):m.end() + 60]
            v = float(m.group(1))
            if 0 < v <= 100 and _STAKE_CTX.search(ctx):
                out["stake_pct"] = Percent(value=v, quote=_quote(t, m))
                break
        if "stake_pct" in out:
            break
    for t in (title, head):
        for m in _AMOUNT.finditer(t):
            ctx = t[max(0, m.start() - 80):m.end() + 20]
            try:
                v = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if v > 0 and _CONSIDERATION_CTX.search(ctx):
                out["consideration"] = Amount(value=v, unit=_unit(m.group(2)), quote=_quote(t, m))
                break
        if "consideration" in out:
            break
    own = re.sub(r"\W+", " ", (filer_name or "").lower()).strip()
    for rx in _COUNTERPARTY.get(event_type, []):
        for t in (title, head):
            for m in rx.finditer(t):
                name = next((g for g in m.groups() if g), None)
                if not name:
                    continue
                name = re.sub(r"\s+", " ", name).strip(" ,.")
                if own and re.sub(r"\W+", " ", name.lower()).strip() == own:
                    continue                    # the filer itself, not the counterparty
                out["counterparty"] = Text(value=name[:200], quote=_quote(t, m))
                break
            if "counterparty" in out:
                break
        if "counterparty" in out:
            break
    return DealFields(**out) if out else None


_RATING_ACTIONS: list[tuple[str, re.Pattern[str]]] = [
    ("downgrade", re.compile(r"\bdown-?grade[ds]?\b", re.I)),
    ("upgrade", re.compile(r"\bup-?grade[ds]?\b", re.I)),
    # an outlook change or rating watch is not a rating change
    ("watch", re.compile(r"\boutlook (?:revised|changed)\b|\brating watch\b|\bwatch with\b|\b(?:negative|positive|"
                         r"developing) implications\b|\bunder watch\b", re.I)),
    ("withdraw", re.compile(r"\bwithdraw(?:n|al)?\b", re.I)),
    ("reaffirm", re.compile(r"\breaffirm(?:s|ed|ation)?\b|\bre-?affirm\w*|\bretain(?:s|ed)?\b|\bmaintain(?:s|ed)?\b", re.I)),
    ("assign", re.compile(r"\bassign(?:s|ed|ment)?\b|\bnew rating\b", re.I)),
]
_AGENCY = re.compile(r"\b(CRISIL|ICRA|CARE(?: Ratings)?|India Ratings|Ind-Ra|Brickwork|Acuit[eé]|Infomerics|"
                     r"Moody'?s|S&P(?: Global)?|Fitch)\b", re.I)


def credit_rating_fields(title: str, text: str) -> BaseModel | None:
    from app.schemas.event_fields import CreditRatingFields

    head = text[:2500]
    out: dict = {}
    action = _first(_RATING_ACTIONS, title, head)
    if action:
        out["action"] = action
    for t in (title, head):
        m = _AGENCY.search(t)
        if m:
            out["agency"] = Text(value=m.group(1), quote=_quote(t, m))
            break
    return CreditRatingFields(**out) if out else None


def rule_fields(event_type: str, title: str, text: str | None, filer_name: str | None = None) -> BaseModel | None:
    text = text or ""
    if event_type == "credit_rating":
        return credit_rating_fields(title, text)
    if event_type == "management_change":
        return management_fields(title, text)
    if event_type in DEAL_TYPES:
        return deal_fields(event_type, title, text, filer_name)
    return None
