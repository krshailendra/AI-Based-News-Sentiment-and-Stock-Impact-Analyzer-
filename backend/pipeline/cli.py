"""Pipeline CLI: python -m pipeline.cli <command> [--from YYYY-MM-DD] [--to YYYY-MM-DD]

Every command logs one summary line (fetched, processed, skipped, failed) and
writes a `job_runs` row.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

import pandas as pd

from app.config import PROCESSED_DIR, RAW_DIR, REPO_ROOT, get_settings
from app.db import session_scope
from pipeline.ingest.http import PoliteClient, RequestFailedError
from pipeline.ingest.indices import fetch_indices
from pipeline.ingest.nse_bhavcopy import UDIFF_CUTOVER, cached_bhavcopy, fetch_bhavcopy
from pipeline.ingest.nse_corp_actions import fetch_corp_actions, parse_corp_actions
from pipeline.ingest.nse_delivery import fetch_delivery
from pipeline.ingest.securities import fetch_master_files, load_securities, parse_equity_l, parse_nifty500
from pipeline.jobs import job_run, setup_logging
from pipeline.prices.calendar import load_non_trading, save_non_trading

log = logging.getLogger("cli")
GOLD_TASKS = ["events", "sentiment", "entities", "sector", "fusion", "relevance", "search", "fields"]

# ~300 trading days before the study window, for the beta estimation window.
PRICE_LOOKBACK_DAYS = 450
PRICES_ADJ = PROCESSED_DIR / "prices_adj"
FACTORS_PATH = PROCESSED_DIR / "corp_action_factors.parquet"
REVIEW_PATH = PROCESSED_DIR / "adjust_review.parquet"


def _date(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _days(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


# -- commands -------------------------------------------------------------
def cmd_backfill_securities(_args: argparse.Namespace) -> int:
    from pipeline.ingest import bse_bhavcopy

    with job_run("backfill-securities") as c, PoliteClient(warm_nse=True) as client:
        eq_path, n5_path = fetch_master_files(client)
        c.fetched = 2
        eq, n5 = parse_equity_l(eq_path), parse_nifty500(n5_path)
        bse = None
        with PoliteClient(warm_url=bse_bhavcopy.BSE_HOME) as bse_client:
            got = bse_bhavcopy.fetch_latest(bse_client)
        if got is None:
            log.warning("BSE bhavcopy unavailable; BSE codes not refreshed this run")
        else:
            bse = bse_bhavcopy.parse(got[0])
            c.fetched += 1
            c.extra.update(bse_file_date=got[1])
        with session_scope() as s:
            counts = load_securities(s, eq, n5, bse)
        c.processed = counts.securities_inserted + counts.securities_updated
        c.extra.update(inserted=counts.securities_inserted, updated=counts.securities_updated,
                       nifty500=counts.nifty500, aliases=counts.aliases_written, bse_codes=counts.bse_codes,
                       bse_only=counts.bse_only)
    return 0


def cmd_backfill_prices(args: argparse.Namespace) -> int:
    """Fetch CM bhavcopy for every calendar day in range (weekends too: NSE has
    held Saturday sessions), plus delivery and index files on trading days.
    Resumable: cached files are never re-requested; confirmed non-trading days
    are remembered."""
    s = get_settings()
    start = args.start or (s.backfill_start - dt.timedelta(days=PRICE_LOOKBACK_DAYS))
    end = args.end or s.end_date
    today = dt.date.today()
    non_trading = load_non_trading()
    trading = new_holidays = missing_deliv = missing_idx = 0

    with job_run("backfill-prices") as c, PoliteClient(warm_nse=True) as client:
        for i, day in enumerate(_days(start, end)):
            if day in non_trading:
                c.skipped += 1
                continue
            try:
                cached, _ = cached_bhavcopy(day)
                path = cached if cached else fetch_bhavcopy(client, day)[0]
                weekday = day.weekday() < 5
                if path is None and weekday and day < today:
                    path = fetch_bhavcopy(client, day)[0]  # check once more
                if path is None:
                    if day < today:
                        non_trading.add(day)
                        new_holidays += 1
                    c.skipped += 1
                    continue
                trading += 1
                if cached is None:
                    c.fetched += 1
                if fetch_delivery(client, day) is None:
                    missing_deliv += 1
                if fetch_indices(client, day) is None:
                    missing_idx += 1
                c.processed += 1
            except RequestFailedError as exc:
                log.warning("day=%s failed: %s", day, exc)
                c.failed += 1
            if i % 25 == 0:
                save_non_trading(non_trading)
                log.info("progress day=%s trading=%d holidays_new=%d failed=%d", day, trading, new_holidays, c.failed)
        save_non_trading(non_trading)
        c.extra.update(start=start, end=end, trading_days=trading, new_non_trading=new_holidays,
                       missing_delivery=missing_deliv, missing_index=missing_idx)
    return 0 if c.failed == 0 else 1


def cmd_backfill_corp_actions(args: argparse.Namespace) -> int:
    s = get_settings()
    start = args.start or (s.backfill_start - dt.timedelta(days=PRICE_LOOKBACK_DAYS))
    end = args.end or s.end_date
    with job_run("backfill-corp-actions") as c, PoliteClient(warm_nse=True) as client:
        paths = fetch_corp_actions(client, start, end)
        c.fetched = len(paths)
        c.processed = len(parse_corp_actions(paths))
        c.extra.update(start=start, end=end)
    return 0


def cmd_build_prices(_args: argparse.Namespace) -> int:
    from pipeline.prices.build import build_prices

    with job_run("build-prices") as c:
        rep = build_prices()
        c.processed = rep.rows
        c.extra.update(days=rep.days_total, newly_staged=rep.days_staged, index_rows=rep.index_rows,
                       close_mismatches=rep.close_mismatches, renames=len(rep.renames),
                       days_without_delivery=len(rep.missing_delivery_days))
    return 0


def cmd_adjust_prices(_args: argparse.Namespace) -> int:
    from pipeline.prices.adjust import apply_adjustment, build_factors, review_large_moves
    from pipeline.prices.build import _write_partitioned, apply_renames, load_prices_unadj, load_renames

    with job_run("adjust-prices") as c:
        prices = load_prices_unadj()
        ca = parse_corp_actions(sorted((RAW_DIR / "corp_actions").glob("*.json")))
        ca = ca.dropna(subset=["ex_date"])
        renames = load_renames()
        if renames and not ca.empty:
            ca = apply_renames(ca.rename(columns={"ex_date": "date"}), renames).rename(columns={"date": "ex_date"})
        factors = build_factors(ca, prices)
        factors.to_parquet(FACTORS_PATH, index=False)
        adjusted = apply_adjustment(prices, factors)
        _write_partitioned(adjusted, PRICES_ADJ)
        review = review_large_moves(adjusted)
        review.to_parquet(REVIEW_PATH, index=False)

        status = factors["status"].value_counts().to_dict() if not factors.empty else {}
        c.processed = len(adjusted)
        c.extra.update(actions=len(factors), review_flags=len(review),
                       **{f"status_{k}": v for k, v in status.items()})
        unresolved = factors[factors["status"].isin(["no_jump_found", "unparsed"])] if not factors.empty else factors
        for r in unresolved.itertuples():
            log.warning("review corp action symbol=%s ex=%s kind=%s text=%s observed=%s status=%s subject=%r",
                        r.symbol, r.ex_date, r.kind, r.text_factor, r.observed_jump, r.status, r.subject)
    return 0


def cmd_summary(_args: argparse.Namespace) -> int:
    """Print what the processed store holds (used in phase reports)."""
    from pipeline.prices.calendar import TradingCalendar

    cal = TradingCalendar.from_parquet()
    adj = pd.read_parquet(PRICES_ADJ, columns=["symbol", "date"])
    print(f"trading days: {len(cal)}  ({cal.first} .. {cal.last})")
    print(f"price rows: {len(adj):,}  symbols: {adj['symbol'].nunique():,}")
    if FACTORS_PATH.exists():
        f = pd.read_parquet(FACTORS_PATH)
        print("corp-action factor status:", f["status"].value_counts().to_dict())
    if REVIEW_PATH.exists():
        print("post-adjustment |return|>35% flags:", len(pd.read_parquet(REVIEW_PATH)))
    print(f"UDiFF cutover used by fetcher: {UDIFF_CUTOVER}")
    return 0


# -- Phase 2: announcements ---------------------------------------------------
def cmd_backfill_announcements(args: argparse.Namespace) -> int:
    from pipeline.announcements import ingest_range

    s = get_settings()
    start, end = args.start or s.backfill_start, args.end or s.end_date
    with job_run("backfill-announcements") as c:
        r = ingest_range(start, end)
        c.fetched, c.processed, c.failed = r.days, r.new_docs, len(r.failed_days)
        c.extra.update(start=start, end=end, records=r.records, rejected=r.rejected)
        for d in r.failed_days[:20]:
            log.warning("announcements failed day=%s (re-run to retry)", d)
    return 0 if not r.failed_days else 1


def cmd_backfill_bse_prices(args: argparse.Namespace) -> int:
    from pipeline.ingest.bse_prices import backfill

    end = args.end or dt.date.today()
    start = args.start or end - dt.timedelta(days=400)
    with job_run("backfill-bse-prices") as c:
        r = backfill(start, end)
        c.fetched, c.processed = r["files"], r["rows"]
        c.extra.update(**r)
    return 0


def cmd_poll_bse(_args: argparse.Namespace) -> int:
    from pipeline.announcements import poll_bse

    with job_run("poll-bse-announcements") as c:
        r = poll_bse()
        c.fetched, c.processed, c.failed = r.records, r.new_docs, len(r.failed_days)
        c.extra.update(skipped_non_equity=r.rejected)
    return 0


def cmd_poll_announcements(_args: argparse.Namespace) -> int:
    from pipeline.announcements import poll_today

    with job_run("poll-announcements") as c:
        r = poll_today()
        c.fetched, c.processed, c.failed = r.days, r.new_docs, len(r.failed_days)
        c.extra.update(records=r.records)
    return 0


def cmd_type_events(_args: argparse.Namespace) -> int:
    from pipeline.announcements import type_documents

    with job_run("type-events") as c, session_scope() as s:
        tc = type_documents(s)
        c.processed = tc.documents
        c.extra.update(typed=tc.typed, needs_model=tc.needs_model, events=tc.events,
                       coverage=f"{tc.typed / tc.documents:.3f}" if tc.documents else "n/a")
    return 0


def cmd_extract_texts(args: argparse.Namespace) -> int:
    from pipeline.announcements import extract_texts

    s = get_settings()
    start, end = args.start or s.backfill_start, args.end or s.end_date
    with job_run("extract-texts") as c:
        ec = extract_texts(start, end, nifty500_only=not args.all_filers, limit=args.limit)
        c.processed = ec.attempted
        c.extra.update(**{f"status_{k}": v for k, v in ec.by_status.items()})
    return 0


def cmd_report_announcements(_args: argparse.Namespace) -> int:
    from pipeline.announcements import REPORT_PATH, build_report

    print(build_report())
    print(f"(written to {REPORT_PATH})")
    return 0


# -- Phase 3: event study --------------------------------------------------------
def _refuse_if_stories_exist(force: bool, command: str) -> bool:
    """Full story rebuilds delete every story: alerts, study rows and the story-keyed relevance gold
    labels then point at nothing. Refuse on a populated database unless --force is given."""
    from sqlalchemy import func, select

    from app.models import Story

    with session_scope() as s:
        n = s.scalar(select(func.count()).select_from(Story))
    if n and not force:
        print(f"{command}: {n:,} stories exist and this rebuild deletes them all (alerts and relevance gold "
              "labels are keyed by story id). Use `fuse-stories` (incremental) or `resplit-stories` instead, "
              "or pass --force for a deliberate full rebuild.", file=sys.stderr)
        return True
    return False


def cmd_build_stories(args: argparse.Namespace) -> int:
    from pipeline.prices.calendar import TradingCalendar
    from pipeline.study.runner import build_phase3_stories

    if _refuse_if_stories_exist(args.force, "build-stories"):
        return 2
    with job_run("build-stories") as c, session_scope() as s:
        sb = build_phase3_stories(s, TradingCalendar.from_parquet())
        c.processed = sb.stories
        c.extra.update(events_mapped=sb.events_mapped, documents=sb.documents,
                       merged_duplicates=sb.merged_duplicates, beyond_calendar=sb.beyond_calendar)
    return 0


def cmd_run_study(args: argparse.Namespace) -> int:
    from pipeline.study.runner import build_aggregates, run_study, write_report

    with job_run("run-study") as c:
        rep = run_study(args.run)
        tables = build_aggregates(args.run)
        counts = {"pairs": rep.pairs, "excluded": dict(rep.excluded)}
        if args.run == "phase6":
            from pipeline.study.runner import STUDY_DIR, write_phase6_report

            stock = pd.read_parquet(STUDY_DIR / "phase6" / "reaction_stock.parquet")
            lead = stock.loc[stock["coverage"] == "both_media_first", "media_lead_minutes"].dropna()
            counts["median_media_lead_minutes"] = float(lead.median()) if len(lead) else None
            p3 = STUDY_DIR / "phase3" / "event_study_aggregates.parquet"
            if p3.exists():
                agg3 = pd.read_parquet(p3)
                counts["phase3_by_type"] = agg3[agg3["table"] == "stock_by_type"]
            with session_scope() as s:
                from sqlalchemy import func, select

                from app.models import Story
                cov = dict(s.execute(select(Story.coverage, func.count()).group_by(Story.coverage)).all())
            write_phase6_report(tables, counts, cov)
        else:
            write_report(args.run, tables, counts)
        from app.services.studies import compute_sue_buckets

        sue = compute_sue_buckets(args.run)
        c.extra.update(sue_rows=len(sue))
        c.processed = rep.stock_rows + rep.sector_rows
        c.extra.update(run=args.run, pairs=rep.pairs, stock_rows=rep.stock_rows, sector_rows=rep.sector_rows,
                       confounded=rep.confounded, **{f"excluded_{k}": v for k, v in rep.excluded.items()})
    return 0


# -- Phase 4: LLM jobs -------------------------------------------------------------
def cmd_teacher_label(args: argparse.Namespace) -> int:
    from pipeline.teacher import label_events, label_sentiment

    fn = {"events": label_events, "sentiment": label_sentiment}[args.task]
    with job_run(f"teacher-label-{args.task}") as c:
        tc = fn(args.limit)
        c.processed, c.failed = tc.labelled, tc.failed_batches
        c.extra.update(requested=tc.requested, batches=tc.batches, stopped_on_budget=tc.stopped_on_budget,
                       **{f"label_{k}": v for k, v in tc.labels.items()})
    return 0


def cmd_extract_fields(args: argparse.Namespace) -> int:
    from pipeline.fields_job import run_field_extraction

    with job_run("extract-fields") as c:
        if args.rules:
            from pipeline.fields_job import run_rule_fields

            fc = run_rule_fields()
            c.processed = fc.extracted
            c.extra.update(attempted=fc.attempted, **{f"type_{k}": v for k, v in fc.by_type.items()})
            return 0
        ids = None
        if args.gold:
            import json as _json

            from pipeline.gold import QUEUE_DIR
            ids = [int(_json.loads(x)['item_id'].split(':')[1]) for x in
                   (QUEUE_DIR / 'events.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]
        fc = run_field_extraction(args.limit, types=args.types, document_ids=ids)
        c.processed = fc.extracted
        c.extra.update(attempted=fc.attempted, needs_review=fc.needs_review, dropped_values=fc.dropped_values,
                       stopped_on_budget=fc.stopped_on_budget)
    return 0


def cmd_build_gold_queue(args: argparse.Namespace) -> int:
    from pipeline import gold_extra as gx
    from pipeline.gold import build_events_queue, build_sentiment_queue

    builders = {"events": (build_events_queue, 300), "sentiment": (build_sentiment_queue, 300),
                "entities": (gx.build_entities_queue, 200), "sector": (gx.build_sector_queue, 100),
                "fusion": (gx.build_fusion_queue, 200), "relevance": (gx.build_relevance_queue, 100),
                "search": (lambda _n: gx.build_search_queue(), 0)}
    tasks = list(builders) if args.task == "all" else [args.task]
    if args.fill_prelabels:
        from pipeline.gold import fill_prelabels

        for task in [t for t in tasks if t in ("events", "sentiment")]:
            with job_run(f"fill-prelabels-{task}") as c:
                rep = fill_prelabels(task)
                c.processed = rep.prelabelled
        return 0
    for task in tasks:
        fn, default_n = builders[task]
        with job_run(f"build-gold-queue-{task}") as c:
            rep = fn(args.n or default_n)
            c.processed = rep.items
            c.extra.update(prelabelled=rep.prelabelled, path=str(rep.path))
    return 0


def cmd_export_training_data(args: argparse.Namespace) -> int:
    from pipeline.export import export_events, export_gold_dev, export_sentiment

    with job_run("export-training-data") as c:
        if args.task in ("events", "all"):
            m = export_events(args.cap)
            c.extra.update(events_rows=m["rows"], events_excluded_gold=m["excluded_gold"])
            export_gold_dev("events")
        if args.task in ("sentiment", "all"):
            m = export_sentiment()
            c.extra.update(sentiment_rows=m["rows"], sentiment_excluded_gold=m["excluded_gold"])
            export_gold_dev("sentiment")
    return 0


# -- Phase 6: media + regulators -------------------------------------------------------
def _media_job(name: str, fn, *a) -> int:
    with job_run(name) as c:
        mc = fn(*a)
        c.fetched, c.processed, c.failed = mc.fetched_items, mc.new_docs, mc.failed
        c.extra.update(**{f"new_{k}": v for k, v in mc.by_source.items()})
    return 0


def cmd_poll_feeds(_args: argparse.Namespace) -> int:
    from pipeline.media_jobs import poll_feeds

    return _media_job("poll-feeds", poll_feeds)


def cmd_poll_google_news(args: argparse.Namespace) -> int:
    from pipeline.media_jobs import poll_google_news

    return _media_job("poll-google-news", poll_google_news, args.symbols)


def cmd_backfill_gdelt(args: argparse.Namespace) -> int:
    from pipeline.media_jobs import backfill_gdelt

    s = get_settings()
    return _media_job("backfill-gdelt", backfill_gdelt, args.start or s.backfill_start, args.end or s.end_date)


def cmd_backfill_sebi(args: argparse.Namespace) -> int:
    from pipeline.media_jobs import backfill_sebi

    return _media_job("backfill-sebi", backfill_sebi, args.start or get_settings().backfill_start)


def cmd_backfill_earnings(args: argparse.Namespace) -> int:
    from pipeline.earnings import backfill_earnings, compute_all_sue

    with job_run("backfill-earnings") as c:
        ec = backfill_earnings(args.symbols, args.limit)
        sue = compute_all_sue()
        from app.config import is_seed_install
        from app.services.studies import available_run, compute_sue_buckets

        for run in ("phase3", "phase6"):          # new SUE quarters change the event-study SUE split
            if available_run(run) == run and not is_seed_install():
                compute_sue_buckets(run)
        c.fetched, c.processed, c.failed = ec.xbrl_fetched, ec.quarters, ec.failed
        c.extra.update(companies=ec.companies, not_quarterly=ec.not_quarterly, unit_mismatch=ec.unit_mismatch,
                       **{f"sue_{k}": v for k, v in sue.items()})
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    from pipeline.evaluate import run

    for task in (GOLD_TASKS if args.task == "all" else [args.task]):
        with job_run(f"evaluate-{task}") as c:
            res = run(task)
            c.processed = res.get("n", res.get("n_docs", 0)) or 0
        print(json.dumps({k: v for k, v in res.items() if k not in ("per_class",)}, indent=1, default=str)[:4000])
    return 0


def cmd_tag_sectors(args: argparse.Namespace) -> int:
    from pipeline.sector_job import run

    with job_run("tag-sectors") as c:
        sc = run()
        c.processed, c.failed = sc.documents, sc.failed_batches
        c.extra.update(candidates=sc.candidates, tags=sc.tags, stopped_on_budget=sc.stopped_on_budget,
                       stories_refreshed=sc.stories_refreshed)
    return 0


def cmd_fuse_stories(args: argparse.Namespace) -> int:
    from pipeline.nlp.stories import build_stories, fuse_incremental

    if not args.full:
        with job_run("fuse-stories") as c:
            touched = fuse_incremental(lookback=dt.timedelta(days=args.days), threshold=args.threshold)
            c.processed = len(touched)
            c.extra.update(mode="incremental", lookback_days=args.days)
        return 0
    if _refuse_if_stories_exist(args.force, "fuse-stories --full"):
        return 2
    with job_run("fuse-stories") as c:
        rep = build_stories(args.threshold)
        c.processed = rep.stories
        c.extra.update(documents=rep.documents, embedded=rep.embedded, multi_doc=rep.multi_doc,
                       **{f"coverage_{k}": v for k, v in rep.coverage.items()})
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    from pipeline.analyze import analyze, reset_analysis

    with job_run("analyze") as c:
        if args.reset:
            c.extra.update(reset=reset_analysis(args.groups))
        ac = analyze(limit=args.limit, groups=args.groups, llm_budget=args.llm_budget)
        c.processed = ac.documents
        c.extra.update(mentions=ac.mentions, unlisted=ac.unlisted, ambiguous=ac.ambiguous,
                       llm_resolved=ac.llm_resolved, sectors=ac.sectors, sentiments=ac.sentiments,
                       media_typed=ac.media_typed, llm_calls=ac.llm_calls, llm_budget_hit=ac.llm_budget_hit,
                       **{f"docs_{k}": v for k, v in ac.by_group.items()})
    return 0


def cmd_train_impact(args: argparse.Namespace) -> int:
    from pipeline.impact.model import train_and_evaluate

    with job_run("train-impact") as c:
        res = train_and_evaluate(args.run)
        c.processed = int(sum(res.get("n", {}).values()))
    print(json.dumps(res, indent=1, default=str)[:6000])
    return 0


def cmd_build_search_index(args: argparse.Namespace) -> int:
    from pipeline.search import embed_documents, index_documents

    with job_run("build-search-index") as c:
        c.processed = index_documents()
        if not args.skip_embeddings:
            c.extra.update(embedded=embed_documents())
    return 0


def cmd_run_alerts(args: argparse.Namespace) -> int:
    from pipeline.live import engine

    since = dt.datetime.combine(args.since, dt.time.min, tzinfo=dt.UTC) if args.since else None
    with job_run("run-alerts") as c:
        ac = engine().run(since=since, replay=args.replay, refresh_scores=args.refresh_scores)
        c.processed = ac.created + ac.updated
        c.extra.update(**{k: v for k, v in vars(ac).items() if isinstance(v, int | float)})
    return 0


def cmd_package_models(args: argparse.Namespace) -> int:
    from pipeline.model_dist import package_models

    print(json.dumps(package_models(Path(args.out)), indent=1))
    return 0


def cmd_fetch_models(args: argparse.Namespace) -> int:
    from pipeline.model_dist import fetch_models

    with job_run("fetch-models") as c:
        res = fetch_models(args.base_url, force=args.force)
        c.processed = sum(1 for v in res.values() if v.startswith("installed"))
        c.extra.update(**res)
    print(json.dumps(res, indent=1))
    return 0


def cmd_update_prices(args: argparse.Namespace) -> int:
    from pipeline.prices.incremental import update_prices

    with job_run("update-prices") as c:
        r = update_prices(fetch=not args.no_fetch)
        c.processed = len(r.new_sessions)
        c.extra.update(last_before=r.last_before, last_after=r.last_after, new_actions=r.new_actions,
                       index_rows_added=r.index_rows_added, **{f"bse_{k}": v for k, v in (r.bse or {}).items()})
    return 0


def cmd_resplit_stories(args: argparse.Namespace) -> int:
    from pipeline.nlp.stories import resplit_stories

    with job_run("resplit-stories") as c:
        r = resplit_stories()
        c.processed = r.split
        c.extra.update(checked=r.checked, new_stories=r.new_stories, detached_docs=r.detached_docs)
    return 0


def cmd_score_impact(args: argparse.Namespace) -> int:
    from pipeline.live import engine

    since = dt.datetime.combine(args.since, dt.time.min, tzinfo=dt.UTC) if args.since else None
    with job_run("score-impact") as c:
        c.processed = engine().score_impact(since=since)
    return 0


def cmd_build_seed(args: argparse.Namespace) -> int:
    from pipeline.seed import build_seed

    with job_run("build-seed") as c:
        counts = build_seed(args.since, args.prices_from)
        c.processed = counts["documents"]
        c.extra.update(**counts)
    print(json.dumps(counts, indent=1))
    return 0


# -- entry point ------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pipeline.cli", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, fn, help_: str, dated: bool = False) -> None:
        sp = sub.add_parser(name, help=help_)
        if dated:
            sp.add_argument("--from", dest="start", type=_date, help="YYYY-MM-DD")
            sp.add_argument("--to", dest="end", type=_date, help="YYYY-MM-DD")
        sp.set_defaults(func=fn)

    add("backfill-securities", cmd_backfill_securities, "EQUITY_L + Nifty 500 -> securities, aliases")
    add("backfill-prices", cmd_backfill_prices, "fetch bhavcopy + delivery + index files", dated=True)
    add("backfill-corp-actions", cmd_backfill_corp_actions, "fetch NSE corporate actions", dated=True)
    add("build-prices", cmd_build_prices, "raw files -> prices_unadj, index_levels, calendar")
    add("adjust-prices", cmd_adjust_prices, "split/bonus adjustment -> prices_adj")
    add("summary", cmd_summary, "print processed-store summary")
    add("backfill-announcements", cmd_backfill_announcements, "NSE announcements, one request per day", dated=True)
    add("poll-announcements", cmd_poll_announcements, "fetch today's NSE announcements (live)")
    add("poll-bse-announcements", cmd_poll_bse, "latest BSE announcements from BSE's official RSS feed (live)")
    add("backfill-bse-prices", cmd_backfill_bse_prices, "unadjusted daily prices for BSE-only companies (BSE bhavcopy)",
        dated=True)
    add("type-events", cmd_type_events, "(re)apply event rules to all filings")
    add("report-announcements", cmd_report_announcements, "counts per year and type, rule coverage")
    sp = sub.add_parser("extract-texts", help="download + extract attachment PDFs that need fields")
    sp.add_argument("--from", dest="start", type=_date)
    sp.add_argument("--to", dest="end", type=_date)
    sp.add_argument("--limit", type=int)
    sp.add_argument("--all-filers", action="store_true", help="not only Nifty 500 filers")
    sp.set_defaults(func=cmd_extract_texts)
    sp = sub.add_parser("build-stories", help="initial backfill only: Phase 3 stories, one per filing "
                                             "(deletes existing stories; refuses unless --force)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_build_stories)
    sp = sub.add_parser("run-study", help="stock + sector event study, aggregates, report")
    sp.add_argument("--run", default="phase3", choices=["phase3", "phase6"])
    sp.set_defaults(func=cmd_run_study)
    sp = sub.add_parser("teacher-label", help="resumable LLM teacher labels (training data only)")
    sp.add_argument("--task", required=True, choices=["events", "sentiment"])
    sp.add_argument("--limit", type=int, default=400)
    sp.set_defaults(func=cmd_teacher_label)
    sp = sub.add_parser("extract-fields", help="LLM field extraction for typed events with text")
    sp.add_argument("--limit", type=int, default=100)
    sp.add_argument("--types", nargs="*")
    sp.add_argument("--gold", action="store_true", help="only events of the gold-set filings (for field accuracy)")
    sp.add_argument("--rules", action="store_true",
                    help="cascade step 1: regex fields (management changes, deals) for every event without fields")
    sp.set_defaults(func=cmd_extract_fields)
    sp = sub.add_parser("build-gold-queue", help="stratified, LLM-prelabelled queue for the labelling tool")
    sp.add_argument("--task", required=True, choices=GOLD_TASKS + ["all"])
    sp.add_argument("--n", type=int, help="items (default: the spec size per task)")
    sp.add_argument("--fill-prelabels", action="store_true",
                    help="only add missing LLM suggestions to the existing events/sentiment queue (keeps items)")
    sp.set_defaults(func=cmd_build_gold_queue)
    add("tag-sectors", cmd_tag_sectors, "LLM sector tags + sector sentiment for regulator and macro media items")
    sp = sub.add_parser("export-training-data", help="JSONL + manifest for the Kaggle/Colab notebooks")
    sp.add_argument("--task", default="all", choices=["events", "sentiment", "all"])
    sp.add_argument("--cap", type=int, default=2500, help="max rows per event label")
    sp.set_defaults(func=cmd_export_training_data)
    add("poll-feeds", cmd_poll_feeds, "media RSS + RBI/PIB RSS + SEBI listing (live)")
    sp = sub.add_parser("poll-google-news", help="Google News RSS for the given (watchlist) symbols")
    sp.add_argument("--symbols", nargs="+", required=True)
    sp.set_defaults(func=cmd_poll_google_news)
    add("backfill-gdelt", cmd_backfill_gdelt, "GDELT DOC 2.0 history of Indian business media", dated=True)
    add("backfill-sebi", cmd_backfill_sebi, "SEBI press-release listing back to --from", dated=True)
    sp = sub.add_parser("analyze", help="entities, media event types, sectors, sentiment (resumable)")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--groups", nargs="*", choices=["filing", "media", "regulator"])
    sp.add_argument("--llm-budget", type=int, default=0, help="max LLM calls this run (0 = rules/models only)")
    sp.add_argument("--reset", action="store_true", help="re-analyse the selected groups")
    sp.set_defaults(func=cmd_analyze)
    sp = sub.add_parser("backfill-earnings", help="quarterly XBRL results + SUE for the Nifty 500 (resumable)")
    sp.add_argument("--symbols", nargs="*")
    sp.add_argument("--limit", type=int)
    sp.set_defaults(func=cmd_backfill_earnings)
    sp = sub.add_parser("evaluate", help="metrics on the human gold TEST split (feeds docs/EVALUATION.md)")
    sp.add_argument("--task", required=True, choices=GOLD_TASKS + ["all"])
    sp.set_defaults(func=cmd_evaluate)
    sp = sub.add_parser("fuse-stories", help="story fusion: attach documents of the last --days to stories "
                                            "(incremental; ids kept). --full rebuilds every story")
    sp.add_argument("--threshold", type=float, help="cosine threshold (default FUSION_THRESHOLD)")
    sp.add_argument("--days", type=float, default=4.0, help="incremental lookback in days (default 4)")
    sp.add_argument("--full", action="store_true", help="initial backfill: delete and rebuild every story")
    sp.add_argument("--force", action="store_true", help="allow --full on a database that already has stories")
    sp.set_defaults(func=cmd_fuse_stories)
    sp = sub.add_parser("train-impact", help="LightGBM large-move model + isotonic calibration, time split")
    sp.add_argument("--run", default="phase6", choices=["phase3", "phase6"])
    sp.set_defaults(func=cmd_train_impact)
    sp = sub.add_parser("build-search-index", help="FTS5 keyword index + bge-small embeddings for /api/search")
    sp.add_argument("--skip-embeddings", action="store_true")
    sp.set_defaults(func=cmd_build_search_index)
    sp = sub.add_parser("run-alerts", help="score stories first seen since --since and create/update alerts")
    sp.add_argument("--since", type=_date)
    sp.add_argument("--replay", action="store_true", help="past stories: no latency, no webhook deliveries")
    sp.add_argument("--refresh-scores", action="store_true",
                    help="re-score existing alerts (direction, confidence, evidence) and keep their wording")
    sp.set_defaults(func=cmd_run_alerts)
    sp = sub.add_parser("package-models", help="zip the trained models and write models/manifest.json (SHA-256)")
    sp.add_argument("--out", default=str(REPO_ROOT / "dist" / "models"))
    sp.set_defaults(func=cmd_package_models)
    sp = sub.add_parser("fetch-models", help="download, verify and unpack missing models (see models/README.md)")
    sp.add_argument("--base-url", required=True, help="where the zips are published, e.g. a GitHub release URL")
    sp.add_argument("--force", action="store_true", help="replace installed models")
    sp.set_defaults(func=cmd_fetch_models)
    sp = sub.add_parser("update-prices", help="append new sessions to the processed price store (NSE, indices, BSE); "
                                             "no raw archive needed")
    sp.add_argument("--no-fetch", action="store_true", help="use raw files already on disk")
    sp.set_defaults(func=cmd_update_prices)
    sp = sub.add_parser("resplit-stories", help="re-check multi-document stories against the current fusion rules "
                                               "and split those that no longer hold together (keeps story ids)")
    sp.set_defaults(func=cmd_resplit_stories)
    sp = sub.add_parser("score-impact", help="calibrated P(large move) for every direct story-company pair (news feed)")
    sp.add_argument("--since", type=_date, help="stories first seen from (default: all not yet scored)")
    sp.set_defaults(func=cmd_score_impact)
    sp = sub.add_parser("build-seed", help="real-data demo snapshot in data/seed/ for docker compose")
    sp.add_argument("--since", type=_date, default=dt.date(2026, 11, 1), help="documents published from")
    sp.add_argument("--prices-from", type=_date, default=dt.date(2024, 6, 1))
    sp.set_defaults(func=cmd_build_seed)
    return p


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
