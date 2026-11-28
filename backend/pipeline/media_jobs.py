"""Phase 6 ingestion jobs: live RSS + regulator polling, Google News for
watchlist stocks, GDELT history backfill and SEBI listing backfill."""
from __future__ import annotations

import datetime as dt
import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select

from app.db import session_scope
from app.enums import Source
from app.models import Document, Security
from app.timeutil import now_utc
from pipeline.ingest import media
from pipeline.ingest.http import PoliteClient, RequestFailedError

log = logging.getLogger("media_jobs")

GN_DEDUPE_WINDOW = dt.timedelta(hours=72)
_NORM = re.compile(r"[^a-z0-9 ]+")


def norm_title(title: str) -> str:
    """Headline key for de-duplication (Google News appends ' - Publisher')."""
    t = re.sub(r"\s+-\s+[^-]{2,60}$", "", title.lower())
    return " ".join(_NORM.sub(" ", t).split())


@dataclass
class MediaCounts:
    fetched_items: int = 0
    new_docs: int = 0
    failed: int = 0
    by_source: Counter = field(default_factory=Counter)


SEBI_DIRECT_OK = {"ok": True}       # last result of the direct sebi.gov.in listing (poll_feeds)


def poll_feeds() -> MediaCounts:
    """Every 5 minutes (spec 6.10): media RSS feeds + RBI/PIB RSS + SEBI page 1."""
    mc = MediaCounts()
    with PoliteClient() as client:
        feeds = [(Source.rss, name, url) for name, url in media.RSS_FEEDS.items()]
        feeds += [(src, name, url) for name, (src, url) in media.REGULATOR_FEEDS.items()]
        for source, name, url in feeds:
            items, raw = media.fetch_feed(client, source, name, url)
            if raw is None:
                mc.failed += 1
                continue
            with session_scope() as s:
                new = media.store(s, items, raw)
            mc.fetched_items += len(items)
            mc.new_docs += new
            mc.by_source[source.value] += new
        try:
            items, _ = media.fetch_sebi_page(client, 1)
            with session_scope() as s:
                new = media.store(s, items, None)
            mc.fetched_items += len(items)
            mc.new_docs += new
            mc.by_source[Source.sebi.value] += new
            SEBI_DIRECT_OK["ok"] = True
        except RequestFailedError as exc:
            log.warning("sebi listing failed: %s", exc)
            mc.failed += 1
            SEBI_DIRECT_OK["ok"] = False
    return mc


def poll_sebi_fallback() -> MediaCounts:
    """Every 30 minutes: SEBI items of the last 3 days via Google News (one query)."""
    return poll_sebi_google(now_utc() - dt.timedelta(days=3), ["site:sebi.gov.in"])


def poll_google_news(symbols: list[str]) -> MediaCounts:
    """Every 30 minutes, watchlist stocks only (spec 6.10). Items whose headline
    already arrived from another source in the last 72 h are skipped."""
    mc = MediaCounts()
    if not symbols:
        return mc
    since = now_utc() - GN_DEDUPE_WINDOW
    with session_scope() as s:
        names = dict(s.execute(select(Security.symbol, Security.name).where(Security.symbol.in_(symbols))).all())
        seen = {norm_title(t) for (t,) in s.execute(select(Document.title).where(Document.published_at >= since,
                                                                                  Document.source != Source.nse_announcement.value))}
    with PoliteClient() as client:
        for sym in symbols:
            if sym not in names:
                continue
            items, raw = media.fetch_feed(client, Source.google_news, f"Google News {sym}",
                                          media.google_news_query(names[sym], sym))
            if raw is None:
                mc.failed += 1
                continue
            fresh = [it for it in items if norm_title(it.title) not in seen]
            seen.update(norm_title(it.title) for it in fresh)
            with session_scope() as s:
                new = media.store(s, fresh, raw)
            mc.fetched_items += len(items)
            mc.new_docs += new
            mc.by_source[Source.google_news.value] += new
    return mc


def backfill_gdelt(start: dt.date, end: dt.date, hours_per_window: int = 24) -> MediaCounts:
    """History of Indian business media from GDELT DOC 2.0, newest first so the
    most recent (alertable) period is complete first. Cached per window; resumable."""
    mc = MediaCounts()
    gc = media.GdeltClient()
    try:
        day = end
        while day >= start:
            day_items = []
            for h in range(0, 24, hours_per_window):
                w0 = dt.datetime.combine(day, dt.time(h), tzinfo=dt.UTC)
                arts = media.gdelt_window(gc, w0, w0 + dt.timedelta(hours=hours_per_window))
                day_items.extend(media.parse_gdelt(arts))
            d0 = dt.datetime.combine(day, dt.time(0), tzinfo=dt.UTC)
            reg = media.gdelt_window(gc, d0, d0 + dt.timedelta(days=1), query=media.REGULATOR_QUERY, tag="regulator")
            day_items.extend(media.parse_gdelt(reg))
            with session_scope() as s:
                new = media.store(s, day_items, None)
            mc.fetched_items += len(day_items)
            mc.new_docs += new
            for it in day_items:
                mc.by_source[it.source.value] += 0
            mc.by_source["gdelt_and_regulators"] += new
            if day.day == 1:
                log.info("gdelt progress day=%s new=%d total_new=%d", day, new, mc.new_docs)
            day -= dt.timedelta(days=1)
    finally:
        gc.close()
    return mc


def poll_sebi_google(since: dt.datetime, queries: list[str] | None = None) -> MediaCounts:
    """SEBI press releases, circulars and orders through Google News (the fallback when sebi.gov.in
    cannot be reached). Stored as source `sebi`, group regulator, with the link to the original."""
    from urllib.parse import quote_plus

    mc = MediaCounts()
    with PoliteClient() as client:
        for q in queries or media.SEBI_GOOGLE_QUERIES:
            url = media.GOOGLE_NEWS.format(q=quote_plus(q))
            items, raw = media.fetch_feed(client, Source.google_news, f"SEBI {q}", url)
            if raw is None:
                mc.failed += 1
                continue
            sebi = media.sebi_from_google(items, since)
            with session_scope() as s:
                new = media.store(s, sebi, raw)
            mc.fetched_items += len(items)
            mc.new_docs += new
            mc.by_source[Source.sebi.value] += new
    return mc


def backfill_sebi(start: dt.date, max_pages: int = 200) -> MediaCounts:
    """Walk the SEBI press-release listing back to `start` (about 25 per page)."""
    mc = MediaCounts()
    with PoliteClient() as client:
        for page in range(1, max_pages + 1):
            try:
                items, _ = media.fetch_sebi_page(client, page)
            except RequestFailedError as exc:
                log.warning("sebi page %d failed: %s", page, exc)
                mc.failed += 1
                if page == 1:             # site unreachable: use the Google News route instead
                    g = poll_sebi_google(dt.datetime.combine(start, dt.time.min, tzinfo=dt.UTC))
                    mc.new_docs += g.new_docs
                    mc.fetched_items += g.fetched_items
                break
            if not items:
                break
            with session_scope() as s:
                mc.new_docs += media.store(s, items, None)
            mc.fetched_items += len(items)
            if min(i.published_at for i in items).date() < start:
                break
    mc.by_source[Source.sebi.value] = mc.new_docs
    return mc
