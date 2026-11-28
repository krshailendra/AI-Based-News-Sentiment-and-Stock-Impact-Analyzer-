"""Sector tagging (spec 6.6). Company documents take the company's NSE industry.
Macro / regulatory / sector text uses this rules dictionary first, then the LLM
(tag_sectors) for regulator or macro documents the rules cannot place.
Sector names are the NSE industry labels of the Nifty 500 list."""
from __future__ import annotations

import re
from dataclasses import dataclass

FIN, AUTO, REALTY = "Financial Services", "Automobile and Auto Components", "Realty"
RULE_CONFIDENCE = 0.7

# (pattern, sectors, sentiment hint or None). Sentiment from rules is only a hint; the
# sector_sentiment row records method="rule" and is uncalibrated.
SECTOR_RULES: list[tuple[re.Pattern[str], list[str], str | None]] = [
    (re.compile(r"(cut|cuts|reduce[sd]?|lower[sed]*)\b.{0,40}\b(repo|policy) rate", re.I), [FIN, REALTY, AUTO], "positive"),
    (re.compile(r"(hike[sd]?|raise[sd]?|increase[sd]?)\b.{0,40}\b(repo|policy) rate", re.I), [FIN, REALTY, AUTO], "negative"),
    (re.compile(r"\b(repo rate|policy rate|monetary policy|crr|slr|liquidity|risk weights?)\b", re.I), [FIN, REALTY, AUTO], None),
    (re.compile(r"\b(nbfc|bank(s|ing)?|lenders?|microfinance|gold loans?|unsecured loans?|kyc|payment banks?|upi)\b", re.I), [FIN], None),
    (re.compile(r"\b(mutual funds?|amc|stock brokers?|fpi|derivatives|f&o|insurance|irdai)\b", re.I), [FIN], None),
    (re.compile(r"\b(crude|petrol|diesel|lpg|natural gas|windfall tax|refin(ing|ery))\b", re.I), ["Oil Gas & Consumable Fuels"], None),
    (re.compile(r"\b(steel|iron ore|aluminium|copper|zinc|coal|mining|minerals?)\b", re.I), ["Metals & Mining"], None),
    (re.compile(r"\b(power tariff|electricity|renewable|solar|wind energy|discoms?|transmission)\b", re.I), ["Power"], None),
    (re.compile(r"\b(drugs?|pharma(ceutical)?s?|usfda|cdsco|api prices|hospitals?|healthcare)\b", re.I), ["Healthcare"], None),
    (re.compile(r"\b(vehicles?|automobiles?|ev subsidy|fame|two-wheelers?|tractors?|auto parts?)\b", re.I), [AUTO], None),
    (re.compile(r"\b(housing|real estate|rera|home loans?|stamp duty)\b", re.I), [REALTY], None),
    (re.compile(r"\b(cement)\b", re.I), ["Construction Materials"], None),
    (re.compile(r"\b(infrastructure|roads?|highways?|railways?|capex outlay|metro)\b", re.I), ["Construction", "Capital Goods"], None),
    (re.compile(r"\b(defence|defense)\b", re.I), ["Capital Goods"], None),
    (re.compile(r"\b(telecom|spectrum|trai|5g)\b", re.I), ["Telecommunication"], None),
    (re.compile(r"\b(it services|software exports?|h-1b|outsourcing)\b", re.I), ["Information Technology"], None),
    (re.compile(r"\b(fmcg|consumer staples|rural demand|edible oil|sugar|tobacco|cigarettes?)\b", re.I), ["Fast Moving Consumer Goods"], None),
    (re.compile(r"\b(fertili[sz]ers?|chemicals?|agrochemicals?)\b", re.I), ["Chemicals"], None),
    (re.compile(r"\b(textiles?|cotton|garments?|apparel)\b", re.I), ["Textiles"], None),
]
MAX_RULE_SECTORS = 4


@dataclass(frozen=True)
class SectorHit:
    sector: str
    confidence: float
    method: str
    sentiment: str | None
    evidence: str


def rule_sectors(text: str) -> list[SectorHit]:
    hits: dict[str, SectorHit] = {}
    for pattern, sectors, sentiment in SECTOR_RULES:
        m = pattern.search(text)
        if not m:
            continue
        for sector in sectors:
            prev = hits.get(sector)
            if prev is None or (sentiment and not prev.sentiment):
                hits[sector] = SectorHit(sector, RULE_CONFIDENCE, "rule", sentiment, m.group(0)[:200])
    return list(hits.values())[:MAX_RULE_SECTORS]
