"""Shared enums (spec sections 6.4, 7). Stored as strings with CHECK constraints."""
from __future__ import annotations

from enum import StrEnum


class AliasKind(StrEnum):
    official = "official"
    normalised = "normalised"
    manual = "manual"
    symbol = "symbol"


class PriceSeries(StrEnum):
    EQ = "EQ"
    BE = "BE"
    BZ = "BZ"
    RR = "RR"
    IV = "IV"


class CorpActionType(StrEnum):
    split = "split"
    bonus = "bonus"
    rights = "rights"
    demerger = "demerger"
    other = "other"


class Source(StrEnum):
    nse_announcement = "nse_announcement"
    bse_announcement = "bse_announcement"
    gdelt = "gdelt"
    rss = "rss"
    google_news = "google_news"
    rbi = "rbi"
    sebi = "sebi"
    pib = "pib"


class SourceGroup(StrEnum):
    filing = "filing"
    media = "media"
    regulator = "regulator"


SOURCE_GROUP: dict[Source, SourceGroup] = {
    Source.nse_announcement: SourceGroup.filing,
    Source.bse_announcement: SourceGroup.filing,
    Source.gdelt: SourceGroup.media,
    Source.rss: SourceGroup.media,
    Source.google_news: SourceGroup.media,
    Source.rbi: SourceGroup.regulator,
    Source.sebi: SourceGroup.regulator,
    Source.pib: SourceGroup.regulator,
}


class DocStatus(StrEnum):
    new = "new"                 # metadata stored, nothing else done
    typed = "typed"             # rule/model/LLM event type assigned
    needs_model = "needs_model" # rules could not decide; awaits classifier / LLM


class TextStatus(StrEnum):
    ok = "ok"
    no_text_layer = "no_text_layer"   # scanned PDF; OCR out of scope (spec 5)
    failed = "failed"                 # download or parse error
    not_pdf = "not_pdf"


class EventType(StrEnum):
    results = "results"
    acquisition = "acquisition"
    merger = "merger"
    divestment = "divestment"
    management_change = "management_change"
    auditor_resignation = "auditor_resignation"
    order_win = "order_win"
    credit_rating = "credit_rating"
    dividend = "dividend"
    buyback = "buyback"
    bonus_split = "bonus_split"
    fundraise = "fundraise"
    pledge = "pledge"
    insider_trade = "insider_trade"
    regulatory_action = "regulatory_action"
    litigation = "litigation"
    capex_expansion = "capex_expansion"
    operational_disruption = "operational_disruption"
    guidance_update = "guidance_update"
    macro_policy = "macro_policy"
    board_meeting_notice = "board_meeting_notice"
    routine = "routine"


class ExtractionMethod(StrEnum):
    rule = "rule"
    model = "model"
    llm = "llm"


class MentionType(StrEnum):
    filer = "filer"
    headline = "headline"
    body_repeated = "body_repeated"
    body_once = "body_once"


class Coverage(StrEnum):
    filing_only = "filing_only"
    media_only = "media_only"
    both_filing_first = "both_filing_first"
    both_media_first = "both_media_first"


class TimePrecision(StrEnum):
    exact = "exact"
    approximate = "approximate"


def values(enum: type[StrEnum]) -> list[str]:
    return [e.value for e in enum]
