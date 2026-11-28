"""/health: liveness, last run of each worker job, model status, data coverage."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import REPO_ROOT, get_settings
from app.models import Alert, Document, Event, JobRun, Security, Story
from app.schemas.api import Health, JobStatus
from app.timeutil import now_utc
from pipeline.nlp.embeddings import available as embeddings_available

WORKER_JOBS = ["live-cycle", "google-news-cycle", "webhook-deliveries", "backfill-prices", "build-prices",
               "adjust-prices", "run-study", "backfill-securities", "backfill-announcements"]
STALE_AFTER = dt.timedelta(hours=26)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t.replace(tzinfo=dt.UTC) if t is not None and t.tzinfo is None else t


def model_status() -> dict:
    out = {}
    for name in ("event_classifier", "entity_sentiment", "impact"):
        p = REPO_ROOT / "models" / name
        ok = (p / "model" / "config.json").exists() or (p / "meta.json").exists()
        out[name] = {"installed": ok, "fallback": None if ok else
                     ("rules + LLM" if name != "impact" else "analogs + extraction confidence only")}
    return out


def health(s: Session) -> Health:
    jobs: list[JobStatus] = []
    names = sorted(set(WORKER_JOBS) | set(s.scalars(select(JobRun.job).distinct())))
    degraded = False
    for job in names:
        last = s.scalar(select(JobRun).where(JobRun.job == job).order_by(JobRun.started_at.desc()).limit(1))
        ok = s.scalar(select(func.max(JobRun.finished_at)).where(JobRun.job == job, JobRun.error.is_(None),
                                                               JobRun.finished_at.is_not(None)))
        if last is None:
            continue
        status = "error" if last.error else "ok"
        if job in ("live-cycle",) and (ok is None or now_utc() - _aware(ok) > STALE_AFTER):
            degraded = True
        jobs.append(JobStatus(job=job, last_success=_aware(ok), last_run=_aware(last.started_at),
                              last_status=status, last_error=(last.error or "")[:300] or None))
    counts = {
        "securities": s.scalar(select(func.count()).select_from(Security)),
        "documents": s.scalar(select(func.count()).select_from(Document)),
        "events": s.scalar(select(func.count()).select_from(Event)),
        "stories": s.scalar(select(func.count()).select_from(Story)),
        "alerts": s.scalar(select(func.count()).select_from(Alert)),
    }
    by_group = dict(s.execute(select(Document.source_group, func.count()).group_by(Document.source_group)).all())
    counts.update({f"documents_{k}": v for k, v in by_group.items()})
    rng = s.execute(select(func.min(Document.published_at), func.max(Document.published_at))).one()
    return Health(status="degraded" if degraded else "ok",
                  llm_mode="mock" if get_settings().llm_mock else "live",
                  models=model_status(), jobs=jobs, counts=counts,
                  data_range={"documents_from": rng[0], "documents_to": rng[1]},
                  lite_mode=get_settings().lite_mode, semantic_search=embeddings_available())
