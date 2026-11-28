"""Watchlists and webhooks, scoped by the integrating app's user_id (spec 6.11)."""
from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.deps import ApiError, not_found
from app.models import Security, Watchlist, WatchlistItem, Webhook, WebhookDelivery
from app.schemas.api import (
    DeliveryOut,
    WatchlistIn,
    WatchlistItemIn,
    WatchlistItemOut,
    WatchlistOut,
    WebhookCreated,
    WebhookOut,
)
from pipeline.alerts.webhook import derive_secret, new_nonce, secret_hash

log = logging.getLogger("accounts")

MAX_WATCHLISTS = 20
MAX_WEBHOOKS = 5


def _check_item(s: Session, item: WatchlistItemIn) -> WatchlistItemIn:
    if (item.symbol is None) == (item.sector is None):
        raise ApiError(422, "invalid_item", "give exactly one of symbol or sector")
    if item.symbol:
        sym = item.symbol.strip().upper()
        if s.scalar(select(Security.id).where(Security.symbol == sym)) is None:
            raise ApiError(422, "unknown_symbol", f"unknown symbol {sym}")
        return WatchlistItemIn(symbol=sym)
    sec = item.sector.strip()
    if s.scalar(select(Security.id).where(Security.industry == sec).limit(1)) is None:
        raise ApiError(422, "unknown_sector", f"unknown sector {sec}")
    return WatchlistItemIn(sector=sec)


def _owned(s: Session, user_id: str, watchlist_id: int) -> Watchlist:
    w = s.scalar(select(Watchlist).options(selectinload(Watchlist.items))
                 .where(Watchlist.id == watchlist_id, Watchlist.user_id == user_id))
    if w is None:
        raise not_found("watchlist")
    return w


def list_watchlists(s: Session, user_id: str) -> list[WatchlistOut]:
    rows = s.scalars(select(Watchlist).options(selectinload(Watchlist.items))
                     .where(Watchlist.user_id == user_id).order_by(Watchlist.id)).all()
    return [WatchlistOut.model_validate(w) for w in rows]


def create_watchlist(s: Session, user_id: str, body: WatchlistIn) -> WatchlistOut:
    n = len(s.scalars(select(Watchlist.id).where(Watchlist.user_id == user_id)).all())
    if n >= MAX_WATCHLISTS:
        raise ApiError(409, "limit_reached", f"at most {MAX_WATCHLISTS} watchlists per user")
    w = Watchlist(user_id=user_id, name=body.name.strip(), include_sector_exposure=body.include_sector_exposure,
                  min_relevance=body.min_relevance, min_confidence=body.min_confidence)
    seen = set()
    for it in body.items:
        c = _check_item(s, it)
        key = (c.symbol, c.sector)
        if key not in seen:
            seen.add(key)
            w.items.append(WatchlistItem(symbol=c.symbol, sector=c.sector))
    s.add(w)
    s.flush()
    s.refresh(w)
    out = WatchlistOut.model_validate(w)
    s.commit()        # committed before the alert back-fill (a background task) reads the watchlists
    return out


def delete_watchlist(s: Session, user_id: str, watchlist_id: int) -> None:
    s.delete(_owned(s, user_id, watchlist_id))


def add_item(s: Session, user_id: str, watchlist_id: int, item: WatchlistItemIn) -> WatchlistItemOut:
    w = _owned(s, user_id, watchlist_id)
    c = _check_item(s, item)
    existing = next((i for i in w.items if i.symbol == c.symbol and i.sector == c.sector), None)
    if existing:
        return WatchlistItemOut.model_validate(existing)
    if len(w.items) >= 200:
        raise ApiError(409, "limit_reached", "at most 200 items per watchlist")
    it = WatchlistItem(watchlist_id=w.id, symbol=c.symbol, sector=c.sector)
    s.add(it)
    try:
        s.flush()
    except IntegrityError as exc:
        raise ApiError(409, "duplicate", "item already in watchlist") from exc
    out = WatchlistItemOut.model_validate(it)
    s.commit()        # committed before the alert back-fill (a background task) reads the watchlists
    return out


def list_items(s: Session, user_id: str, watchlist_id: int) -> list[WatchlistItemOut]:
    return [WatchlistItemOut.model_validate(i) for i in _owned(s, user_id, watchlist_id).items]


def delete_item(s: Session, user_id: str, watchlist_id: int, item_id: int) -> None:
    w = _owned(s, user_id, watchlist_id)
    it = next((i for i in w.items if i.id == item_id), None)
    if it is None:
        raise not_found("watchlist item")
    s.delete(it)


# -- webhooks -------------------------------------------------------------------------------------
def list_webhooks(s: Session, user_id: str) -> list[WebhookOut]:
    return [WebhookOut.model_validate(h) for h in
            s.scalars(select(Webhook).where(Webhook.user_id == user_id, Webhook.active.is_(True)).order_by(Webhook.id))]


def create_webhook(s: Session, user_id: str, url: str) -> WebhookCreated:
    from pipeline.alerts.webhook import url_problem

    problem = url_problem(url, resolve=False)
    if problem:
        raise ApiError(422, "invalid_url", problem)
    n = len(s.scalars(select(Webhook.id).where(Webhook.user_id == user_id, Webhook.active.is_(True))).all())
    if n >= MAX_WEBHOOKS:
        raise ApiError(409, "limit_reached", f"at most {MAX_WEBHOOKS} webhooks per user")
    nonce = new_nonce()
    h = Webhook(user_id=user_id, url=url, secret_nonce=nonce, secret_hash="pending", active=True)
    s.add(h)
    s.flush()
    secret = derive_secret(h.id, nonce)
    h.secret_hash = secret_hash(secret)
    s.flush()
    s.refresh(h)
    return WebhookCreated(**WebhookOut.model_validate(h).model_dump(), secret=secret)


def _owned_hook(s: Session, user_id: str, webhook_id: int) -> Webhook:
    h = s.scalar(select(Webhook).where(Webhook.id == webhook_id, Webhook.user_id == user_id, Webhook.active.is_(True)))
    if h is None:
        raise not_found("webhook")
    return h


def delete_webhook(s: Session, user_id: str, webhook_id: int) -> None:
    _owned_hook(s, user_id, webhook_id).active = False      # keep delivery history


def test_webhook(s: Session, user_id: str, webhook_id: int) -> DeliveryOut:
    """Queue a signed test delivery; the worker (or this call) sends it."""
    h = _owned_hook(s, user_id, webhook_id)
    d = WebhookDelivery(webhook_id=h.id, alert_id=None, kind="test", status="pending", attempts=0)
    s.add(d)
    s.flush()
    return DeliveryOut.model_validate(d)


def deliveries(s: Session, user_id: str, webhook_id: int, limit: int = 20) -> list[DeliveryOut]:
    h = _owned_hook(s, user_id, webhook_id)
    rows = s.scalars(select(WebhookDelivery).where(WebhookDelivery.webhook_id == h.id)
                     .order_by(WebhookDelivery.id.desc()).limit(limit)).all()
    return [DeliveryOut.model_validate(d) for d in rows]


# -- alerts for newly watched items ---------------------------------------------------------------
BACKFILL_DAYS = 30
_engine = None
_engine_lock = threading.RLock()     # warm-up thread and back-fills share one engine


def warm_engine():  # noqa: ANN201 - AlertEngine (imported lazily)
    """The alert engine with its market data loaded (once per process)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            from pipeline.alerts.engine import AlertEngine

            eng = AlertEngine(use_llm=False)
            eng._market()              # the slow part: returns and residuals for every stock
            _engine = eng
        return _engine


def backfill_alerts(symbols: list[str], sectors: list[str], days: int = BACKFILL_DAYS) -> int:
    """Run the alert engine over the last `days` of stories that touch newly watched stocks or sectors,
    so a new watchlist shows its recent alerts at once instead of waiting for the next filing. Replay
    mode: no latency figure and no webhook deliveries (nothing was delivered live). Template wording
    (no LLM call). Called after the HTTP response (background task)."""
    from sqlalchemy import or_

    from app.db import session_scope
    from app.models import Security, Story, StoryAffected
    from app.timeutil import now_utc

    if not symbols and not sectors:
        return 0
    from app.config import get_settings

    if get_settings().lite_mode:
        # online snapshot: the alert engine does not fit in its memory. Alerts already in the snapshot
        # still show for any watched stock; new ones are created by the full (Docker) version.
        log.info("lite snapshot: watchlist back-fill skipped")
        return 0
    since = now_utc() - dt.timedelta(days=days)
    with session_scope() as s:
        conds = []
        if symbols:
            conds.append(StoryAffected.symbol.in_(symbols))
        if sectors:
            conds.append(StoryAffected.sector.in_(sectors))
            conds.append(StoryAffected.symbol.in_(select(Security.symbol).where(Security.industry.in_(sectors))))
        ids = sorted(set(s.scalars(select(StoryAffected.story_id).join(Story, Story.id == StoryAffected.story_id)
                                   .where(Story.first_seen_at >= since, or_(*conds)))))
    if not ids:
        return 0
    try:
        with _engine_lock:
            engine = warm_engine()
            created = engine.run(story_ids=ids, replay=True).created
        log.info("watchlist backfill: %d stories, %d alerts created", len(ids), created)
        return created
    except Exception:  # noqa: BLE001 - a failed backfill must not break the watchlist call
        log.exception("watchlist alert backfill failed")
        return 0

