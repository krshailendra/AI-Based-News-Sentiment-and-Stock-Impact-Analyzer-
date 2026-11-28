"""Read endpoints: health, alerts, events, stories, stocks, sectors, search,
studies, evaluation (spec 6.11)."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.deps import PageParams, get_db, page_params
from app.enums import EventType
from app.schemas.api import (
    AlertDetail,
    AlertOut,
    EventDetail,
    EventOut,
    FeedItem,
    Health,
    MarketOverview,
    Page,
    PriceBar,
    SearchHit,
    SectorOut,
    StockProfile,
    StoryDetail,
)
from app.services import core, health, market, pulse, studies
from app.services import search as search_svc
from pipeline.search import Filters

router = APIRouter()
Sentiment = Literal["positive", "negative", "neutral"]
Coverage = Literal["filing_only", "media_only", "both_filing_first", "both_media_first"]


@router.get("/health", response_model=Health, tags=["health"])
def get_health(db: Session = Depends(get_db, scope="function")) -> Health:
    return health.health(db)


@router.get("/alerts", response_model=Page[AlertOut], tags=["alerts"])
def list_alerts(symbol: str | None = Query(None, max_length=32), sector: str | None = Query(None, max_length=128),
                min_confidence: float | None = Query(None, ge=0, le=1),
                min_relevance: float | None = Query(None, ge=0, le=1),
                link_kind: Literal["direct", "sector_exposed", "sector"] | None = None,
                since: dt.datetime | None = None,
                user_id: str | None = Query(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.@-]+$",
                                            description="only the alerts this user's watchlists asked for"),
                p: PageParams = Depends(page_params), db: Session = Depends(get_db, scope="function")) -> Page[AlertOut]:
    items, total = core.list_alerts(db, symbol=symbol.upper() if symbol else None, sector=sector,
                                    min_confidence=min_confidence, min_relevance=min_relevance, since=since,
                                    link_kind=link_kind, user_id=user_id, limit=p.limit, offset=p.offset)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/alerts/{alert_id}", response_model=AlertDetail, tags=["alerts"])
def get_alert(alert_id: int, db: Session = Depends(get_db, scope="function")) -> AlertDetail:
    return core.alert_detail(db, alert_id)


@router.get("/events/{event_id}", response_model=EventDetail, tags=["events"])
def get_event(event_id: int, db: Session = Depends(get_db, scope="function")) -> EventDetail:
    return core.event_detail(db, event_id)


@router.get("/stories/{story_id}", response_model=StoryDetail, tags=["stories"])
def get_story(story_id: int, db: Session = Depends(get_db, scope="function")) -> StoryDetail:
    return core.story_detail(db, story_id)


@router.get("/stocks/{symbol}", response_model=StockProfile, tags=["stocks"])
def get_stock(symbol: str, db: Session = Depends(get_db, scope="function")) -> StockProfile:
    return market.stock_profile(db, symbol.upper())


@router.get("/stocks/{symbol}/events", response_model=Page[EventOut], tags=["stocks"])
def stock_events(symbol: str, event_type: EventType | None = None, include_routine: bool = False,
                 date_from: dt.date | None = None, date_to: dt.date | None = None,
                 p: PageParams = Depends(page_params), db: Session = Depends(get_db, scope="function")) -> Page[EventOut]:
    since = dt.datetime.combine(date_from, dt.time.min, tzinfo=dt.UTC) if date_from else None
    until = dt.datetime.combine(date_to + dt.timedelta(days=1), dt.time.min, tzinfo=dt.UTC) if date_to else None
    items, total = core.list_events(db, symbol=symbol.upper(), event_type=event_type.value if event_type else None,
                                    since=since, until=until, exclude_routine=not include_routine,
                                    limit=p.limit, offset=p.offset)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/stocks/{symbol}/prices", response_model=list[PriceBar], tags=["stocks"])
def stock_prices(symbol: str, date_from: dt.date | None = None, date_to: dt.date | None = None) -> list[PriceBar]:
    """Split/bonus/rights-adjusted daily OHLCV with delivery %."""
    return market.prices(symbol.upper(), date_from, date_to)


@router.get("/sectors", response_model=list[SectorOut], tags=["sectors"])
def list_sectors(db: Session = Depends(get_db, scope="function")) -> list[SectorOut]:
    return market.sectors(db)


@router.get("/sectors/{sector}/events", response_model=Page[EventOut], tags=["sectors"])
def sector_events(sector: str, event_type: EventType | None = None, p: PageParams = Depends(page_params),
                  db: Session = Depends(get_db, scope="function")) -> Page[EventOut]:
    items, total = market.sector_events(db, sector, p.limit, p.offset, event_type.value if event_type else None)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/sectors/{sector}/index", tags=["sectors"])
def sector_index(sector: str, date_from: dt.date | None = None) -> dict:
    from pipeline.study.sector_map import SECTOR_INDEX_CANDIDATES

    for name in SECTOR_INDEX_CANDIDATES.get(sector, []):
        series = market.index_series(name, date_from)
        if series:
            return {"sector": sector, "index": name, "series": series}
    return {"sector": sector, "index": None, "series": [],
            "note": "No sectoral index for this industry; the study uses an equal-weighted portfolio."}


@router.get("/search", response_model=Page[SearchHit], tags=["search"])
def search(q: str = Query(..., min_length=2, max_length=200), mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
           symbol: str | None = None, sector: str | None = None, event_type: EventType | None = None,
           sentiment: Sentiment | None = None, source: str | None = Query(None, max_length=32),
           date_from: dt.date | None = None, date_to: dt.date | None = None,
           sort: Literal["recent", "relevance"] = Query("recent", description="recent = newest first among the "
                                                         "matches; relevance = best match first"),
           p: PageParams = Depends(page_params), db: Session = Depends(get_db, scope="function")) -> Page[SearchHit]:
    f = Filters(symbol=symbol.upper() if symbol else None, sector=sector,
                event_type=event_type.value if event_type else None, sentiment=sentiment, source=source,
                date_from=date_from, date_to=date_to)
    items, total = search_svc.search(db, q, mode, f, p.limit, p.offset, sort=sort)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/studies/event-types", tags=["studies"])
def study_event_types(scope: Literal["stock", "sector"] = "stock", coverage: Coverage | None = None,
                      run: Literal["phase3", "phase6"] | None = None) -> dict:
    return studies.event_type_table(run, scope, coverage)


@router.get("/studies/event-types/{event_type}", tags=["studies"])
def study_event_type(event_type: EventType, split: Literal["sentiment", "sue", "coverage", "intraday"] | None = None,
                     run: Literal["phase3", "phase6"] | None = None) -> dict:
    return studies.event_type_detail(run, event_type.value, split)


@router.get("/studies/coverage", tags=["studies"])
def study_coverage(run: Literal["phase3", "phase6"] | None = None) -> dict:
    return studies.coverage_tables(run)


@router.get("/pulse/feed", response_model=Page[FeedItem], tags=["pulse"])
def pulse_feed(q: str | None = Query(None, max_length=200), event_type: EventType | None = None,
               source: Literal["filing", "media", "regulator"] | None = None, sentiment: Sentiment | None = None,
               hours: int | None = Query(None, ge=1, le=24 * 365), symbol: str | None = Query(None, max_length=32),
               sector: str | None = Query(None, max_length=128), sort: Literal["latest", "impact"] = "latest",
               include_untyped: bool = True, p: PageParams = Depends(page_params),
               db: Session = Depends(get_db, scope="function")) -> Page[FeedItem]:
    """News feed: one card per story (not per document), with affected companies, story sentiment,
    calibrated impact probability and end-of-day prices."""
    items, total = pulse.feed(db, text=q, event_type=event_type.value if event_type else None, source=source,
                              sentiment=sentiment, hours=hours, symbol=symbol.upper() if symbol else None,
                              sector=sector, sort=sort, include_untyped=include_untyped,
                              limit=p.limit, offset=p.offset)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/pulse/overview", response_model=MarketOverview, tags=["pulse"])
def pulse_overview(days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db, scope="function")) -> MarketOverview:
    """Market overview for the dashboard: index tape, movers, breadth (end-of-day), and story,
    sentiment, sector and impact aggregates over the last `days`."""
    return pulse.overview(db, days)


@router.get("/evaluation", tags=["evaluation"])
def evaluation() -> dict:
    return studies.evaluation_summary()
