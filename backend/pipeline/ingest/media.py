"""Media and regulator documents: RSS feeds, Google News RSS (watchlist stocks),
GDELT DOC 2.0 (history), RBI / PIB RSS and the SEBI press-release listing.

Only derived fields, the link and a snippet of at most 300 characters are
stored (non-negotiable 7). Full text is fetched at analysis time and discarded
(pipeline/ingest/fulltext.py).
"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

from sqlalchemy.orm import Session

from app.db import insert_ignore
from app.enums import SOURCE_GROUP, DocStatus, Source, TimePrecision
from app.models import Document
from app.timeutil import IST, now_utc
from pipeline.ingest.http import PoliteClient, RequestFailedError, raw_path

log = logging.getLogger("ingest.media")

SNIPPET_MAX = 300

# Verified 2026-11-27 (docs/DATA_SOURCES.md #12)
RSS_FEEDS: dict[str, str] = {
    "ET Markets": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "Moneycontrol": "https://www.moneycontrol.com/rss/business.xml",
    "Livemint": "https://www.livemint.com/rss/markets",
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
    "BusinessLine": "https://www.thehindubusinessline.com/markets/feeder/default.rss",
}
REGULATOR_FEEDS: dict[str, tuple[Source, str]] = {
    "RBI press releases": (Source.rbi, "https://www.rbi.org.in/pressreleases_rss.xml"),
    "RBI notifications": (Source.rbi, "https://www.rbi.org.in/notifications_rss.xml"),
}
# PIB's RSS (RssMain.aspx, every Lang/Regid variant tried) serves Hindi titles without dates,
# so English PIB releases, and RBI/SEBI history, come from GDELT by domain.
GDELT_REGULATOR_DOMAINS: dict[str, Source] = {"pib.gov.in": Source.pib, "rbi.org.in": Source.rbi,
                                              "sebi.gov.in": Source.sebi}
GOOGLE_NEWS = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"   # unofficial endpoint
GDELT_DOC = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_DOMAINS = ["economictimes.indiatimes.com", "moneycontrol.com", "livemint.com", "business-standard.com",
                 "thehindubusinessline.com", "financialexpress.com", "ndtvprofit.com", "cnbctv18.com"]
SEBI_LISTING = "https://www.sebi.gov.in/sebiweb/ajax/home/getnewslistinfo.jsp"
SEBI_REFERER = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=1&ssid=6&smid=0"

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean_html(text: str | None) -> str:
    """Strip tags and entities from feed text (feed content is untrusted)."""
    if not text:
        return ""
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", html.unescape(text)))).replace("�", " ").strip()


def snippet(text: str) -> str:
    t = clean_html(text)
    return t if len(t) <= SNIPPET_MAX else t[:SNIPPET_MAX - 1].rsplit(" ", 1)[0] + "…"


def url_id(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:40]


@dataclass
class MediaItem:
    source: Source
    source_id: str
    url: str
    title: str
    snippet: str
    published_at: dt.datetime
    time_precision: TimePrecision
    category: str | None      # feed / outlet / regulator listing name


# -- RSS ----------------------------------------------------------------------------------
def _parse_date(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        ts = email.utils.parsedate_to_datetime(value.strip())
    except (TypeError, ValueError):
        ts = None
    if ts is None:
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%d %b %Y %H:%M:%S"):
            try:
                ts = dt.datetime.strptime(value.strip(), fmt)
                break
            except ValueError:
                continue
    if ts is None:
        return None
    if ts.tzinfo is None:            # Indian feeds that omit the zone publish in IST
        ts = ts.replace(tzinfo=IST)
    return ts.astimezone(dt.UTC)


def parse_rss(body: bytes, source: Source, feed: str) -> list[MediaItem]:
    """RSS 2.0 or Atom. Items without a link, title or parseable date are dropped."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        log.warning("feed %s: XML parse error %s", feed, exc)
        return []
    out = []
    atom = "{http://www.w3.org/2005/Atom}"
    items = root.iter("item") if root.find(".//item") is not None else root.iter(f"{atom}entry")
    for it in items:
        def text(tag: str, _it=it) -> str | None:
            node = _it.find(tag)
            if node is None:
                node = _it.find(f"{atom}{tag}")
            return node.text if node is not None and node.text else None

        link = text("link")
        if link is None:
            node = it.find(f"{atom}link")
            link = node.get("href") if node is not None else None
        title = clean_html(text("title"))
        published = _parse_date(text("pubDate") or text("published") or text("updated") or text("date"))
        precision = TimePrecision.exact
        if published is None:          # undated item: first-seen time, flagged approximate
            published, precision = now_utc(), TimePrecision.approximate
        elif published.minute == 0 and published.second == 0:
            # date-only pubDates arrive as a round hour (Google News: 07:00 / 08:00 GMT for 57% of items);
            # the real publish time that day is unknown
            precision = TimePrecision.approximate
        if not link or not title:
            continue
        out.append(MediaItem(source, url_id(link), link.strip(), title, snippet(text("description") or text("summary") or ""),
                             published, precision, feed))
    return out


def store(session: Session, items: list[MediaItem], raw: Path | None) -> int:
    if not items:
        return 0
    fetched = now_utc()
    rows = [{"source": it.source.value, "source_group": SOURCE_GROUP[it.source].value, "source_id": it.source_id,
             "url": it.url, "attachment_url": None, "category": it.category, "title": it.title[:1000],
             "snippet": it.snippet or None, "industry_hint": None, "filer_symbol": None,
             "published_at": it.published_at, "time_precision": it.time_precision.value, "fetched_at": fetched,
             "raw_path": str(raw) if raw else None, "status": DocStatus.new.value} for it in items]
    return len(insert_ignore(session, Document, rows, conflict_cols=["source", "source_id"], returning=Document.id))


def _snapshot(source: str, name: str, body: bytes) -> Path:
    stamp = now_utc()
    path = raw_path(source, f"{re.sub(r'[^a-z0-9]+', '_', name.lower())}_{stamp:%Y%m%dT%H%M%S}.xml", when=stamp.date())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def fetch_feed(client: PoliteClient, source: Source, name: str, url: str) -> tuple[list[MediaItem], Path | None]:
    try:
        resp = client.fetch(url, accept="application/rss+xml, application/xml, text/xml, */*")
    except RequestFailedError as exc:
        log.warning("feed %s failed: %s", name, exc)
        return [], None
    raw = _snapshot(source.value, name, resp.content)
    return parse_rss(resp.content, source, name), raw


# SEBI's own site does not resolve from some networks (DNS timeouts measured 2026-11-27/28). Google News
# indexes SEBI's press releases, circulars and orders; a `site:sebi.gov.in` search returns them with SEBI's
# titles and dates and a link to the original. Used when the direct listing fails.
SEBI_GOOGLE_QUERIES = ["site:sebi.gov.in circular", "site:sebi.gov.in press release", "site:sebi.gov.in order",
                       "site:sebi.gov.in"]
_SEBI_STATIC = re.compile(r"\blog ?in\b|\bwelcome\b|\bhome\b|preamble|how scores works|\bfaq|contact us|about sebi|"
                          r"sitemap|^\s*::|\bportal\b|\bregistration\b|e-?services|investor charter$|^news list|"
                          r"^about us$|\btender\b|^\s*\d+\.\s*clause", re.I)
_SEBI_SUFFIX = re.compile(r"\s+-\s+(?:SEBI|scores\.sebi\.gov\.in|SEBI Investor)\s*$", re.I)


def sebi_from_google(items: list[MediaItem], since: dt.datetime) -> list[MediaItem]:
    """Google News items from sebi.gov.in -> SEBI regulator documents (static site pages dropped)."""
    out = []
    for it in items:
        title = _SEBI_SUFFIX.sub("", it.title).strip()
        if not title or _SEBI_STATIC.search(title) or it.published_at < since:
            continue
        out.append(MediaItem(Source.sebi, it.source_id, it.url, title, it.snippet, it.published_at,
                             it.time_precision, "SEBI (via Google News)"))
    return out


def google_news_query(company: str, symbol: str) -> str:
    return GOOGLE_NEWS.format(q=quote_plus(f'"{company}" OR {symbol} NSE'))


# -- GDELT DOC 2.0 ---------------------------------------------------------------------------
GDELT_MIN_GAP = 60.0         # GDELT says 1 per 5 s; for this IP 429s start at ~1/min (measured 2026-11-27)
GDELT_CAP = 250


class GdeltClient:
    """Separate pacing for GDELT: >= 6 s between calls, 30-60 s back-off on 429."""

    def __init__(self) -> None:
        self._client = PoliteClient()
        self._last = 0.0

    def close(self) -> None:
        self._client.close()

    def articles(self, query: str, start: dt.datetime, end: dt.datetime) -> list[dict] | None:
        params = (f"?query={quote_plus(query)}&mode=ArtList&format=json&maxrecords={GDELT_CAP}&sort=DateDesc"
                  f"&startdatetime={start:%Y%m%d%H%M%S}&enddatetime={end:%Y%m%d%H%M%S}")
        for attempt in range(4):
            wait = GDELT_MIN_GAP - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self._client.fetch(GDELT_DOC + params, allow_status=(429,))
            except RequestFailedError as exc:
                log.warning("gdelt failed %s..%s: %s", start, end, exc)
                return None
            finally:
                self._last = time.monotonic()
            if resp.status_code == 429:
                log.warning("gdelt 429 for %s..%s (attempt %d); backing off", start, end, attempt + 1)
                time.sleep(120 * (attempt + 1))
                continue
            body = resp.content.strip()
            if not body.startswith(b"{"):
                log.warning("gdelt non-JSON for %s..%s: %r", start, end, body[:120])
                return None
            try:
                return json.loads(body).get("articles", [])
            except json.JSONDecodeError:
                return []           # GDELT returns an empty body for empty result sets
        return None


def gdelt_query(domains: list[str] = GDELT_DOMAINS) -> str:
    return "(" + " OR ".join(f"domain:{d}" for d in domains) + ") sourcelang:english"


REGULATOR_QUERY = "(" + " OR ".join(f"domain:{d}" for d in GDELT_REGULATOR_DOMAINS) + ") sourcelang:english"


def parse_gdelt(articles: list[dict]) -> list[MediaItem]:
    """GDELT `seendate` is when GDELT saw the article, an upper bound on the
    publish time, so these items carry time_precision=approximate."""
    out = []
    for a in articles:
        url, title, seen = a.get("url"), clean_html(a.get("title")), a.get("seendate")
        if not url or not title or not seen:
            continue
        try:
            ts = dt.datetime.strptime(seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC)
        except ValueError:
            continue
        domain = (a.get("domain") or "").lower()
        source = next((src for d, src in GDELT_REGULATOR_DOMAINS.items() if domain.endswith(d)), Source.gdelt)
        out.append(MediaItem(source, url_id(url), url, title, "", ts, TimePrecision.approximate, a.get("domain")))
    return out


def gdelt_window(gc: GdeltClient, start: dt.datetime, end: dt.datetime, min_span=dt.timedelta(hours=3),
                 query: str | None = None, tag: str = "media") -> list[dict]:
    """Fetch a window; split it in half while results come back capped at 250,
    so busy news hours are not truncated."""
    cache = raw_path("gdelt", f"gdelt_{tag}_{start:%Y%m%dT%H%M}_{end:%Y%m%dT%H%M}.json", when=start.date())
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    arts = gc.articles(query or gdelt_query(), start, end)
    if arts is None:
        return []
    if len(arts) >= GDELT_CAP and end - start > min_span:
        mid = start + (end - start) / 2
        return (gdelt_window(gc, start, mid, min_span, query, tag)
                + gdelt_window(gc, mid, end, min_span, query, tag))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(arts), encoding="utf-8")
    return arts


# -- SEBI press releases (AJAX listing, HTML fragment) ---------------------------------------
_SEBI_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_SEBI_DATE = re.compile(r"([A-Z][a-z]{2} \d{1,2}, \d{4})")
_SEBI_LINK = re.compile(r"<a[^>]+href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", re.S | re.I)


def parse_sebi_listing(html_text: str) -> list[MediaItem]:
    out = []
    for row in _SEBI_ROW.findall(html_text):
        d, link = _SEBI_DATE.search(row), _SEBI_LINK.search(row)
        if not d or not link:
            continue
        url, title = link.group(1).strip(), clean_html(link.group(2))
        if not title or url.startswith("javascript"):
            continue
        if url.startswith("/"):
            url = "https://www.sebi.gov.in" + url
        day = dt.datetime.strptime(d.group(1), "%b %d, %Y").replace(hour=12, tzinfo=IST).astimezone(dt.UTC)
        # The listing gives a date only, so the time is approximate (noon IST).
        out.append(MediaItem(Source.sebi, url_id(url), url, title, "", day, TimePrecision.approximate, "SEBI press release"))
    return out


def fetch_sebi_page(client: PoliteClient, page: int) -> tuple[list[MediaItem], str]:
    data = {"nextValue": str(page), "next": "n" if page == 1 else "s", "search": "", "fromDate": "", "toDate": "",
            "fromYear": "", "toYear": "", "deptId": "", "sid": "1", "ssid": "6", "smid": "0", "ssidhidden": "6",
            "intmid": "-1", "sText": "Press Releases", "sappldate": "", "ssrdate": ""}
    resp = client.post(SEBI_LISTING, data=data, referer=SEBI_REFERER)
    return parse_sebi_listing(resp.text), resp.text
