"""SQLAlchemy ORM models (spec section 7). Tables are added phase by phase via
Alembic migrations."""
from __future__ import annotations

import datetime as dt
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.enums import (
    Coverage,
    DocStatus,
    EventType,
    ExtractionMethod,
    MentionType,
    Source,
    SourceGroup,
    TextStatus,
    TimePrecision,
    values,
)


class Base(DeclarativeBase):
    pass


def enum_check(column: str, enum: type[StrEnum], name: str, nullable: bool = False) -> CheckConstraint:
    """Enums are strings constrained in the database (guideline 04)."""
    allowed = ", ".join(f"'{v}'" for v in values(enum))
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    return CheckConstraint(expr, name=name)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Security(Base, TimestampMixin):
    __tablename__ = "securities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    isin: Mapped[str | None] = mapped_column(String(16), index=True)
    bse_code: Mapped[str | None] = mapped_column(String(16), index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    series: Mapped[str | None] = mapped_column(String(4))
    industry: Mapped[str | None] = mapped_column(String(128))
    sector: Mapped[str | None] = mapped_column(String(128))
    in_nifty500: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    listed_on: Mapped[dt.date | None] = mapped_column(Date)           # NSE date of listing
    exchanges: Mapped[str] = mapped_column(String(8), nullable=False, server_default="NSE")  # NSE | BSE | NSE,BSE

    aliases: Mapped[list[Alias]] = relationship(back_populates="security", cascade="all, delete-orphan")


class Alias(Base, TimestampMixin):
    __tablename__ = "aliases"
    __table_args__ = (UniqueConstraint("alias", "symbol", name="uq_alias_symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(
        ForeignKey("securities.symbol", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # AliasKind

    security: Mapped[Security] = relationship(back_populates="aliases")


class JobRun(Base, TimestampMixin):
    """One row per CLI/worker job run (guideline 11: structured job logging)."""

    __tablename__ = "job_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


# --------------------------------------------------------------------------
# Phase 2: documents, extracted text, entities, stories, events
# --------------------------------------------------------------------------
class Document(Base, TimestampMixin):
    """One fetched item: an exchange filing, a news article or a regulator release.
    Media rows hold derived fields + link + snippet <= 300 chars only (spec 6.3)."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_documents_source_id"),
        enum_check("source", Source, "ck_documents_source"),
        enum_check("source_group", SourceGroup, "ck_documents_source_group"),
        enum_check("status", DocStatus, "ck_documents_status"),
        enum_check("time_precision", TimePrecision, "ck_documents_time_precision"),
        CheckConstraint("snippet IS NULL OR length(snippet) <= 300", name="ck_documents_snippet_len"),
        Index("ix_documents_published_at", "published_at"),
        Index("ix_documents_source_status", "source", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_group: Mapped[str] = mapped_column(String(16), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    attachment_url: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(256))   # exchange category, e.g. NSE `desc`
    title: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str | None] = mapped_column(String(300))
    industry_hint: Mapped[str | None] = mapped_column(String(128))  # NSE basic industry of the filer
    filer_symbol: Mapped[str | None] = mapped_column(String(32), index=True)  # exchange-given, filings only
    text_hash: Mapped[str | None] = mapped_column(String(64))
    published_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    time_precision: Mapped[str] = mapped_column(String(16), nullable=False, default=TimePrecision.exact.value)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    raw_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=DocStatus.new.value)
    analyzed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), index=True)  # entities/sectors/sentiment done


class DocumentText(Base, TimestampMixin):
    """Extracted body text, kept out of the hot `documents` table (guideline 04).
    Media text is extracted at analysis time and never republished (spec 6.3)."""

    __tablename__ = "document_texts"
    __table_args__ = (enum_check("status", TextStatus, "ck_document_texts_status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)       # pdf | html | rss
    pages: Mapped[int | None] = mapped_column(Integer)
    chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class DocumentEntity(Base, TimestampMixin):
    __tablename__ = "document_entities"
    __table_args__ = (
        enum_check("mention_type", MentionType, "ck_document_entities_mention_type"),
        Index("ix_document_entities_symbol", "symbol"),
        Index("ix_document_entities_document", "document_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    symbol: Mapped[str | None] = mapped_column(ForeignKey("securities.symbol", ondelete="SET NULL"))
    org_name: Mapped[str] = mapped_column(String(256), nullable=False)
    mention_type: Mapped[str] = mapped_column(String(16), nullable=False)
    salience: Mapped[float] = mapped_column(Float, nullable=False)
    link_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    is_listed: Mapped[bool] = mapped_column(Boolean, nullable=False)


class Story(Base, TimestampMixin):
    """A group of documents about the same thing (spec 6.3). Until story fusion
    exists (Phase 6), each filing is its own story."""

    __tablename__ = "stories"
    __table_args__ = (
        enum_check("coverage", Coverage, "ck_stories_coverage", nullable=True),
        enum_check("time_precision", TimePrecision, "ck_stories_time_precision"),
        enum_check("primary_event_type", EventType, "ck_stories_primary_event_type", nullable=True),
        enum_check("first_source", SourceGroup, "ck_stories_first_source"),
        Index("ix_stories_first_seen_at", "first_seen_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    first_seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_source: Mapped[str] = mapped_column(String(16), nullable=False)   # SourceGroup
    first_filing_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    first_media_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    media_lead_minutes: Mapped[float | None] = mapped_column(Float)
    coverage: Mapped[str | None] = mapped_column(String(24))
    coverage_final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    time_precision: Mapped[str] = mapped_column(String(16), nullable=False)
    primary_event_type: Mapped[str | None] = mapped_column(String(32))


class StoryDocument(Base, TimestampMixin):
    __tablename__ = "story_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    # unique: a document joins at most one story (spec 6.3)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), unique=True, nullable=False)


class Event(Base, TimestampMixin):
    """A typed financial event extracted from a document (spec 6.4)."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("document_id", "event_type", "symbol", name="uq_events_doc_type_symbol"),
        enum_check("event_type", EventType, "ck_events_event_type"),
        enum_check("extraction_method", ExtractionMethod, "ck_events_extraction_method"),
        CheckConstraint("extraction_confidence >= 0 AND extraction_confidence <= 1", name="ck_events_conf"),
        Index("ix_events_symbol_time", "symbol", "event_time"),
        Index("ix_events_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    story_id: Mapped[int | None] = mapped_column(ForeignKey("stories.id", ondelete="SET NULL"), index=True)
    symbol: Mapped[str | None] = mapped_column(ForeignKey("securities.symbol", ondelete="SET NULL"))
    sector: Mapped[str | None] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fields: Mapped[dict | None] = mapped_column(JSON)
    extraction_method: Mapped[str] = mapped_column(String(8), nullable=False)
    extraction_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    rule_id: Mapped[str | None] = mapped_column(String(64))     # which rule fired (coverage reporting)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    event_time: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_day: Mapped[dt.date | None] = mapped_column(Date)
    intraday: Mapped[bool | None] = mapped_column(Boolean)


# --------------------------------------------------------------------------
# Phase 3: market reaction (one row per story-company or story-sector pair)
# --------------------------------------------------------------------------
class ReactionReturn(Base, TimestampMixin):
    """Event-study outputs for one story-company (scope=stock) or story-sector
    (scope=sector) pair (spec 6.8). Never per document."""

    __tablename__ = "reaction_returns"
    __table_args__ = (
        UniqueConstraint("story_id", "symbol", "sector", "scope", name="uq_reaction_story_target_scope"),
        CheckConstraint("scope IN ('stock', 'sector')", name="ck_reaction_scope"),
        CheckConstraint("link_kind IN ('direct', 'sector_exposed')", name="ck_reaction_link_kind"),
        CheckConstraint("(symbol IS NULL) <> (sector IS NULL) OR scope = 'stock'", name="ck_reaction_target"),
        Index("ix_reaction_symbol_day0", "symbol", "day0"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(8), nullable=False)
    link_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="direct")
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    benchmark: Mapped[str | None] = mapped_column(String(96))    # sector scope: index or EW portfolio used
    day0: Mapped[dt.date] = mapped_column(Date, nullable=False)
    intraday: Mapped[bool] = mapped_column(Boolean, nullable=False)
    ar0: Mapped[float | None] = mapped_column(Float)
    car_0_1: Mapped[float | None] = mapped_column(Float)
    car_0_5: Mapped[float | None] = mapped_column(Float)
    car_0_20: Mapped[float | None] = mapped_column(Float)
    pre_drift: Mapped[float | None] = mapped_column(Float)         # CAR[-5,-1]
    scar_0_1: Mapped[float | None] = mapped_column(Float)          # standardised by estimation residual std
    abn_volume: Mapped[float | None] = mapped_column(Float)
    abn_delivery: Mapped[float | None] = mapped_column(Float)
    alpha: Mapped[float | None] = mapped_column(Float)
    beta: Mapped[float | None] = mapped_column(Float)
    resid_std: Mapped[float | None] = mapped_column(Float)
    est_n: Mapped[int] = mapped_column(Integer, nullable=False)
    missing_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)   # no-trade days in [0,+5]
    circuit_proxy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confounded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    corp_action_window: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    run_label: Mapped[str] = mapped_column(String(16), nullable=False)   # phase3 | phase6


# --------------------------------------------------------------------------
# Phase 4: LLM bookkeeping, teacher labels, earnings (SUE)
# --------------------------------------------------------------------------
class LlmCall(Base, TimestampMixin):
    """One row per LLM request or cache hit (guideline 13). Never holds the key."""

    __tablename__ = "llm_calls"
    __table_args__ = (Index("ix_llm_calls_model_created", "model", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(96), nullable=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)      # llm | mock
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class LlmCache(Base, TimestampMixin):
    """Response cache keyed by hash(task, prompt version, model, input). Never expires;
    a prompt change bumps the version and so the key (guideline 13)."""

    __tablename__ = "llm_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    task: Mapped[str] = mapped_column(String(48), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(96), nullable=False)
    response: Mapped[str] = mapped_column(Text, nullable=False)          # raw JSON text from the model


class TeacherLabel(Base, TimestampMixin):
    """LLM labels used ONLY as training data (guideline 15). Never evaluation."""

    __tablename__ = "teacher_labels"
    __table_args__ = (
        UniqueConstraint("task", "item_key", "prompt_version", "model", name="uq_teacher_item"),
        Index("ix_teacher_task", "task"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task: Mapped[str] = mapped_column(String(48), nullable=False)       # event_type | sentiment | sector_sentiment
    item_key: Mapped[str] = mapped_column(String(128), nullable=False)  # e.g. "doc:123" or "doc:123|sym:TCS"
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(48), nullable=False)
    fields: Mapped[dict | None] = mapped_column(JSON)
    model: Mapped[str] = mapped_column(String(96), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(16), nullable=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)      # llm | mock


class Earnings(Base, TimestampMixin):
    """Quarterly results per company and basis, from NSE results filings (spec 6.5)."""

    __tablename__ = "earnings"
    __table_args__ = (
        UniqueConstraint("symbol", "period_end", "basis", name="uq_earnings_symbol_period_basis"),
        CheckConstraint("basis IN ('consolidated', 'standalone')", name="ck_earnings_basis"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    period_end: Mapped[dt.date] = mapped_column(Date, nullable=False)
    basis: Mapped[str] = mapped_column(String(16), nullable=False)
    filed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))   # exchange broadcast time
    eps: Mapped[float | None] = mapped_column(Float)            # basic EPS, rupees per share
    pat: Mapped[float | None] = mapped_column(Float)            # profit after tax, rupees
    revenue: Mapped[float | None] = mapped_column(Float)        # revenue from operations, rupees
    source: Mapped[str] = mapped_column(String(16), nullable=False)        # xbrl | table | llm
    source_url: Mapped[str | None] = mapped_column(Text)
    sue: Mapped[float | None] = mapped_column(Float)
    sue_metric: Mapped[str | None] = mapped_column(String(8))   # eps | pat
    sue_reason: Mapped[str | None] = mapped_column(String(48))  # e.g. insufficient_history


# --------------------------------------------------------------------------
# Phase 6: sectors, sentiment, affected stocks
# --------------------------------------------------------------------------
_LABELS = "('positive', 'negative', 'neutral')"


class DocumentSector(Base, TimestampMixin):
    """Sectors a document affects: from the filer's industry (method=company) or,
    for macro/regulatory/sector text, from rules or the LLM."""

    __tablename__ = "document_sectors"
    __table_args__ = (UniqueConstraint("document_id", "sector", name="uq_document_sector"),
                      CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_document_sectors_conf"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    sector: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)          # company | rule | llm | mock
    evidence: Mapped[str | None] = mapped_column(String(300))


class EntitySentiment(Base, TimestampMixin):
    """Sentiment toward one company in one document (spec 6.7)."""

    __tablename__ = "entity_sentiment"
    __table_args__ = (UniqueConstraint("document_id", "symbol", name="uq_entity_sentiment"),
                      CheckConstraint(f"label IN {_LABELS}", name="ck_entity_sentiment_label"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(8), nullable=False)
    prob: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)              # P(pos) - P(neg)
    calibrated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)           # rule | model | llm | mock
    model_version: Mapped[str | None] = mapped_column(String(64))


class SectorSentiment(Base, TimestampMixin):
    __tablename__ = "sector_sentiment"
    __table_args__ = (UniqueConstraint("document_id", "sector", name="uq_sector_sentiment"),
                      CheckConstraint(f"label IN {_LABELS}", name="ck_sector_sentiment_label"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    sector: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(8), nullable=False)
    prob: Mapped[float] = mapped_column(Float, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    calibrated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    model_version: Mapped[str | None] = mapped_column(String(64))


class StorySentiment(Base, TimestampMixin):
    """Story-level sentiment per company or sector, as of day 0 (what the study
    and the impact model use) and latest (dashboard only), spec 6.7."""

    __tablename__ = "story_sentiment"
    __table_args__ = (UniqueConstraint("story_id", "symbol", "sector", name="uq_story_sentiment"),
                      CheckConstraint("(symbol IS NULL) <> (sector IS NULL)", name="ck_story_sentiment_target"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(128))
    day0_label: Mapped[str | None] = mapped_column(String(8))
    day0_prob: Mapped[float | None] = mapped_column(Float)
    day0_score: Mapped[float | None] = mapped_column(Float)
    day0_n_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latest_label: Mapped[str | None] = mapped_column(String(8))
    latest_prob: Mapped[float | None] = mapped_column(Float)
    latest_score: Mapped[float | None] = mapped_column(Float)


class StoryAffected(Base, TimestampMixin):
    """Which stocks and sectors a story may affect (spec 6.6): direct mentions and
    sector exposure, each with a relevance score."""

    __tablename__ = "story_affected"
    __table_args__ = (
        UniqueConstraint("story_id", "symbol", "sector", name="uq_story_affected"),
        CheckConstraint("(symbol IS NULL) <> (sector IS NULL)", name="ck_story_affected_target"),
        CheckConstraint("link_kind IN ('direct', 'sector_exposed', 'sector')", name="ck_story_affected_kind"),
        CheckConstraint("relevance >= 0 AND relevance <= 1", name="ck_story_affected_relevance"),
        Index("ix_story_affected_symbol", "symbol"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32))
    sector: Mapped[str | None] = mapped_column(String(128))
    link_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    relevance: Mapped[float] = mapped_column(Float, nullable=False)
    via_sector: Mapped[str | None] = mapped_column(String(128))     # for sector_exposed stocks
    turnover_rank: Mapped[int | None] = mapped_column(Integer)      # within its sector (UI shows top 20)


# --------------------------------------------------------------------------
# Phase 7: impact predictions, alerts, watchlists, webhooks
# --------------------------------------------------------------------------
class ImpactPrediction(Base, TimestampMixin):
    __tablename__ = "impact_predictions"
    __table_args__ = (UniqueConstraint("story_id", "symbol", "model_version", name="uq_impact_story_symbol_model"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    p_large: Mapped[float] = mapped_column(Float, nullable=False)          # isotonic-calibrated
    p_up: Mapped[float | None] = mapped_column(Float)                     # P(up | large move), calibrated
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    predicted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Alert(Base, TimestampMixin):
    """One alert per (story, stock); later documents of the story update it (spec 6.9)."""

    __tablename__ = "alerts"
    __table_args__ = (
        UniqueConstraint("story_id", "symbol", "sector", name="uq_alert_story_target"),
        CheckConstraint("relevance >= 0 AND relevance <= 1 AND confidence >= 0 AND confidence <= 1",
                        name="ck_alert_scores"),
        CheckConstraint("link_kind IN ('direct', 'sector_exposed', 'sector')", name="ck_alert_link_kind"),
        CheckConstraint("symbol IS NOT NULL OR sector IS NOT NULL", name="ck_alert_target"),
        Index("ix_alerts_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"))
    story_id: Mapped[int] = mapped_column(ForeignKey("stories.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32), index=True)    # None for a sector-level alert
    sector: Mapped[str | None] = mapped_column(String(128))
    link_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    event_type: Mapped[str | None] = mapped_column(String(32))
    relevance: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_parts: Mapped[dict] = mapped_column(JSON, nullable=False)   # impact prob, analog agreement, extraction conf, weights
    direction: Mapped[str | None] = mapped_column(String(8))               # up | down | None
    analogs: Mapped[dict | None] = mapped_column(JSON)
    explanation: Mapped[str | None] = mapped_column(Text)
    explanation_method: Mapped[str | None] = mapped_column(String(8))      # llm | mock | template
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="new")   # new | updated
    first_alerted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latency_seconds: Mapped[float | None] = mapped_column(Float)           # first document seen -> alert created


class Watchlist(Base, TimestampMixin):
    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    include_sector_exposure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    min_relevance: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    min_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.3)
    items: Mapped[list[WatchlistItem]] = relationship(back_populates="watchlist", cascade="all, delete-orphan")


class WatchlistItem(Base, TimestampMixin):
    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint("watchlist_id", "symbol", "sector", name="uq_watchlist_item"),
        CheckConstraint("(symbol IS NULL) <> (sector IS NULL)", name="ck_watchlist_item_target"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    watchlist_id: Mapped[int] = mapped_column(ForeignKey("watchlists.id", ondelete="CASCADE"), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32), index=True)
    sector: Mapped[str | None] = mapped_column(String(128))
    watchlist: Mapped[Watchlist] = relationship(back_populates="items")


class Webhook(Base, TimestampMixin):
    """Signing secret = HMAC(WEBHOOK_MASTER_KEY, id:nonce), shown to the client once.
    Only the nonce and a hash are stored."""

    __tablename__ = "webhooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret_nonce: Mapped[str] = mapped_column(String(64), nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class WebhookDelivery(Base, TimestampMixin):
    __tablename__ = "webhook_deliveries"
    __table_args__ = (UniqueConstraint("webhook_id", "alert_id", "kind", name="uq_delivery"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    webhook_id: Mapped[int] = mapped_column(ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False, index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8), nullable=False, default="alert")    # alert | test
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")  # pending | delivered | failed
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
