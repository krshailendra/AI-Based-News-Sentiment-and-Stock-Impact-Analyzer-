"""Typed `fields` per event type (spec 6.4). Validated on write and on read.

Every number and date carries the exact `quote` from the document that
supports it. Code checks the quote against the document text and drops any
value it cannot find (guideline 13: no unsupported numbers).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.enums import EventType

UNIT_MULTIPLIER = {"rupees": 1, "thousand": 1_000, "lakh": 100_000, "million": 1_000_000,
                   "crore": 10_000_000, "billion": 1_000_000_000}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quoted(_Strict):
    quote: str = Field(min_length=1, max_length=400)


class Amount(Quoted):
    value: float = Field(gt=0)
    unit: Literal["rupees", "thousand", "lakh", "million", "crore", "billion"]

    @property
    def inr(self) -> int:
        """Whole rupees (money is never stored as a float, guideline 04)."""
        return round(self.value * UNIT_MULTIPLIER[self.unit])


class Percent(Quoted):
    value: float = Field(ge=0, le=100)


class Date(Quoted):
    value: dt.date


class Text(Quoted):
    value: str = Field(min_length=1, max_length=200)


class ResultsFields(_Strict):
    period: Text | None = None
    basis: Literal["standalone", "consolidated"] | None = None
    revenue: Amount | None = None
    pat: Amount | None = None
    eps: Quoted | None = None        # numeric EPS lives in `earnings` (XBRL); LLM only quotes it


class DealFields(_Strict):           # acquisition / merger / divestment
    counterparty: Text | None = None
    stake_pct: Percent | None = None
    consideration: Amount | None = None
    counterparty_listed: bool | None = None


class ManagementChangeFields(_Strict):
    person: Text | None = None
    role: Literal["CEO", "MD", "CFO", "director", "KMP", "auditor", "chairman", "company_secretary", "other"] | None = None
    action: Literal["appointed", "resigned", "removed", "retired", "other"] | None = None
    effective_date: Date | None = None


class AuditorResignationFields(_Strict):
    auditor: Text | None = None
    reason: Text | None = None


class OrderWinFields(_Strict):
    client: Text | None = None
    value: Amount | None = None
    duration: Text | None = None


class CreditRatingFields(_Strict):
    agency: Text | None = None
    instrument: Text | None = None
    old_rating: Text | None = None
    new_rating: Text | None = None
    action: Literal["upgrade", "downgrade", "reaffirm", "watch", "assign", "withdraw"] | None = None


class PayoutFields(_Strict):         # dividend / buyback / bonus_split
    amount_per_share: Amount | None = None
    total_amount: Amount | None = None
    ratio: Text | None = None
    record_date: Date | None = None


class FundraiseFields(_Strict):
    instrument: Literal["QIP", "rights", "preferential", "NCD", "IPO", "commercial_paper", "other"] | None = None
    amount: Amount | None = None


class PledgeFields(_Strict):
    promoter: Text | None = None
    action: Literal["created", "released", "invoked"] | None = None
    pct_of_holding: Percent | None = None


class InsiderTradeFields(_Strict):
    person: Text | None = None
    side: Literal["buy", "sell"] | None = None
    value: Amount | None = None


class RegulatoryActionFields(_Strict):
    regulator: Text | None = None
    action: Text | None = None
    penalty: Amount | None = None


class LitigationFields(_Strict):
    counterparty: Text | None = None
    forum: Text | None = None
    amount_at_stake: Amount | None = None


class CapexFields(_Strict):
    capacity: Text | None = None
    amount: Amount | None = None


class DisruptionFields(_Strict):
    kind: Literal["fire", "strike", "shutdown", "cyber", "accident", "flood", "other"] | None = None
    facility: Text | None = None


class GuidanceFields(_Strict):
    metric: Text | None = None
    direction: Literal["up", "down", "maintained"] | None = None


class MacroPolicyFields(_Strict):
    issuer: Literal["RBI", "SEBI", "Govt", "other"] | None = None
    measure: Text | None = None
    affected_sectors: list[str] = Field(default_factory=list)


class BoardMeetingFields(_Strict):
    purpose: Text | None = None
    date: Date | None = None


FIELDS_BY_TYPE: dict[EventType, type[_Strict]] = {
    EventType.results: ResultsFields,
    EventType.acquisition: DealFields,
    EventType.merger: DealFields,
    EventType.divestment: DealFields,
    EventType.management_change: ManagementChangeFields,
    EventType.auditor_resignation: AuditorResignationFields,
    EventType.order_win: OrderWinFields,
    EventType.credit_rating: CreditRatingFields,
    EventType.dividend: PayoutFields,
    EventType.buyback: PayoutFields,
    EventType.bonus_split: PayoutFields,
    EventType.fundraise: FundraiseFields,
    EventType.pledge: PledgeFields,
    EventType.insider_trade: InsiderTradeFields,
    EventType.regulatory_action: RegulatoryActionFields,
    EventType.litigation: LitigationFields,
    EventType.capex_expansion: CapexFields,
    EventType.operational_disruption: DisruptionFields,
    EventType.guidance_update: GuidanceFields,
    EventType.macro_policy: MacroPolicyFields,
    EventType.board_meeting_notice: BoardMeetingFields,
}

_WS = re.compile(r"\s+")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip().lower()


def _numbers(s: str) -> set[float]:
    out = set()
    for m in _NUM.findall(s):
        try:
            out.add(float(m.replace(",", "")))
        except ValueError:
            continue
    return out


def verify_spans(fields: BaseModel, document: str) -> tuple[BaseModel, list[str]]:
    """Drop every quoted value whose quote is not in the document, and every
    number not present inside its own quote. Returns (clean_fields, dropped)."""
    doc = _norm(document)
    dropped: list[str] = []
    updates: dict[str, object] = {}
    for name in type(fields).model_fields:
        value = getattr(fields, name)
        if not isinstance(value, Quoted):
            continue
        quote = _norm(value.quote)
        ok = quote in doc
        if ok and isinstance(value, (Amount, Percent)):
            ok = value.value in _numbers(value.quote)
        if ok and isinstance(value, Date):
            ok = bool(_NUM.search(value.quote))
        if not ok:
            dropped.append(name)
            updates[name] = None
    return fields.model_copy(update=updates), dropped


def validate_fields(event_type: str, data: dict | None) -> BaseModel | None:
    """Validate stored `fields` JSON for its event type (on write and read).
    The `_meta` provenance block (method, model, prompt version) is not a field."""
    model = FIELDS_BY_TYPE.get(EventType(event_type))
    if model is None or data is None:
        return None
    return model.model_validate({k: v for k, v in data.items() if k != "_meta"})
