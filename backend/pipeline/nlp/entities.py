"""Entity linking: every company mention in a document (spec 6.6).

1. Exact multi-pattern match (Aho-Corasick) of normalised company names and
   manual short names against the normalised text; NSE symbols only where the
   text has them in capitals; BSE scrip codes only next to "BSE" / "scrip code".
2. Fuzzy match (rapidfuzz) of organisation-like spans ("X Y Limited") that
   found no exact alias.
3. Aliases that map to several companies (group names: Tata, Adani, Bajaj,
   HDFC ...) are ambiguous; they go to the LLM with the sentence and the
   candidate list, and the LLM may only pick a candidate or "none".
Unmatched organisation-like spans are stored as unlisted organisations.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import ahocorasick
from rapidfuzz import fuzz, process

from app.enums import MentionType
from pipeline.ingest.securities import normalise_name

SALIENCE = {MentionType.filer: 1.0, MentionType.headline: 0.8, MentionType.body_repeated: 0.5,
            MentionType.body_once: 0.2}
CONF_NAME, CONF_MANUAL, CONF_SYMBOL, CONF_SHORT_SYMBOL, CONF_BSE_CODE = 0.95, 0.9, 0.8, 0.6, 0.95
FUZZY_MIN_SCORE = 92
CONF_LLM = 0.75

# Symbols that are also everyday words or common abbreviations: never matched as bare symbols.
_SYMBOL_STOP = {"OIL", "ONE", "ALL", "BSE", "NSE", "RBI", "SEBI", "IPO", "GST", "CEO", "CFO", "MD", "USD", "INR",
                "EPS", "PAT", "FY", "Q1", "Q2", "Q3", "Q4", "AI", "EV", "IT", "THE", "AND", "FOR", "NEW", "BIG",
                "GOLD", "STAR", "IDEA", "POWER", "BANK", "INDIA", "MAX", "PLUS", "TOP", "BEST", "GOOD", "HIGH",
                "LOW", "BOX", "SUN", "SIGNAL", "EPL", "UNO", "KEY", "VIP", "PRO", "ASK", "FACT", "CUB"}
_ORG_SPAN = re.compile(
    r"\b((?:[A-Z][\w&.'-]*\s+){0,5}[A-Z][\w&.'-]*\s+(?:Limited|Ltd\.?|Pvt\.? Ltd\.?|Private Limited|Inc\.?|LLP|"
    r"Corporation|Corp\.?|Holdings|Industries|Bank|Finance|Group))\b")
# Regulators, exchanges and institutions whose names contain a listed company's name
# ("Reserve Bank of India" contains "Bank of India"). Matched as the longer phrase, linked to nothing.
BLOCKER_PHRASES = ["Reserve Bank of India", "Securities and Exchange Board of India", "National Stock Exchange",
                   "Bombay Stock Exchange", "Insurance Regulatory and Development Authority of India",
                   "Small Industries Development Bank of India", "Export-Import Bank of India",
                   "National Bank for Agriculture and Rural Development", "Government of India",
                   "Competition Commission of India", "Telecom Regulatory Authority of India",
                   "Pension Fund Regulatory and Development Authority", "International Monetary Fund",
                   "World Bank", "Asian Development Bank", "New Development Bank",
                   # merchant bankers / brokers acting for another company (offer managers, not the subject)
                   "Kotak Mahindra Capital Company", "Kotak Mahindra Capital", "Kotak Securities",
                   "SBI Capital Markets", "SBICAP Securities", "Axis Capital", "ICICI Securities",
                   "HDFC Securities", "IDBI Capital Markets", "Kotak Neo", "Kotak Institutional Equities",
                   # fund and insurance arms named as shareholders (SAST filings), not the listed parent
                   "Kotak Mutual Fund", "Kotak Mahindra Mutual Fund", "Kotak Mahindra Asset Management",
                   "Kotak Mahindra AMC", "Kotak Alternate Asset Managers", "Kotak Mahindra Life Insurance",
                   "Kotak Mahindra Prime", "Kotak Mahindra Investments", "Kotak Mahindra Trustee",
                   "SBI Mutual Fund", "SBI Funds Management", "Axis Mutual Fund", "Axis Asset Management",
                   "ICICI Prudential Mutual Fund", "Aditya Birla Sun Life Mutual Fund", "IDBI Mutual Fund"]
# A firm named only as the analyst ("says Kotak", "Jefferies upgrades X") is not the story's subject.
# ("Kotak says it will raise funds" is the company speaking, so "says" counts only before the name.)
_ANALYST_AFTER = re.compile(r"^ (?:sees|retains|maintains|upgrades|downgrades|initiates coverage|names|picks|"
                            r"recommends|is bullish|is bearish|raises target|cuts target|target price|"
                            r"institutional equities|research|analysts?)\b")
_ANALYST_BEFORE = re.compile(r"\b(?:according to|says|brokerage|broking firm|analysts at|research firm) $")
_BSE_CODE = re.compile(r"(?:BSE(?:\s+(?:code|scrip))?|scrip\s+code)\s*[:\-]?\s*(\d{6})\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
# Listed exchanges whose ticker is also the venue's name. Linked only when the text treats
# them as a company ("BSE Ltd", "BSE shares", "shares of MCX"), not as a trading venue.
VENUE_TICKERS = {"BSE", "MCX"}
# "BSE Limited" alone is how filings address the exchange ("To, BSE Limited"), so a company word must follow.
_VENUE_AS_COMPANY_AFTER = re.compile(
    r"(?:\s+(?:Ltd\.?|Limited|India Ltd\.?|India Limited))?"
    r"(?:\s+(?:shares?|stock|share price|scrip|Q[1-4]|results?|profit|net profit|revenue|dividend|board)\b"
    r"|['’]s?\s+(?:shares?|stock|profit|revenue|Q[1-4]|results?|board|CEO|MD)\b)", re.I)
_VENUE_AS_COMPANY_BEFORE = re.compile(r"\b(?:shares? of|stake in|stocks? like|buy|sell)\s+$", re.I)


def _venue_as_company(ticker: str, text: str, m: re.Match | None = None) -> bool:
    """True if some mention of the venue ticker in `text` (or the given match) reads as the company."""
    matches = [m] if m is not None else re.finditer(rf"\b{ticker}\b", text, re.I)
    return any(not _VENUE_BEFORE.search(text[:x.start()])
               and (_VENUE_AS_COMPANY_AFTER.match(text, x.end()) or _VENUE_AS_COMPANY_BEFORE.search(text[:x.start()]))
               for x in matches)


def _only_as_analyst(key: str, title: str, body: str) -> bool:
    """True when every occurrence of the alias key reads as a broker making a call."""
    seen = False
    for text in (title, body):
        norm = _norm_text(text)
        start = norm.find(f" {key} ")
        while start != -1:
            seen = True
            end = start + len(key) + 1
            if not (_ANALYST_AFTER.match(norm[end:end + 40]) or _ANALYST_BEFORE.search(norm[max(0, start - 30):start + 1])):
                return False
            start = norm.find(f" {key} ", end)
    return seen


# Order / contract headlines name the customer too ("KSB wins order for JSW Energy", "X bags contract from
# NHAI"). The winner is the subject; the customer is only a counterparty and must not get the order-win event.
_ORDER_FROM = re.compile(r"\b(?:orders?|contracts?|LoAs?|letters? of (?:award|intent)|mandates?|work orders?)\b"
                         r"[^.;|]{0,80}?\b(?:from|by|for|with)\s", re.I)
_WIN_VERB = re.compile(r"\b(?:wins?|won|bags?|bagged|secures?|secured|receives?|received|gets?|bags|lands?|"
                       r"grabs?|emerges? (?:as )?(?:the )?(?:lowest|L1) bidder|awarded)\b", re.I)
_ORDER_TO = re.compile(r"\b(?:awards?|awarded|places?|placed|gives?|grants?)\b[^.;|]{0,60}?"
                       r"\b(?:orders?|contracts?)\b[^.;|]{0,60}?\bto\s", re.I)


_VENUE_BEFORE = re.compile(r"\b(?:listed on|listing on|traded on|on|at|with|by|NSE and|NSE,|NSE &)\s+(?:the\s+)?$", re.I)
# Up to four capitalised words then a company suffix, right after a ticker: "PNB| Housing Finance Limited"
_ORG_TAIL = re.compile(r"(?:\s+(?:[A-Z][\w&().'-]*|of|and|&)){1,4}\s+(?:Limited|Ltd\.?|Private Limited|Pvt\.? Ltd\.?)\b")


@dataclass
class Mention:
    symbol: str | None
    org_name: str
    mention_type: MentionType
    link_confidence: float
    is_listed: bool
    method: str                   # name | manual | symbol | bse_code | fuzzy | llm | unlisted
    count: int = 1

    @property
    def salience(self) -> float:
        return SALIENCE[self.mention_type]


@dataclass
class Ambiguous:
    alias: str
    candidates: list[str]
    sentence: str
    in_title: bool


@dataclass
class LinkResult:
    mentions: list[Mention]
    ambiguous: list[Ambiguous] = field(default_factory=list)


def _norm_text(text: str) -> str:
    return f" {normalise_name(text)} "


class EntityLinker:
    def __init__(self, aliases: list[tuple[str, str, str]], names: dict[str, str]) -> None:
        """aliases: (alias, symbol, kind); names: symbol -> official name."""
        self.names = names
        by_key: dict[str, set[str]] = defaultdict(set)
        kind_of: dict[tuple[str, str], str] = {}
        self.symbols: dict[str, str] = {}
        self.bse_codes: dict[str, str] = {}
        for alias, symbol, kind in aliases:
            if kind == "symbol":
                if alias.isdigit() and len(alias) == 6:
                    self.bse_codes[alias] = symbol
                elif alias.isupper() and alias not in _SYMBOL_STOP and len(alias) >= 3:
                    self.symbols[alias] = symbol
                continue
            key = normalise_name(alias)
            if len(key) < 3:
                continue
            by_key[key].add(symbol)
            kind_of[(key, symbol)] = kind
        for phrase in BLOCKER_PHRASES:        # longer non-company phrases that contain a company name
            by_key[normalise_name(phrase)] = set()
        self.by_key = by_key
        self.kind_of = kind_of
        self.automaton = ahocorasick.Automaton()
        for key in by_key:
            self.automaton.add_word(f" {key} ", key)
        self.automaton.make_automaton()
        self._fuzzy_keys = {normalise_name(n): s for s, n in names.items()}
        self._symbol_rx = re.compile(r"\b(" + "|".join(sorted(map(re.escape, self.symbols), key=len, reverse=True))
                                     + r")\b") if self.symbols else None

    # -- matching ------------------------------------------------------------------------------
    def _exact(self, text: str) -> Counter:
        """Counts of each alias key in the text (longest non-overlapping matches)."""
        norm = _norm_text(text)
        hits = []
        for end, key in self.automaton.iter(norm):        # patterns are " key " (space-delimited words)
            hits.append((end - (len(key) + 2) + 1, end, key))
        hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))    # leftmost first, longest first
        counts: Counter = Counter()
        last_end = -1
        for start, end, key in hits:
            if start < last_end:      # overlaps an earlier, longer match (sharing one space is fine)
                continue
            counts[key] += 1
            last_end = end
        return counts

    def _symbols_in(self, text: str) -> set[str]:
        """Symbols named in a text fragment (unique-name aliases and tickers)."""
        out = {next(iter(self.by_key[k])) for k in self._exact(text) if len(self.by_key[k]) == 1}
        return out | {self.symbols[a] for a in self._symbols(text)}

    def order_counterparties(self, title: str) -> set[str]:
        """Companies named only as the customer in an order/contract headline. Empty unless a winner
        is also named, so a headline about the customer alone is left as it is."""
        m = _ORDER_FROM.search(title)
        if m:
            winner_part, client_part = title[:m.start()], title[m.end():]
        else:
            m = _ORDER_TO.search(title)
            if not m:
                return set()
            winner_part, client_part = title[m.end():], title[:m.start()]
        winners = self._symbols_in(winner_part)
        named_winner = bool(winners) or bool(_WIN_VERB.search(winner_part))   # winner may be unlisted
        return (self._symbols_in(client_part) - winners) if named_winner else set()

    def _symbols(self, text: str) -> Counter:
        """Ticker mentions, skipping a ticker that is only the first word of another
        organisation's name ("PNB Housing Finance Limited", "IGL Spirits Limited")."""
        if self._symbol_rx is None:
            return Counter()
        out: Counter = Counter()
        for m in self._symbol_rx.finditer(text):
            alias = m.group(1)
            if alias in VENUE_TICKERS and not _venue_as_company(alias, text, m):
                continue        # "fined by NSE and BSE", "MCX gold": the exchange as a venue, not the stock
            tail = _ORG_TAIL.match(text, m.end())
            if tail:
                full = normalise_name(alias + tail.group(0))
                own = normalise_name(self.names.get(self.symbols[alias], ""))
                if full and full != own and not own.startswith(full):
                    continue
            out[alias] += 1
        return out

    def link(self, title: str, body: str = "", filer: str | None = None) -> LinkResult:
        """All company mentions in a document. `filer` (exchange filings) is the
        company that filed it."""
        found: dict[str, Mention] = {}
        ambiguous: list[Ambiguous] = []

        def add(symbol: str, method: str, conf: float, in_title: bool, n_body: int) -> None:
            mtype = (MentionType.filer if symbol == filer else MentionType.headline if in_title
                     else MentionType.body_repeated if n_body >= 2 else MentionType.body_once)
            prev = found.get(symbol)
            m = Mention(symbol, self.names.get(symbol, symbol), mtype, conf, True, method, max(1, n_body))
            if prev is None or (m.salience, m.link_confidence) > (prev.salience, prev.link_confidence):
                found[symbol] = m

        title_counts, body_counts = self._exact(title), self._exact(body)
        group_keys = []
        for key in set(title_counts) | set(body_counts):
            syms = self.by_key[key]
            if key.upper() in VENUE_TICKERS and not (_venue_as_company(key.upper(), title)
                                                     or _venue_as_company(key.upper(), body)):
                continue        # "BSE" as an exchange name, not BSE Ltd the company
            if _only_as_analyst(key, title, body):
                continue
            in_title, n_body = key in title_counts, body_counts.get(key, 0)
            if len(syms) == 1:
                sym = next(iter(syms))
                conf = CONF_MANUAL if self.kind_of.get((key, sym)) == "manual" else CONF_NAME
                add(sym, "manual" if conf == CONF_MANUAL else "name", conf, in_title, n_body)
            elif syms:                      # empty set = blocker phrase (e.g. Reserve Bank of India)
                group_keys.append((key, syms, in_title))

        sym_t, sym_b = self._symbols(title), self._symbols(body)
        for alias in set(sym_t) | set(sym_b):
            sym = self.symbols[alias]
            conf = CONF_SHORT_SYMBOL if len(alias) <= 3 else CONF_SYMBOL
            add(sym, "symbol", conf, alias in sym_t, sym_b.get(alias, 0))

        for m in _BSE_CODE.finditer(f"{title}\n{body}"):
            sym = self.bse_codes.get(m.group(1))
            if sym:
                add(sym, "bse_code", CONF_BSE_CODE, m.group(0) in title, 1)

        # Group names: settled when an exact name/symbol already identified one of the
        # candidates (e.g. "Reliance" next to "NSE:RELIANCE"); otherwise sent to the LLM.
        for key, syms, in_title in group_keys:
            if any(s in found for s in syms):
                continue
            src = title if in_title else body
            sentence = next((s for s in _SENTENCE.split(src) if key in normalise_name(s)), src[:300])
            ambiguous.append(Ambiguous(key, sorted(syms), sentence[:400], in_title))

        unlisted: dict[str, Mention] = {}
        spans = Counter(s.strip() for s in _ORG_SPAN.findall(f"{title}\n{body}"))
        for span, n in spans.items():
            key = normalise_name(span)
            if not key or key in self.by_key:
                continue
            best = process.extractOne(key, self._fuzzy_keys.keys(), scorer=fuzz.token_sort_ratio,
                                      score_cutoff=FUZZY_MIN_SCORE)
            if best is not None:
                add(self._fuzzy_keys[best[0]], "fuzzy", round(best[1] / 100 * 0.85, 3), span in title, n)
            elif len(key.split()) >= 2:
                mtype = MentionType.headline if span in title else (
                    MentionType.body_repeated if n >= 2 else MentionType.body_once)
                unlisted[key] = Mention(None, span, mtype, 0.0, False, "unlisted", n)

        # the customer in an order headline stays linked, but as a minor mention (not the story's subject)
        for sym in self.order_counterparties(title):
            if sym in found and sym != filer and found[sym].mention_type == MentionType.headline:
                found[sym].mention_type = MentionType.body_once

        if filer and filer not in found and filer in self.names:
            found[filer] = Mention(filer, self.names[filer], MentionType.filer, 1.0, True, "filer")
        return LinkResult(list(found.values()) + list(unlisted.values()), ambiguous)
