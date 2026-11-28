"""API response and request models (spec 6.11). Separate input and output models;
ORM objects are never returned directly (guideline 11)."""
from __future__ import annotations

import datetime as dt
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# -- documents / events / stories ------------------------------------------------------
class DocumentOut(_Out):
    id: int
    source: str
    source_group: str
    category: str | None
    title: str
    snippet: str | None
    url: str | None
    published_at: dt.datetime
    time_precision: str
    filer_symbol: str | None


class EntityOut(_Out):
    symbol: str | None
    org_name: str
    mention_type: str
    salience: float
    link_confidence: float
    is_listed: bool


class SentimentOut(BaseModel):
    symbol: str | None = None
    sector: str | None = None
    label: str
    prob: float
    score: float
    method: str
    calibrated: bool


class ReturnsOut(_Out):
    symbol: str | None
    sector: str | None
    scope: str
    link_kind: str
    benchmark: str | None
    day0: dt.date
    ar0: float | None
    car_0_1: float | None
    car_0_5: float | None
    car_0_20: float | None
    pre_drift: float | None
    abn_volume: float | None
    abn_delivery: float | None
    beta: float | None
    est_n: int
    confounded: bool
    run_label: str


class EventOut(_Out):
    id: int
    document_id: int
    story_id: int | None
    symbol: str | None
    sector: str | None
    event_type: str
    fields: dict | None
    extraction_method: str
    extraction_confidence: float
    needs_review: bool
    event_time: dt.datetime
    event_day: dt.date | None
    intraday: bool | None


class EventDetail(EventOut):
    document: DocumentOut
    entities: list[EntityOut]
    sentiment: list[SentimentOut]
    returns: list[ReturnsOut]
    analogs: dict | None = None
    sue: dict | None = None


class AffectedOut(_Out):
    symbol: str | None
    sector: str | None
    link_kind: str
    relevance: float
    via_sector: str | None
    turnover_rank: int | None
    name: str | None = None
    label: str = Field(description="'mentioned' or 'sector exposure' (spec 6.6)")


class StoryOut(_Out):
    id: int
    first_seen_at: dt.datetime
    first_source: str
    first_filing_at: dt.datetime | None
    first_media_at: dt.datetime | None
    media_lead_minutes: float | None
    coverage: str | None
    coverage_final: bool
    time_precision: str
    primary_event_type: str | None


class StoryDetail(StoryOut):
    timeline: list[DocumentOut]
    affected: list[AffectedOut]
    affected_total: int
    sentiment: list[dict]
    returns: list[ReturnsOut]
    coverage_note: str


# -- alerts ----------------------------------------------------------------------------------
class AlertOut(_Out):
    id: int
    story_id: int
    event_id: int | None
    symbol: str | None
    sector: str | None
    name: str | None = None
    link_kind: str
    event_type: str | None
    relevance: float
    confidence: float
    direction: str | None = Field(None, description="up / down when the direction model is decisive or the "
                                      "day-0 news tone is clear; null = no directional edge")
    direction_basis: str | None = None      # model | sentiment | unclear
    tone: str | None = None                 # day-0 news tone for this company: positive / neutral / negative
    tone_score: float | None = None         # -1 .. +1
    tone_basis: str | None = None           # day0 (what the model used) | latest (arrived after day 0)
    explanation: str | None
    explanation_method: str | None
    status: str
    first_alerted_at: dt.datetime
    updated_at: dt.datetime
    latency_seconds: float | None
    headline: str | None = None


class AlertDetail(AlertOut):
    confidence_parts: dict
    analogs: dict | None
    story: StoryDetail


# -- stocks / sectors ----------------------------------------------------------------------------
class StockProfile(BaseModel):
    symbol: str
    name: str
    isin: str | None
    bse_code: str | None
    industry: str | None
    in_nifty500: bool
    exchanges: str
    last_close: float | None
    last_date: dt.date | None
    latest_events: list[EventOut]
    sentiment_trend: list[dict]
    reaction_by_type: list[dict]


class PriceBar(BaseModel):
    date: dt.date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: int | None
    deliv_per: float | None


class SectorOut(BaseModel):
    sector: str
    companies: int
    benchmark: str | None
    stories_30d: int


# -- search -------------------------------------------------------------------------------------
class SearchHit(BaseModel):
    document: DocumentOut
    score: float
    snippet: str | None
    keyword_rank: int | None
    semantic_rank: int | None
    symbols: list[str]
    event_types: list[str]


# -- watchlists / webhooks ----------------------------------------------------------------------
class WatchlistItemIn(BaseModel):
    symbol: str | None = Field(default=None, max_length=32)
    sector: str | None = Field(default=None, max_length=128)


class WatchlistIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    include_sector_exposure: bool = False    # opt-in: sector-exposure links are low precision (EVALUATION §2)
    min_relevance: float = Field(default=0.5, ge=0, le=1)
    min_confidence: float = Field(default=0.3, ge=0, le=1)
    items: list[WatchlistItemIn] = Field(default_factory=list, max_length=200)


class WatchlistItemOut(_Out):
    id: int
    symbol: str | None
    sector: str | None


class WatchlistOut(_Out):
    id: int
    user_id: str
    name: str
    include_sector_exposure: bool
    min_relevance: float
    min_confidence: float
    items: list[WatchlistItemOut]
    created_at: dt.datetime


class WebhookIn(BaseModel):
    url: HttpUrl


class WebhookOut(_Out):
    id: int
    user_id: str
    url: str
    active: bool
    created_at: dt.datetime


class WebhookCreated(WebhookOut):
    secret: str = Field(description="Shown once. Verify X-Signature-256 = sha256=HMAC(secret, timestamp + '.' + body).")


class DeliveryOut(_Out):
    id: int
    kind: str
    status: str
    attempts: int
    last_status_code: int | None
    last_error: str | None
    delivered_at: dt.datetime | None


# -- health / studies / evaluation --------------------------------------------------------------
class JobStatus(BaseModel):
    job: str
    last_success: dt.datetime | None
    last_run: dt.datetime | None
    last_status: Literal["ok", "error"] | None
    last_error: str | None


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    llm_mode: Literal["mock", "live"]
    models: dict[str, Any]
    jobs: list[JobStatus]
    counts: dict[str, int]
    data_range: dict[str, Any]
    lite_mode: bool = False          # small-host deployment (README "Live demo"); off everywhere else
    semantic_search: bool = True     # False: semantic/hybrid search answer with keyword results


# -- news pulse (home feed + market overview) ------------------------------------------------------
class FeedChip(BaseModel):
    """One directly affected company on a feed card. Prices are end-of-day (as_of), not live."""
    symbol: str
    name: str | None
    industry: str | None
    relevance: float
    sentiment: str | None
    sentiment_score: float | None
    p_large: float | None = Field(None, description="calibrated P(|CAR[0,+1]| > 2 sigma), impact model")
    p_up: float | None
    last_close: float | None
    change_1d: float | None
    spark: list[float]
    alert_id: int | None


class FeedItem(BaseModel):
    story_id: int
    first_seen_at: dt.datetime
    time_precision: str = "exact"          # "approximate": the source gave a date only
    event_type: str | None
    coverage: str | None
    coverage_final: bool
    first_source: str
    headline: str
    snippet: str | None
    url: str | None
    attachment_url: str | None
    source: str | None
    category: str | None
    n_filings: int
    n_media: int
    n_regulator: int
    sentiment: str | None
    sentiment_score: float | None
    sentiment_n: int
    impact: float | None
    impact_note: str | None = None          # why there is no impact score, when there is none
    chips: list[FeedChip]
    more_companies: int
    sectors: list[str]
    sector_exposed: int


class IndexTick(BaseModel):
    name: str
    close: float
    change_1d: float
    spark: list[float]


class MoverOut(BaseModel):
    symbol: str
    name: str | None
    industry: str | None
    last_close: float | None
    change_1d: float | None
    spark: list[float]
    stories: int | None = None
    relevance_sum: float | None = None
    sentiment_score: float | None = None
    sentiment_n: int | None = None


class SentimentPulse(BaseModel):
    positive: int
    neutral: int
    negative: int
    mean_score: float | None
    n: int


class SectorHeat(BaseModel):
    sector: str
    stories: int
    sentiment_score: float | None
    sentiment_n: int
    change_1d: float | None
    n_stocks: int


class ImpactPick(BaseModel):
    story_id: int
    symbol: str
    p_large: float
    p_up: float | None
    headline: str
    event_type: str | None


class HeadlineTick(BaseModel):
    story_id: int
    headline: str
    first_seen_at: dt.datetime
    symbol: str | None
    sentiment: str | None
    event_type: str | None


class MarketOverview(BaseModel):
    as_of: dt.date | None = Field(None, description="last end-of-day price session")
    latest_filing_at: dt.datetime | None = Field(None, description="newest exchange filing in the database")
    window_days: int
    generated_at: dt.datetime
    indices: list[IndexTick]
    gainers: list[MoverOut]
    losers: list[MoverOut]
    breadth: dict[str, int]
    stories: int
    by_source: dict[str, int]
    by_event_type: dict[str, int]
    by_coverage: dict[str, int]
    sentiment: SentimentPulse
    most_affected: list[MoverOut]
    sector_heat: list[SectorHeat]
    high_impact: list[ImpactPick]
    ticker: list[HeadlineTick]
