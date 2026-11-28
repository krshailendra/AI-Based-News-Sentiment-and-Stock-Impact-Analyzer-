"""Rule-based event typing: cascade step 1 (spec 6.4).

Rules look at the exchange category (NSE `desc`) and the subject line. Each
rule has an id (for coverage reporting) and a confidence. A filing is typed by
rules when a rule fires with confidence >= ACCEPT; otherwise it goes to the
classifier / LLM (cascade steps 2-3).

Order of evaluation:
1. Categories that are routine by nature (monitoring-agency reports, trading
   window, newspaper copies, ...) are `routine`, whatever the subject says.
2. Specific rules in priority order; the first match is the filing's event.
   The only extra events kept are genuine co-occurrences with `results`
   (dividend, bonus/split, buyback announced in the same board outcome).
3. Otherwise routine subject patterns; otherwise untyped.

Patterns were tuned on real NSE filings (sample weeks of May 2024 and Nov 2026,
reviewed by reading 4+ random filings per type); `exclude` patterns are matched
against "category || subject".
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.enums import EventType as E

ACCEPT = 0.8
RESULTS_COMPANIONS = {E.dividend, E.bonus_split, E.buyback}


@dataclass(frozen=True)
class Rule:
    rule_id: str
    event_type: E
    confidence: float
    category: re.Pattern[str] | None = None   # matched against the NSE category
    title: re.Pattern[str] | None = None      # matched against the subject line
    exclude: re.Pattern[str] | None = None    # matched against "category || subject"


@dataclass(frozen=True)
class RuleHit:
    event_type: E
    confidence: float
    rule_id: str


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


_NEWSPAPER = r"newspaper|news ?paper"

FORCE_ROUTINE_CATEGORY = _rx(
    r"trading window|newspaper|loss of share certificates?|duplicate share certificates?|certificate under sebi|"
    r"reg\.? ?74|investor meet|con\.? ?call|analysts|record date|book closure|annual report|shareholding pattern|"
    r"investor complaints|related party|\besop|\besos|\besps|change in registrar|statement of deviation|"
    r"integrated filing|compliance certificate|secretarial|corporate governance|voting results|scrutini[sz]er|"
    r"postal ballot|monitoring agency|spurt in volume|declaration for audit report|committee meeting|"
    r"amendment to (aoa|moa)|clarification|transcript|audio|recording|shareholders? meeting|"
    r"general meeting|^agm|^egm|price movement|loss of certificate|reconciliation of share capital|"
    r"^redemption|corrigendum|impact of audit qualifications")

ROUTINE_TITLE = _rx(
    r"trading window|newspaper (publication|advertisement)|duplicate share|loss of share|regulation 74\s*\(5\)|"
    r"74\s*\(5\)|regulation 31\s*\(4\)|transcript|audio recording|(audio|video) (link|recording)|"
    r"investor (meet|presentation)|analyst(s)? meet|con(ference)?\.? call|earnings call|record date|book closure|"
    r"annual report|shareholding pattern|voting results|scrutini[sz]er|postal ballot|e-?voting|"
    r"annual general meeting|extra-?ordinary general meeting|\bagm\b|\begm\b|related party transactions|\besop|"
    r"\besos|employee stock option|compliance certificate|secretarial compliance|corporate governance report|"
    r"statement of (deviation|investor complaints)|change in registrar|share transfer agent|monitoring agency|"
    r"spurt in (volume|price)|price movement|clarification|"
    # commercial paper: short-term money-market borrowing done routinely (banks, NBFCs, large corporates);
    # not a material capital-raising event, so it is not a fundraise
    r"commercial papers?")

# Priority order: specific before generic. First match wins.
RULES: list[Rule] = [
    # --- exchange / regulator actions --------------------------------------------------
    Rule("regulatory_action.suspension", E.regulatory_action, 0.9, category=_rx(r"suspension of trading")),
    Rule("regulatory_action.category", E.regulatory_action, 0.9, category=_rx(r"action\(?s?\)? (taken|initiated) or orders? passed")),

    # --- earnings -------------------------------------------------------------------------
    Rule("results.category", E.results, 0.95, category=_rx(r"financial results?|result updates?"),
         exclude=_rx(r"(intimation|notice) of board meeting|" + _NEWSPAPER)),
    Rule("results.title", E.results, 0.9,
         title=_rx(r"(financial|quarterly|half[- ]yearly|annual|standalone|consolidated|audited|unaudited)"
                   r"[^.]{0,40}results?|results? for the (quarter|half|year|period)|titled \"?financial results"),
         exclude=_rx(r"board meeting (to be held|on|scheduled)|intimation of|prior intimation|" + _NEWSPAPER)),

    # --- people ----------------------------------------------------------------------------
    Rule("auditor_resignation", E.auditor_resignation, 0.95,
         title=_rx(r"resignation of (the )?(statutory |secretarial |internal |joint )?auditors?")),
    Rule("management_change.category", E.management_change, 0.9,
         category=_rx(r"change in (directorate|director|management|key managerial|kmp|company secretary|"
                      r"compliance officer|cfo|ceo|md|auditor)|^appointment|^resignation|^cessation|"
                      r"appointment of|resignation of")),
    Rule("management_change.title", E.management_change, 0.85,
         title=_rx(r"\b(appoint(ment|ed)|re-?appoint(ment|ed)|resign(ation|ed)|cessation|demise|retire(ment|s)?)\b"
                   r".{0,80}\b(director|ceo|cfo|coo|chief|managing|md|chairman|chairperson|company secretary|"
                   r"compliance officer|kmp|key managerial|president|head)")),

    # --- corporate actions -------------------------------------------------------------------
    Rule("buyback", E.buyback, 0.95, title=_rx(r"buy[- ]?back"), exclude=_rx(_NEWSPAPER)),
    Rule("buyback.category", E.buyback, 0.95, category=_rx(r"buy[- ]?back")),
    Rule("bonus_split", E.bonus_split, 0.9,
         title=_rx(r"\bbonus (issue|shares?|equity)|sub-?division|stock split|split of (equity )?shares"),
         exclude=_rx(r"record date|" + _NEWSPAPER)),
    Rule("dividend.category", E.dividend, 0.9, category=_rx(r"^dividend")),
    Rule("dividend", E.dividend, 0.9, title=_rx(r"\b(interim|final|special)? ?dividend\b"),
         exclude=_rx(r"unclaimed|iepf|investor education|record date|\btds\b|tax deduction|book closure|"
                     + _NEWSPAPER)),

    # --- M&A ----------------------------------------------------------------------------------
    Rule("merger.category", E.merger, 0.9, category=_rx(r"amalgamation|merger|scheme of arrangement")),
    Rule("merger", E.merger, 0.9, title=_rx(r"amalgamation|\bmerger\b|scheme of (arrangement|amalgamation)"),
         exclude=_rx(r"meeting of (equity )?shareholders.{0,40}convened|postal ballot|" + _NEWSPAPER)),
    Rule("divestment", E.divestment, 0.9,
         title=_rx(r"divest|disinvest|sale of (its )?(stake|shares|business|undertaking|division|subsidiary)|"
                   r"slump sale|transfer of (business|undertaking)")),
    Rule("acquisition.category", E.acquisition, 0.9, category=_rx(r"^acquisition")),
    Rule("acquisition", E.acquisition, 0.9,
         title=_rx(r"\bacqui(sition|re|red|ring)\b|takeover|purchase of (stake|shares|equity)|"
                   r"investment in .{0,60}(subsidiary|company|shares|stake)"),
         exclude=_rx(r"substantial acquisition of shares|regulation 29|regulation 31|\bsast\b|takeover regulations|"
                     + _NEWSPAPER)),

    # --- business --------------------------------------------------------------------------------
    Rule("order_win.category", E.order_win, 0.9, category=_rx(r"award of order|receipt of order|bagging")),
    Rule("order_win", E.order_win, 0.9,
         title=_rx(r"(receipt|award|bag(s|ged|ging)?|won|wins|secur(es|ed)|recei(ves|ved|ving))\b.{0,40}"
                   r"\b(order|contract|mandate)s?\b|letter of (award|intent|acceptance)|\bLoA\b|\bLOI\b|"
                   r"work orders?|purchase orders?"),
         exclude=_rx(r"court|order (passed|issued) by|tribunal|\bsebi\b|tax|demand order|assessment order|"
                     r"show cause|" + _NEWSPAPER)),
    Rule("credit_rating.category", E.credit_rating, 0.95, category=_rx(r"credit rating")),
    Rule("credit_rating", E.credit_rating, 0.9,
         title=_rx(r"credit rating|\brating(s)?\b.{0,40}(upgrade|downgrade|reaffirm|assign|revis|withdraw|outlook)|"
                   r"crisil|icra|care ratings|india ratings|brickwork|acuit[eé]|infomerics"),
         exclude=_rx(_NEWSPAPER)),
    Rule("fundraise.category", E.fundraise, 0.85, category=_rx(r"^issue of securities"),
         exclude=_rx(r"commercial papers?")),
    Rule("fundraise", E.fundraise, 0.9,
         title=_rx(r"qualified institutions? placement|\bqip\b|preferential (issue|allotment)|rights issue|"
                   r"non[- ]convertible debentures?|\bncds?\b|fund[- ]?rais|raising of funds|"
                   r"issue of (equity shares|warrants|bonds)|\bipo\b|initial public offer"),
         exclude=_rx(r"\besop|\besos|employee stock|interest payment|redemption|record date|commercial papers?|"
                     + _NEWSPAPER)),
    Rule("capex_expansion.category", E.capex_expansion, 0.9,
         category=_rx(r"commencement of commercial (production|operations)|capacity expansion")),
    Rule("capex_expansion", E.capex_expansion, 0.85,
         title=_rx(r"capacity (expansion|addition|enhancement)|commission(ing|ed)? of|new (plant|facility|unit)|"
                   r"greenfield|brownfield|\bcapex\b|commencement of (commercial )?(production|operations)|"
                   r"commercial (production|operations)"),
         exclude=_rx(_NEWSPAPER)),
    Rule("operational_disruption.category", E.operational_disruption, 0.9,
         category=_rx(r"strikes?/lock-?outs?|disturbances|fraud/default")),
    Rule("operational_disruption", E.operational_disruption, 0.85,
         title=_rx(r"\bfire\b|\bstrikes?\b|lock-?out|shut ?down|suspension of (operations|production|manufacturing)|"
                   r"explosion|\baccident\b|\bflood|cyber[- ]?(attack|incident|breach)|ransomware|data breach|"
                   r"force majeure"),
         exclude=_rx(r"launch|" + _NEWSPAPER)),
    Rule("guidance_update", E.guidance_update, 0.85,
         title=_rx(r"\bguidance\b|business updates?|operational updates?|(monthly|quarterly) (sales|business|"
                   r"production) (update|numbers|figures)|sales (volume|numbers)|production (and|&) sales"),
         exclude=_rx(_NEWSPAPER)),
    Rule("guidance_update.category", E.guidance_update, 0.9, category=_rx(r"monthly business update")),

    # --- legal / regulatory ------------------------------------------------------------------------
    Rule("regulatory_action", E.regulatory_action, 0.85,
         title=_rx(r"penalt(y|ies)|show[- ]cause|adjudicat|levied|fine imposed|(gst|tax|income tax|customs) "
                   r"(demand|order|notice)|demand order|search (and|&) seizure|income tax (search|survey)|"
                   r"warning letter|form 483|import alert|usfda|establishment inspection report|\beir\b|"
                   r"regulatory action"),
         exclude=_rx(_NEWSPAPER)),
    Rule("litigation.category", E.litigation, 0.9,
         category=_rx(r"insolvency|corporate insolvency resolution|litigation|dispute")),
    Rule("litigation", E.litigation, 0.85,
         title=_rx(r"litigation|lawsuit|arbitra(l|tion)|\bnclt\b|\bnclat\b|insolvency|writ petition|"
                   r"legal proceedings?|\bdispute\b|high court|supreme court|tribunal"),
         exclude=_rx(r"amalgamation|merger|scheme of|" + _NEWSPAPER)),
    Rule("pledge", E.pledge, 0.9,
         title=_rx(r"\bpledge|encumbrance|regulation 31\s*\(\s*[12]\s*\)"),
         exclude=_rx(r"regulation 31\s*\(\s*4\s*\)|" + _NEWSPAPER)),
    Rule("insider_trade", E.insider_trade, 0.85,
         title=_rx(r"insider trading|prohibition of insider|regulation 7\s*\(\s*2\s*\)|regulation 29\s*\(\s*[12]\s*\)"),
         exclude=_rx(r"trading window|code of (conduct|fair disclosure)|regulation 31\s*\(\s*4\s*\)|"
                     + _NEWSPAPER)),
]

# A notice of a future meeting is never the event itself: these run before RULES.
SCHEDULING_RULES: list[Rule] = [
    Rule("board_meeting_notice.category", E.board_meeting_notice, 0.95, category=_rx(r"board meeting intimation")),
    Rule("board_meeting_notice.title", E.board_meeting_notice, 0.9,
         title=_rx(r"(intimation|notice) of (the )?(ensuing )?board meeting|board meeting (is )?(to be held|"
                   r"scheduled)|prior intimation")),
]

# News headlines word things differently from NSE subjects ("Infosys Q2 net profit rises 5%").
# Checked before RULES for media/regulator documents only; confidence is lower than for filings.
MEDIA_RULES: list[Rule] = [
    Rule("media.results", E.results, 0.85,
         title=_rx(r"\bq[1-4](fy\d{2})?\b.{0,60}\b(profit|loss|results?|earnings|revenue|ebitda|margin)|"
                   r"\b(net|quarterly) (profit|loss)\b|\bearnings (beat|miss)|\bresults? (preview|review|today)")),
    Rule("media.order_win", E.order_win, 0.85,
         title=_rx(r"\b(bags?|wins?|secures?|bagged|won|secured)\b.{0,50}\b(order|contract|deal|mandate)s?\b")),
    Rule("media.credit_rating", E.credit_rating, 0.85,
         title=_rx(r"\b(moody'?s|s&p|fitch|crisil|icra|care ratings|india ratings)\b.{0,60}\b(upgrade|downgrade|"
                   r"affirm|rating|outlook)")),
    Rule("media.acquisition", E.acquisition, 0.8,
         title=_rx(r"\b(to acquire|acquires|acquired|buys|to buy|picks up)\b.{0,60}\b(stake|company|business|firm)\b")),
    Rule("media.management_change", E.management_change, 0.8,
         title=_rx(r"\b(appoints?|names|resigns?|steps down|quits|elevated)\b.{0,60}\b(ceo|md|cfo|chairman|"
                   r"director|chief)\b")),
    Rule("media.regulatory_action", E.regulatory_action, 0.8,
         title=_rx(r"\b(sebi|rbi|cci|usfda|income tax|gst|ed)\b.{0,40}\b(penalty|fine[sd]?|bans?|order|notice|raid|"
                   r"probe|action|warning)")),
    Rule("media.macro_policy", E.macro_policy, 0.85,
         title=_rx(r"\b(rbi|monetary policy|repo rate|union budget|budget \d{4}|gst council|sebi board|"
                   r"customs duty|excise duty|import duty)\b")),
]

ROUTINE_HIT_CATEGORY = RuleHit(E.routine, 0.95, "routine.category")
ROUTINE_HIT_TITLE = RuleHit(E.routine, 0.9, "routine.title")


def _matches(rule: Rule, cat: str, ttl: str, both: str) -> bool:
    if rule.category is None and rule.title is None:
        return False
    if rule.category is not None and not rule.category.search(cat):
        return False
    if rule.title is not None and not rule.title.search(ttl):
        return False
    return not (rule.exclude is not None and rule.exclude.search(both))


def type_media(title: str | None) -> list[RuleHit]:
    """Rule events for a news or regulator headline: media patterns first, then
    the subject-line rules (many apply to headlines too)."""
    ttl = title or ""
    for rule in MEDIA_RULES:
        if _matches(rule, "", ttl, ttl):
            return [RuleHit(rule.event_type, rule.confidence, rule.rule_id)]
    return [h for h in type_filing(None, ttl) if h.event_type != E.routine]


def type_filing(category: str | None, title: str | None) -> list[RuleHit]:
    """The rule events for a filing, primary first (empty if untyped)."""
    cat, ttl = category or "", title or ""
    if FORCE_ROUTINE_CATEGORY.search(cat):
        return [ROUTINE_HIT_CATEGORY]
    both = f"{cat} || {ttl}"
    for rule in SCHEDULING_RULES:
        if _matches(rule, cat, ttl, both):
            return [RuleHit(rule.event_type, rule.confidence, rule.rule_id)]
    primary: RuleHit | None = None
    companions: list[RuleHit] = []
    for rule in RULES:
        if not _matches(rule, cat, ttl, both):
            continue
        hit = RuleHit(rule.event_type, rule.confidence, rule.rule_id)
        if primary is None:
            primary = hit
            if primary.event_type != E.results:
                break
        elif rule.event_type in RESULTS_COMPANIONS and all(c.event_type != rule.event_type for c in companions):
            companions.append(hit)
    if primary is not None:
        return [primary, *companions]
    if ROUTINE_TITLE.search(ttl):
        return [ROUTINE_HIT_TITLE]
    return []


def is_typed(hits: list[RuleHit]) -> bool:
    return any(h.confidence >= ACCEPT for h in hits)
