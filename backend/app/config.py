"""Typed configuration loaded from environment / .env (guideline 11)."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root = two levels up from this file (backend/app/config.py -> repo/).
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
# Written when a container fills an empty data volume from data/seed/ (pipeline.bootstrap). A seed install
# holds recent stories only, so jobs that would recompute full-history artefacts (the event study, the
# impact model, the SUE split) keep the shipped, evaluated ones instead of overwriting them with a subset.
SEED_MARKER = DATA_DIR / ".seed_install"


def is_seed_install() -> bool:
    return SEED_MARKER.exists()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM (model ids verified with client.models.list(); see docs/DATA_SOURCES.md)
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    llm_mock: bool = Field(default=True, alias="LLM_MOCK")
    groq_model_fast: str = Field(default="qwen/qwen3.8-27b", alias="GROQ_MODEL_FAST")
    groq_model_strong: str = Field(default="openai/gpt-oss-120b", alias="GROQ_MODEL_STRONG")
    groq_reasoning_effort: str = Field(default="low", alias="GROQ_REASONING_EFFORT")
    # teacher labels / gold pre-labels: tried in order when a model's daily token quota (TPD) is spent.
    # Empty = fast model, then openai/gpt-oss-20b, then the strong model (each verified by a live request).
    groq_teacher_models: str = Field(default="", alias="GROQ_TEACHER_MODELS")
    groq_rpm: int = Field(default=30, alias="GROQ_RPM")              # requests/minute per model (client-side cap)
    groq_tpm: int = Field(default=8000, alias="GROQ_TPM")            # tokens/minute per model; updated from headers
    groq_min_remaining_requests: int = Field(default=10, alias="GROQ_MIN_REMAINING_REQUESTS")
    llm_timeout_seconds: float = Field(default=60.0, alias="LLM_TIMEOUT_SECONDS")

    # Database
    database_url: str = Field(default="sqlite:///data/arihant.sqlite", alias="DATABASE_URL")

    # Backfill window
    backfill_start: dt.date = Field(default=dt.date(2022, 1, 1), alias="BACKFILL_START")
    backfill_end: dt.date | None = Field(default=None, alias="BACKFILL_END")

    # Polite fetching
    http_min_delay_seconds: float = Field(default=1.5, alias="HTTP_MIN_DELAY_SECONDS")
    http_max_retries: int = Field(default=4, alias="HTTP_MAX_RETRIES")
    http_timeout_seconds: float = Field(default=30.0, alias="HTTP_TIMEOUT_SECONDS")

    # Story fusion (spec 6.3): cosine threshold, tuned on the gold-pair dev split
    fusion_threshold: float = Field(default=0.73, alias="FUSION_THRESHOLD")   # best F1 on the gold-pair dev split

    # Alerts / webhooks (spec 6.9)
    alert_min_relevance: float = Field(default=0.5, alias="ALERT_MIN_RELEVANCE")
    alert_min_confidence: float = Field(default=0.3, alias="ALERT_MIN_CONFIDENCE")
    webhook_master_key: str = Field(default="dev-change-me-webhook-key", alias="WEBHOOK_MASTER_KEY")
    # local testing only: allow http:// and private/loopback webhook targets (off = SSRF protection on)
    webhook_allow_insecure: bool = Field(default=False, alias="WEBHOOK_ALLOW_INSECURE")

    # API
    api_key: str = Field(default="dev-change-me", alias="API_KEY")
    frontend_origin: str = Field(default="http://localhost:5173", alias="FRONTEND_ORIGIN")
    # single-container deployments: folder with the built dashboard, served by the API (empty = off)
    static_dir: str = Field(default="", alias="STATIC_DIR")
    # Off by default. The online snapshot on free 512 MB hosting: the API serves the seed data as-is, with
    # no live worker, no transformer models, no embedder (keyword search only) and no watchlist back-fill.
    # Everything shown was produced by the full pipeline; the full live app is docker-compose.yml.
    lite_mode: bool = Field(default=False, alias="LITE_MODE")

    @property
    def end_date(self) -> dt.date:
        return self.backfill_end or dt.date.today()

    def resolved_database_url(self) -> str:
        """Make a relative sqlite path absolute against the repo root."""
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix):
            raw = self.database_url[len(prefix):]
            p = Path(raw)
            if not p.is_absolute():
                p = REPO_ROOT / p
            p.parent.mkdir(parents=True, exist_ok=True)
            return f"{prefix}{p.as_posix()}"
        return self.database_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
