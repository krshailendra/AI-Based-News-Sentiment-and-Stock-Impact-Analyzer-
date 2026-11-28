"""Job-run bookkeeping: one summary log line and one `job_runs` row per run
(guideline 11)."""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from app.db import session_scope
from app.models import JobRun

log = logging.getLogger("jobs")


@dataclass
class JobCounts:
    fetched: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    extra: dict[str, object] = field(default_factory=dict)


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


@contextmanager
def job_run(name: str) -> Iterator[JobCounts]:
    started = dt.datetime.now(dt.UTC)
    counts = JobCounts()
    error: str | None = None
    try:
        yield counts
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        finished = dt.datetime.now(dt.UTC)
        extra = " ".join(f"{k}={v}" for k, v in counts.extra.items())
        log.info(
            "job=%s status=%s fetched=%d processed=%d skipped=%d failed=%d seconds=%.1f %s",
            name, "error" if error else "ok", counts.fetched, counts.processed,
            counts.skipped, counts.failed, (finished - started).total_seconds(), extra,
        )
        with session_scope() as s:
            s.add(JobRun(job=name, started_at=started, finished_at=finished,
                         fetched=counts.fetched, processed=counts.processed,
                         failed=counts.failed, error=error))
