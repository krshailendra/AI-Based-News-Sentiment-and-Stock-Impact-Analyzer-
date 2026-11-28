"""Worker process (spec 4, 6.10): APScheduler jobs, all times IST.

  every 5 min, 06:00-24:00   NSE announcements + RSS + regulators -> analysis -> fusion -> alerts
  hourly, 00:00-06:00        the same, overnight
  every 30 min, 08:00-22:00  Google News RSS for watchlist stocks only
  every 2 min                pending webhook deliveries (retries with back-off)
  every minute, 07:00-23:59  BSE announcements RSS
  daily 06:15                Google News for every Nifty 500 company
  daily 19:30                new sessions appended to prices (NSE, indices, BSE) -> earnings + SUE for
                             companies that just reported -> embeddings -> event returns -> alert rescore
  weekly (Sun 07:00)         security master; full price rebuild (if the raw archive exists); impact retrain
  at start                   catch-up: missed days' filings + one live cycle; the evening update if prices are behind

Run from backend/:  python -m worker            (add --once to run one live cycle and exit)
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import get_settings, is_seed_install
from app.timeutil import IST
from pipeline.jobs import job_run, setup_logging

log = logging.getLogger("worker")


def _safe(name: str, fn) -> None:  # noqa: ANN001
    """A failing job must not stop the scheduler; job_run records the error."""
    try:
        fn()
    except Exception:
        log.exception("job %s failed", name)


def live() -> None:
    from pipeline.live import live_cycle

    _safe("live-cycle", live_cycle)


def catch_up() -> None:
    from pipeline.live import catch_up as run

    _safe("catch-up", run)


def bse_feed() -> None:
    """BSE's RSS feed holds only the latest ~50 announcements, so it is read every
    minute between live cycles (one small request); the live cycle analyses them."""
    from pipeline.announcements import poll_bse

    _safe("bse-feed", poll_bse)


def google_news() -> None:
    from pipeline.live import google_news_cycle

    _safe("google-news-cycle", google_news_cycle)


def news_sweep() -> None:
    """Once a day: Google News RSS for every Nifty 500 company (watchlists get it every 30 min).
    ~500 requests at the polite 1.5 s spacing, about 13 minutes."""
    def run() -> None:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models import Security
        from pipeline.jobs import job_run
        from pipeline.media_jobs import poll_google_news

        with session_scope() as s:
            syms = list(s.scalars(select(Security.symbol).where(Security.in_nifty500.is_(True))))
        with job_run("google-news-sweep") as c:
            mc = poll_google_news(syms)
            c.fetched, c.processed, c.failed = mc.fetched_items, mc.new_docs, mc.failed

    _safe("google-news-sweep", run)


def webhooks() -> None:
    from pipeline.live import deliver

    _safe("webhook-deliveries", deliver)


MIN_RAW_BHAVCOPY_FILES = 250       # about a year: below this the raw archive cannot rebuild prices


def raw_archive_complete() -> bool:
    from app.config import RAW_DIR

    root = RAW_DIR / "bhavcopy"
    return root.exists() and sum(1 for _ in root.rglob("*.zip")) >= MIN_RAW_BHAVCOPY_FILES


RESULTS_LOOKBACK_DAYS = 5      # results filed in this window get their XBRL earnings and SUE fetched
ALERT_RESCORE_DAYS = 10        # alerts this recent are re-scored after prices and SUE update


def recent_results_symbols(days: int = RESULTS_LOOKBACK_DAYS) -> list[str]:
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Event, Security

    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    with session_scope() as s:
        return sorted(set(s.scalars(select(Event.symbol).join(Security, Security.symbol == Event.symbol)
                                    .where(Event.event_type == "results", Event.event_time >= since,
                                           Security.in_nifty500.is_(True)))))


def evening() -> None:
    """Daily, after NSE publishes the bhavcopy:
    1. append the new sessions to the price store (NSE, indices, BSE-only) - works from the
       processed store, so a docker install without the raw archive stays current too;
    2. fetch XBRL earnings for companies that just reported, and recompute SUE;
    3. embeddings for documents not yet in semantic search;
    4. event returns for windows that have now closed;
    5. re-score recent alerts (new prices, SUE and analogs)."""
    from pipeline import cli
    from pipeline.live import reset_engine
    from pipeline.search import embed_documents

    _safe("update-prices", lambda: cli.main(["update-prices"]))
    reset_engine()                     # the cached engine holds the old calendar and market data
    syms = recent_results_symbols()
    if syms:
        _safe("earnings-recent", lambda: cli.main(["backfill-earnings", "--symbols", *syms]))
    _safe("embed-documents", embed_documents)
    if is_seed_install():
        log.info("seed install: keeping the shipped full-history event study (no recompute on a subset)")
    else:
        _safe("run-study", lambda: cli.main(["run-study", "--run", "phase6"]))
    since = (dt.datetime.now(IST).date() - dt.timedelta(days=ALERT_RESCORE_DAYS)).isoformat()
    _safe("rescore-alerts", lambda: cli.main(["run-alerts", "--since", since, "--refresh-scores"]))


def weekly() -> None:
    """Security master; a full price rebuild where the raw archive exists (it also detects symbol
    renames, which the daily append cannot); a retrain of the impact model on the newly closed windows."""
    from pipeline import cli

    _safe("backfill-securities", lambda: cli.main(["backfill-securities"]))
    if raw_archive_complete():
        _safe("build-prices", lambda: cli.main(["build-prices"]))
        _safe("adjust-prices", lambda: cli.main(["adjust-prices"]))
    if is_seed_install():
        log.info("seed install: keeping the shipped impact model (no retrain on a subset)")
    else:
        _safe("train-impact", lambda: cli.main(["train-impact"]))
        from pipeline.live import reset_engine

        reset_engine()


def stale_prices(now: dt.datetime | None = None) -> bool:
    """True when the price store is behind the last weekday session (e.g. a container started days
    after its seed was built)."""
    from pipeline.prices.incremental import last_stored_session

    last = last_stored_session()
    if last is None:
        return False
    now = now or dt.datetime.now(IST)
    expected = now.date() if now.time() >= dt.time(19, 30) else now.date() - dt.timedelta(days=1)
    while expected.weekday() >= 5:
        expected -= dt.timedelta(days=1)
    return last < expected


def main() -> None:
    setup_logging()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="run one live cycle and exit")
    args = ap.parse_args()
    s = get_settings()
    log.info("worker starting (LLM_MOCK=%s)", s.llm_mock)
    if args.once:
        with job_run("worker-once"):
            live()
        return
    sched = BlockingScheduler(timezone=IST, job_defaults={"coalesce": True, "max_instances": 1,
                                                          "misfire_grace_time": 120})
    # results and board outcomes are often filed in the evening: every 5 min 06:00-23:59, hourly overnight
    sched.add_job(live, CronTrigger(minute="*/5", hour="6-23", timezone=IST), id="live")
    sched.add_job(live, CronTrigger(minute=0, hour="0-5", timezone=IST), id="live-night")
    sched.add_job(bse_feed, CronTrigger(minute="*", hour="7-23", timezone=IST), id="bse_feed",
                  max_instances=1, coalesce=True)
    sched.add_job(google_news, CronTrigger(minute="*/30", hour="8-21", timezone=IST), id="google_news")
    sched.add_job(news_sweep, CronTrigger(hour=6, minute=15, timezone=IST), id="news_sweep",
                  max_instances=1, coalesce=True)
    sched.add_job(webhooks, CronTrigger(minute="*/2", timezone=IST), id="webhooks")
    sched.add_job(evening, CronTrigger(hour=19, minute=30, timezone=IST), id="evening")
    sched.add_job(weekly, CronTrigger(day_of_week="sun", hour=7, minute=0, timezone=IST), id="weekly")
    # catch up at start: fetch news and filings now, and bring prices up to date if the store is behind
    now = dt.datetime.now(IST)
    sched.add_job(catch_up, "date", run_date=now + dt.timedelta(seconds=20), id="live-catch-up")
    if stale_prices():
        log.info("price store is behind the last session: running the evening update now")
        sched.add_job(evening, "date", run_date=now + dt.timedelta(seconds=60), id="evening-catch-up")
    log.info("jobs: %s", [j.id for j in sched.get_jobs()])
    sched.start()


if __name__ == "__main__":
    main()
