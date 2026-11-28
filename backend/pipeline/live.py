"""Live cycle (spec 6.10): new filings and articles -> analysis -> story fusion
-> alerts -> webhooks. Called by the worker every 5 minutes; idempotent."""
from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import select

from app.db import session_scope
from app.models import Alert, WatchlistItem, WebhookDelivery
from pipeline.alerts.engine import AlertEngine, alert_payload
from pipeline.alerts.webhook import deliver_pending
from pipeline.analyze import analyze
from pipeline.announcements import poll_bse, poll_today
from pipeline.jobs import job_run
from pipeline.media_jobs import poll_feeds, poll_google_news
from pipeline.nlp.stories import finalize_coverage, fuse_incremental

log = logging.getLogger("live")
LIVE_LLM_BUDGET = 20               # LLM calls per cycle (entity disambiguation, sector tags)
_engine: AlertEngine | None = None


def reset_engine() -> None:
    """Drop the cached alert engine (calendar, market data, impact model, analogs) so the next cycle
    reloads them - called after the evening price update and the weekly retrain."""
    global _engine
    _engine = None


def engine() -> AlertEngine:
    global _engine
    if _engine is None:
        _engine = AlertEngine()
    return _engine


CATCH_UP_AFTER = dt.timedelta(hours=6)     # a gap longer than this since the last NSE filing triggers a catch-up
DEFAULT_LOOKBACK = dt.timedelta(hours=96)


def latest_filing_time() -> dt.datetime | None:
    from sqlalchemy import func

    from app.models import Document

    with session_scope() as s:
        t = s.scalar(select(func.max(Document.published_at)).where(Document.source == "nse_announcement"))
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=dt.UTC))


def catch_up() -> dict:
    """After downtime (worker stopped, or a container started days after its seed was built): fetch the
    NSE announcements of every missed day, then run one live cycle whose story fusion looks back far
    enough to cover them. Alerts for these stories carry their true (late) latency."""
    from pipeline.announcements import ingest_range

    last = latest_filing_time()
    now = dt.datetime.now(dt.UTC)
    if last is None or now - last < CATCH_UP_AFTER:
        return live_cycle()
    with job_run("catch-up") as c:
        r = ingest_range(last.date(), now.date())
        c.fetched, c.processed = r.days, r.new_docs
        c.extra.update(since=last.isoformat(), failed_days=len(r.failed_days))
    return live_cycle(lookback=max(DEFAULT_LOOKBACK, now - last + dt.timedelta(days=1)))


_cycle_lock = threading.Lock()


def live_cycle(fetch: bool = True, lookback: dt.timedelta = DEFAULT_LOOKBACK) -> dict:
    """One cycle; a second caller while one runs (the catch-up overlapping a scheduled cycle) skips,
    since two concurrent fusions could create duplicate stories."""
    if not _cycle_lock.acquire(blocking=False):
        log.info("live cycle already running: skipped")
        return {"skipped": "another live cycle is running"}
    try:
        return _live_cycle(fetch, lookback)
    finally:
        _cycle_lock.release()


def _live_cycle(fetch: bool, lookback: dt.timedelta) -> dict:
    out: dict = {}
    with job_run("live-cycle") as c:
        if fetch:
            ann = poll_today()
            bse = poll_bse()
            feeds = poll_feeds()
            out.update(new_filings=ann.new_docs, new_bse_filings=bse.new_docs, new_media=feeds.new_docs)
            c.fetched = ann.records + bse.records + feeds.fetched_items
        ac = analyze(llm_budget=LIVE_LLM_BUDGET)
        from pipeline.fields_job import run_rule_fields

        out["rule_fields"] = run_rule_fields(since=dt.datetime.now(dt.UTC) - lookback).extracted
        touched = fuse_incremental(lookback=lookback)
        out["finalized"] = finalize_coverage()
        alerts = engine().run(story_ids=touched) if touched else None
        out["impact_scored"] = engine().score_impact(story_ids=touched) if touched else 0
        out.update(analyzed=ac.documents, stories_touched=len(touched),
                   alerts_created=alerts.created if alerts else 0, alerts_updated=alerts.updated if alerts else 0)
        if alerts and alerts.latencies:
            out["alert_latency_seconds_max"] = max(alerts.latencies)
        out.update(deliver())
        from pipeline.search import index_documents

        out["fts_indexed"] = index_documents()      # new filings and articles are searchable within a cycle
        c.processed = ac.documents
        c.extra.update(**out)
    return out


def deliver() -> dict:
    def payload(d: WebhookDelivery) -> dict:
        with session_scope() as s:
            if d.kind == "test":
                return {"type": "test", "message": "Test delivery from the News Impact Analyzer.",
                        "sent_at": dt.datetime.now(dt.UTC).isoformat()}
            alert = s.get(Alert, d.alert_id)
            return alert_payload(s, alert) if alert else {"type": "alert", "alert_id": d.alert_id, "deleted": True}
    return deliver_pending(payload)


def watchlist_symbols() -> list[str]:
    with session_scope() as s:
        return sorted({x for (x,) in s.execute(select(WatchlistItem.symbol).where(WatchlistItem.symbol.is_not(None)))})


def google_news_cycle() -> dict:
    from pipeline.media_jobs import SEBI_DIRECT_OK, poll_sebi_fallback

    with job_run("google-news-cycle") as c:
        mc = poll_google_news(watchlist_symbols())
        c.fetched, c.processed = mc.fetched_items, mc.new_docs
        if not SEBI_DIRECT_OK["ok"]:          # sebi.gov.in unreachable: SEBI releases via Google News
            sb = poll_sebi_fallback()
            c.extra.update(sebi_via_google=sb.new_docs)
    return {"new": mc.new_docs}
