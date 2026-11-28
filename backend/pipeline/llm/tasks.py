"""Task-level LLM functions (guideline 13). Call sites never build raw prompts."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, create_model

from app.enums import EventType
from app.schemas.event_fields import FIELDS_BY_TYPE, verify_spans
from pipeline.llm.client import MOCK_DIR, LLMClient, LLMResult, load_prompt

EVENT_LABELS = tuple([e.value for e in EventType] + ["none"])
NL = "\n"
ITEM_EXCERPT_CHARS = 900          # per item in batched classification / labelling
FIELD_TEXT_CHARS = 6000           # ~1,500 tokens of attachment text for field extraction
_DIGIT = re.compile(r"\d")
_PLACEHOLDER = re.compile(r"\{[a-z0-9_]+\}")


def _esc(text: str) -> str:
    """Keep document text from closing our delimiters."""
    return (text or "").replace("</document>", "</ document>").replace("</item>", "</ item>")


def _mock_template(task: str) -> dict:
    return json.loads((MOCK_DIR / f"{task}.json").read_text(encoding="utf-8"))


# -- event classification ---------------------------------------------------------------
class EventItem(BaseModel):
    id: str
    event_type: Literal[EVENT_LABELS]  # type: ignore[valid-type]
    confidence: float = Field(ge=0, le=1)


class EventBatch(BaseModel):
    items: list[EventItem]


@dataclass(frozen=True)
class ClassifyInput:
    id: str
    source: str
    category: str | None
    subject: str
    text: str | None


def _same_ids(expected: list[str]):
    def check(batch: BaseModel) -> None:
        got = [i.id for i in batch.items]
        if sorted(got) != sorted(expected):
            raise ValueError(f"item ids {got} do not match the requested ids {expected}")
    return check


def classify_events(client: LLMClient, items: list[ClassifyInput],
                    model: str | None = None) -> tuple[dict[str, EventItem], LLMResult]:
    prompt = load_prompt("classify_event")
    parts = []
    for it in items:
        parts.append(f'<item id="{it.id}"><source>{it.source}</source><category>{_esc(it.category or "")}</category>'
                     f'<subject>{_esc(it.subject)}</subject>'
                     f'<document>{_esc((it.text or "")[:ITEM_EXCERPT_CHARS])}</document></item>')
    ids = [it.id for it in items]
    mock = None
    if client.mock:
        per = _mock_template("classify_event")["per_item"]
        mock = {"items": [{"id": i, **per} for i in ids]}
    res = client.complete_json("classify_event", prompt, model or client.settings.groq_model_fast, "\n".join(parts),
                               EventBatch, max_tokens=60 + 40 * len(items), mock_payload=mock,
                               validate=_same_ids(ids))
    return {i.id: i for i in res.data.items}, res


# -- per-company sentiment (teacher labels) ----------------------------------------------------
class SentimentItem(BaseModel):
    id: str
    label: Literal["positive", "negative", "neutral"]
    evidence: str = Field(default="", max_length=300)


class SentimentBatch(BaseModel):
    items: list[SentimentItem]


@dataclass(frozen=True)
class SentimentInput:
    id: str
    target: str
    text: str       # target already wrapped in <t>...</t>


def teacher_label_sentiment(client: LLMClient, items: list[SentimentInput],
                            model: str | None = None) -> tuple[dict[str, SentimentItem], LLMResult]:
    prompt = load_prompt("teacher_label_sentiment")
    parts = [f'<item id="{it.id}"><target>{_esc(it.target)}</target>'
             f'<document>{_esc(it.text[:ITEM_EXCERPT_CHARS])}</document></item>' for it in items]
    ids = [it.id for it in items]
    mock = None
    if client.mock:
        per = _mock_template("teacher_label_sentiment")["per_item"]
        mock = {"items": [{"id": i, **per} for i in ids]}
    res = client.complete_json("teacher_label_sentiment", prompt, model or client.settings.groq_model_fast,
                               "\n".join(parts),
                               SentimentBatch, max_tokens=60 + 60 * len(items), mock_payload=mock,
                               validate=_same_ids(ids))
    return {i.id: i for i in res.data.items}, res


# -- field extraction -------------------------------------------------------------------------
_KEYWORDS = {
    EventType.management_change: r"appoint|resign|cessation|retire|with effect",
    EventType.acquisition: r"acqui|stake|consideration|share purchase",
    EventType.merger: r"amalgamat|merger|scheme|swap ratio",
    EventType.divestment: r"divest|sale|consideration|stake",
    EventType.order_win: r"order|contract|letter of|award",
    EventType.credit_rating: r"rating|crisil|icra|care|outlook",
    EventType.fundraise: r"qip|issue|allot|debenture|raise|crore",
    EventType.regulatory_action: r"penalt|order|notice|demand|inspection|levied",
    EventType.litigation: r"court|tribunal|petition|arbitra|claim",
    EventType.capex_expansion: r"capacity|plant|commission|capex|crore",
    EventType.operational_disruption: r"fire|strike|shutdown|accident|incident",
    EventType.auditor_resignation: r"auditor|resign|reason",
}


def relevant_excerpt(event_type: EventType, text: str, limit: int = FIELD_TEXT_CHARS) -> str:
    """First `limit` chars, or a window around the first keyword hit when the
    keyword appears after the opening section (guideline 13)."""
    if len(text) <= limit:
        return text
    pattern = _KEYWORDS.get(event_type)
    if pattern:
        m = re.search(pattern, text, re.I)
        if m and m.start() > limit // 2:
            start = max(0, m.start() - limit // 4)
            return text[start:start + limit]
    return text[:limit]


def _field_spec(model: type[BaseModel]) -> str:
    """Human-readable field list from the Pydantic schema (allowed values included)."""
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    lines = []
    for name, prop in schema["properties"].items():
        options = prop.get("anyOf", [prop])
        kinds = []
        for opt in options:
            if "$ref" in opt:
                kinds.append(opt["$ref"].rsplit("/", 1)[-1])
            elif "enum" in opt:
                kinds.append("one of: " + ", ".join(opt["enum"]))
            elif opt.get("type") == "array":
                kinds.append("list of strings")
            elif opt.get("type") not in (None, "null"):
                kinds.append(opt["type"])
        lines.append(f"- {name}: {' | '.join(k for k in kinds if k)} (or null)")
    shapes = {"Amount": '{"value": number, "unit": "rupees|thousand|lakh|million|crore|billion", "quote": "..."}',
              "Percent": '{"value": number, "quote": "..."}', "Date": '{"value": "YYYY-MM-DD", "quote": "..."}',
              "Text": '{"value": "...", "quote": "..."}', "Quoted": '{"quote": "..."}'}
    used = [k for k in shapes if k in defs]
    return "\n".join(lines) + "\n\nShapes:\n" + "\n".join(f"- {k}: {shapes[k]}" for k in used)


@dataclass
class ExtractedFields:
    fields: BaseModel
    dropped: list[str]
    result: LLMResult


def extract_fields(client: LLMClient, event_type: str, subject: str, text: str,
                   model_name: str | None = None) -> ExtractedFields:
    et = EventType(event_type)
    model = FIELDS_BY_TYPE[et]
    envelope = create_model(f"{model.__name__}Envelope", fields=(model, ...))
    prompt = load_prompt("extract_fields")
    document = f"{subject}\n\n{relevant_excerpt(et, text or '')}"
    user = (f"Event type: {et.value}\nFields to extract:\n{_field_spec(model)}\n\n"
            f"<document>{_esc(document)}</document>")
    mock = _mock_template("extract_fields") if client.mock else None
    res = client.complete_json("extract_fields", prompt, model_name or client.settings.groq_model_strong, user, envelope,
                               max_tokens=700, mock_payload=mock)
    clean, dropped = verify_spans(res.data.fields, document)
    return ExtractedFields(clean, dropped, res)


# -- alert explanation ------------------------------------------------------------------------
class Explanation(BaseModel):
    text: str = Field(min_length=1, max_length=400)


def check_explanation(text: str, allowed: set[str]) -> None:
    """Reject digits outside placeholders and placeholders we did not offer."""
    used = set(_PLACEHOLDER.findall(text))
    unknown = used - allowed
    if unknown:
        raise ValueError(f"unknown placeholders {sorted(unknown)}")
    if _DIGIT.search(_PLACEHOLDER.sub("", text)):
        raise ValueError("explanation contains digits outside placeholders")
    if len(re.findall(r"[.!?](\s|$)", text)) > 2:
        raise ValueError("more than two sentences")


def explain_alert(client: LLMClient, facts: dict, placeholders: list[str]) -> tuple[str, LLMResult]:
    prompt = load_prompt("explain_alert")
    allowed = set(placeholders)
    user = "<facts>" + _esc(json.dumps({**facts, "placeholders": placeholders})) + "</facts>"
    mock = _mock_template("explain_alert") if client.mock else None
    res = client.complete_json("explain_alert", prompt, client.settings.groq_model_fast, user, Explanation,
                               max_tokens=160, mock_payload=mock,
                               validate=lambda e: check_explanation(e.text, allowed))
    return res.data.text, res


# -- entity disambiguation (Phase 6) -----------------------------------------------------------
class EntityChoice(BaseModel):
    id: str
    symbol: str
    confidence: float = Field(ge=0, le=1)


class EntityBatch(BaseModel):
    items: list[EntityChoice]


@dataclass(frozen=True)
class DisambiguationInput:
    id: str
    name: str
    sentence: str
    candidates: list[tuple[str, str]]      # (symbol, official name)


def disambiguate_entities(client: LLMClient, items: list[DisambiguationInput]) -> tuple[dict[str, EntityChoice], LLMResult]:
    """The model may only pick one of each item's candidates, or "none"."""
    prompt = load_prompt("disambiguate_entity")
    allowed = {it.id: {c for c, _ in it.candidates} | {"none"} for it in items}
    parts = []
    for it in items:
        cands = NL.join(f"{i}. {sym}: {_esc(name)}" for i, (sym, name) in enumerate(it.candidates, 1))
        parts.append(f'<item id="{it.id}"><name>{_esc(it.name)}</name><document>{_esc(it.sentence)}</document>'
                     f"<candidates>{cands}</candidates></item>")
    ids = [it.id for it in items]

    def check(batch: BaseModel) -> None:
        _same_ids(ids)(batch)
        bad = [c for c in batch.items if c.symbol not in allowed[c.id]]
        if bad:
            raise ValueError(f"symbols not in the candidate list: {[(b.id, b.symbol) for b in bad]}")

    mock = {"items": [{"id": i, "symbol": "none", "confidence": 0.5} for i in ids]} if client.mock else None
    res = client.complete_json("disambiguate_entity", prompt, client.settings.groq_model_fast, NL.join(parts),
                               EntityBatch, max_tokens=40 + 30 * len(items), mock_payload=mock, validate=check)
    return {c.id: c for c in res.data.items}, res


# -- sector tagging + sector sentiment (Phase 6) ---------------------------------------------------
SECTORS = ("Financial Services", "Capital Goods", "Healthcare", "Automobile and Auto Components",
           "Fast Moving Consumer Goods", "Chemicals", "Information Technology", "Consumer Services",
           "Metals & Mining", "Power", "Oil Gas & Consumable Fuels", "Consumer Durables", "Services", "Realty",
           "Construction", "Construction Materials", "Telecommunication", "Textiles",
           "Media Entertainment & Publication", "Diversified")


class SectorTag(BaseModel):
    sector: Literal[SECTORS]  # type: ignore[valid-type]
    sentiment: Literal["positive", "negative", "neutral"]
    confidence: float = Field(ge=0, le=1)
    evidence: str = Field(default="", max_length=300)


class SectorItem(BaseModel):
    id: str
    sectors: list[SectorTag] = Field(max_length=4)


class SectorBatch(BaseModel):
    items: list[SectorItem]


@dataclass(frozen=True)
class SectorInput:
    id: str
    source: str
    text: str


def tag_sectors(client: LLMClient, items: list[SectorInput],
                model: str | None = None) -> tuple[dict[str, SectorItem], LLMResult]:
    prompt = load_prompt("tag_sectors")
    parts = [f'<item id="{it.id}"><source>{it.source}</source><document>{_esc(it.text[:ITEM_EXCERPT_CHARS])}</document></item>'
             for it in items]
    ids = [it.id for it in items]
    mock = {"items": [{"id": i, "sectors": []} for i in ids]} if client.mock else None
    res = client.complete_json("tag_sectors", prompt, model or client.settings.groq_model_strong, NL.join(parts),
                               SectorBatch, max_tokens=120 + 160 * len(items), mock_payload=mock,
                               validate=_same_ids(ids))
    return {i.id: i for i in res.data.items}, res
