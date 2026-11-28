"""Stocks, sectors and prices. Prices come from the Parquet store via DuckDB
(read-only); operational data from SQLite."""
from __future__ import annotations

import datetime as dt
import threading

import duckdb
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import PROCESSED_DIR
from app.deps import not_found
from app.models import EntitySentiment, Event, ReactionReturn, Security, Story, StoryAffected
from app.schemas.api import EventOut, PriceBar, SectorOut, StockProfile
from app.services.core import latest_run, list_events
from app.timeutil import now_utc
from pipeline.study.sector_map import SECTOR_INDEX_CANDIDATES

_lock = threading.Lock()


def _duck() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(database=":memory:")


def _glob(name: str) -> str:
    return (PROCESSED_DIR / name).as_posix() + "/**/*.parquet"


def prices(symbol: str, date_from: dt.date | None, date_to: dt.date | None) -> list[PriceBar]:
    if not (PROCESSED_DIR / "prices_adj").exists():
        return []
    where, params = ["symbol = ?"], [symbol]
    if date_from:
        where.append("date >= ?")
        params.append(date_from)
    if date_to:
        where.append("date <= ?")
        params.append(date_to)
    sql = (f"SELECT CAST(date AS DATE) AS date, open, high, low, close, volume, deliv_per FROM read_parquet('{_glob('prices_adj')}', "
           f"hive_partitioning=true) WHERE {' AND '.join(where)} ORDER BY date")
    with _lock:
        df = _duck().execute(sql, params).df()
    if df.empty and (PROCESSED_DIR / "prices_bse").exists():
        # BSE-only companies: unadjusted BSE bhavcopy prices (the stock page says so)
        sql = (f"SELECT CAST(date AS DATE) AS date, open, high, low, close, volume, NULL AS deliv_per "
               f"FROM read_parquet('{_glob('prices_bse')}', hive_partitioning=true) WHERE {' AND '.join(where)} "
               "ORDER BY date")
        with _lock:
            df = _duck().execute(sql, params).df()
    df = df.astype(object).where(pd.notna(df), None)
    return [PriceBar(**r) for r in df.to_dict("records")]


def index_series(index_name: str, date_from: dt.date | None) -> list[dict]:
    if not (PROCESSED_DIR / "index_levels").exists():
        return []
    sql = (f"SELECT CAST(date AS DATE) AS date, close FROM read_parquet('{_glob('index_levels')}', hive_partitioning=true) "
           "WHERE index_name = ? AND (? IS NULL OR date >= ?) ORDER BY date")
    with _lock:
        df = _duck().execute(sql, [index_name, date_from, date_from]).df()
    return [{"date": r.date, "close": float(r.close)} for r in df.itertuples()]


def stock_profile(s: Session, symbol: str) -> StockProfile:
    sec = s.scalar(select(Security).where(Security.symbol == symbol))
    if sec is None:
        raise not_found("stock")
    last = prices(symbol, dt.date.today() - dt.timedelta(days=15), None)
    events, _ = list_events(s, symbol=symbol, exclude_routine=True, limit=20)
    since = now_utc() - dt.timedelta(days=180)
    trend_rows = s.execute(
        select(func.date(Event.event_time), func.avg(EntitySentiment.score), func.count())
        .join(Event, (Event.document_id == EntitySentiment.document_id) & (Event.symbol == EntitySentiment.symbol))
        .where(EntitySentiment.symbol == symbol, Event.event_time >= since)
        .group_by(func.date(Event.event_time)).order_by(func.date(Event.event_time))).all()
    trend = [{"date": d, "mean_score": round(float(m), 4), "n": n} for d, m, n in trend_rows]
    run = latest_run(s)
    rx = s.execute(select(ReactionReturn.event_type, func.count(), func.avg(ReactionReturn.car_0_1),
                          func.avg(ReactionReturn.car_0_5))
                   .where(ReactionReturn.symbol == symbol, ReactionReturn.scope == "stock",
                          ReactionReturn.link_kind == "direct", ReactionReturn.confounded.is_(False),
                          ReactionReturn.run_label == run)
                   .group_by(ReactionReturn.event_type)).all()
    reaction = [{"event_type": et, "n": n, "mean_car_0_1": c1, "mean_car_0_5": c5, "run": run}
                for et, n, c1, c5 in rx]
    return StockProfile(symbol=sec.symbol, name=sec.name, isin=sec.isin, bse_code=sec.bse_code, industry=sec.industry,
                        in_nifty500=sec.in_nifty500, exchanges=sec.exchanges,
                        last_close=last[-1].close if last else None, last_date=last[-1].date if last else None,
                        latest_events=events, sentiment_trend=trend, reaction_by_type=reaction)


def sectors(s: Session) -> list[SectorOut]:
    rows = s.execute(select(Security.industry, func.count()).where(Security.industry.is_not(None),
                                                                   Security.in_nifty500.is_(True))
                     .group_by(Security.industry)).all()
    since = now_utc() - dt.timedelta(days=30)
    # stories touching the sector: sector-level stories, plus stories that name a company of the sector
    by_sector: dict[str, set[int]] = {}
    for sec, sid in s.execute(select(StoryAffected.sector, StoryAffected.story_id)
                              .join(Story, Story.id == StoryAffected.story_id)
                              .where(StoryAffected.sector.is_not(None), Story.first_seen_at >= since)):
        by_sector.setdefault(sec, set()).add(sid)
    for ind, sid in s.execute(select(Security.industry, StoryAffected.story_id)
                              .join(Story, Story.id == StoryAffected.story_id)
                              .join(Security, Security.symbol == StoryAffected.symbol)
                              .where(StoryAffected.link_kind == "direct", Story.first_seen_at >= since,
                                     Security.industry.is_not(None))):
        by_sector.setdefault(ind, set()).add(sid)
    counts = {k: len(v) for k, v in by_sector.items()}
    out = [SectorOut(sector=ind, companies=n, benchmark=(SECTOR_INDEX_CANDIDATES.get(ind) or [f"EW:{ind}"])[0],
                     stories_30d=counts.get(ind, 0)) for ind, n in rows]
    return sorted(out, key=lambda x: -x.companies)


def sector_events(s: Session, sector: str, limit: int, offset: int,
                  event_type: str | None = None) -> tuple[list[EventOut], int]:
    return list_events(s, sector=sector, event_type=event_type, exclude_routine=True, limit=limit, offset=offset)
