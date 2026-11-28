"""Per-company and per-sector sentiment (spec 6.7).

Cascade: the trained, temperature-calibrated model (notebook 02) when it is
installed; otherwise a transparent lexicon rule whose probability is marked
uncalibrated. The LLM labels a budgeted subset (alert candidates) on top.
Output per pair: label, prob, score = P(pos) - P(neg), method, calibrated flag.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from pipeline.nlp.models import ModelRegistry, predict_proba

# Financial-news polarity cues (Indian market phrasing). Deliberately small and
# readable: this is the no-model fallback, not the main classifier.
POSITIVE = re.compile(
    r"\b(profit (rises|jumps|surges|up|grows|soars)|net profit (rises|jumps|up)|record (profit|revenue|sales)|"
    r"beats? estimates|bags?|wins?|secures?|order (win|inflow)|upgrade[ds]?|raises? (target|guidance|stake)|"
    r"rall(y|ies)|surges?|soars?|jumps?|gains?|outperform|buyback|bonus issue|dividend (hike|increase)|"
    r"approval|approved by (usfda|regulator)|expansion|commission(s|ed)|strong (growth|demand)|eir|"
    r"debt[- ]free|turnaround|top gainer)\b", re.I)
NEGATIVE = re.compile(
    r"\b(loss|losses|profit (falls|drops|declines|slumps|plunges|down)|misses? estimates|downgrade[ds]?|"
    r"cuts? (target|guidance|rating)|penalty|penalised|fine[ds]?|show[- ]cause|raid|probe|fraud|default(s|ed)?|"
    r"resign(s|ed|ation)|fire|strike|shutdown|plunges?|slumps?|tumbles?|crash(es)?|falls?|drops?|declines?|"
    r"slips?|warning letter|import alert|form 483|insolvency|pledge|weak (demand|growth)|top loser|"
    r"lower circuit|suspension)\b", re.I)
RULE_PROB_CAP = 0.7          # the lexicon never claims more than this (and it is uncalibrated)


@dataclass(frozen=True)
class SentimentResult:
    label: str
    prob: float
    score: float
    method: str
    calibrated: bool
    model_version: str | None = None


def target_sentences(text: str, marker: str = "<t>") -> str:
    """Sentences mentioning the marked target (plus the first sentence/headline)."""
    sents = re.split(r"(?<=[.!?\n])\s+", text)
    keep = [s for s in sents if marker in s]
    return " ".join(([sents[0]] if sents and sents[0] not in keep else []) + keep) or text


def lexicon_sentiment(text: str) -> SentimentResult:
    focus = target_sentences(text)
    pos, neg = len(POSITIVE.findall(focus)), len(NEGATIVE.findall(focus))
    if pos == neg:
        return SentimentResult("neutral", 0.5, 0.0, "rule", calibrated=False)
    total = pos + neg
    p = min(RULE_PROB_CAP, 0.5 + 0.1 * abs(pos - neg) + 0.05 * total)
    label = "positive" if pos > neg else "negative"
    score = round(p if label == "positive" else -p, 3)
    return SentimentResult(label, round(p, 3), score, "rule", calibrated=False)


def predict_sentiment(items: list[tuple[str, str]]) -> list[SentimentResult]:
    """items: (source, target-marked text). Uses the trained model if installed."""
    m = ModelRegistry.get().load("entity_sentiment")
    if m is None:
        return [lexicon_sentiment(t) for _, t in items]
    probs = predict_proba(m, [f"[{src}] {target_sentences(t)}" for src, t in items], max_len=256)
    out = []
    for p in probs:
        label = max(p, key=p.get)
        out.append(SentimentResult(label, round(p[label], 4), round(p.get("positive", 0) - p.get("negative", 0), 4),
                                   "model", calibrated=True, model_version=m.version))
    return out
