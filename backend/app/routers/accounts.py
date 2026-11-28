"""Watchlists and webhooks (spec 6.11). `user_id` comes from the integrating app."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Response
from sqlalchemy.orm import Session

from app.deps import get_db, user_id_param
from app.schemas.api import (
    DeliveryOut,
    WatchlistIn,
    WatchlistItemIn,
    WatchlistItemOut,
    WatchlistOut,
    WebhookCreated,
    WebhookIn,
    WebhookOut,
)
from app.services import accounts

router = APIRouter()


@router.get("/watchlists", response_model=list[WatchlistOut], tags=["watchlists"])
def list_watchlists(user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> list[WatchlistOut]:
    return accounts.list_watchlists(db, user_id)


@router.post("/watchlists", response_model=WatchlistOut, status_code=201, tags=["watchlists"])
def create_watchlist(body: WatchlistIn, background: BackgroundTasks, user_id: str = Depends(user_id_param),
                     db: Session = Depends(get_db, scope="function")) -> WatchlistOut:
    out = accounts.create_watchlist(db, user_id, body)
    background.add_task(accounts.backfill_alerts, [i.symbol for i in body.items if i.symbol],
                        [i.sector for i in body.items if i.sector])
    return out


@router.delete("/watchlists/{watchlist_id}", status_code=204, tags=["watchlists"])
def delete_watchlist(watchlist_id: int, user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> Response:
    accounts.delete_watchlist(db, user_id, watchlist_id)
    return Response(status_code=204)


@router.get("/watchlists/{watchlist_id}/items", response_model=list[WatchlistItemOut], tags=["watchlists"])
def list_items(watchlist_id: int, user_id: str = Depends(user_id_param),
               db: Session = Depends(get_db, scope="function")) -> list[WatchlistItemOut]:
    return accounts.list_items(db, user_id, watchlist_id)


@router.post("/watchlists/{watchlist_id}/items", response_model=WatchlistItemOut, status_code=201, tags=["watchlists"])
def add_item(watchlist_id: int, body: WatchlistItemIn, background: BackgroundTasks,
             user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> WatchlistItemOut:
    """Adds the item, then (after responding) creates alerts for its stories of the last 30 days."""
    out = accounts.add_item(db, user_id, watchlist_id, body)
    background.add_task(accounts.backfill_alerts, [out.symbol] if out.symbol else [],
                        [out.sector] if out.sector else [])
    return out


@router.delete("/watchlists/{watchlist_id}/items/{item_id}", status_code=204, tags=["watchlists"])
def delete_item(watchlist_id: int, item_id: int, user_id: str = Depends(user_id_param),
                db: Session = Depends(get_db, scope="function")) -> Response:
    accounts.delete_item(db, user_id, watchlist_id, item_id)
    return Response(status_code=204)


@router.get("/webhooks", response_model=list[WebhookOut], tags=["webhooks"])
def list_webhooks(user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> list[WebhookOut]:
    return accounts.list_webhooks(db, user_id)


@router.post("/webhooks", response_model=WebhookCreated, status_code=201, tags=["webhooks"])
def create_webhook(body: WebhookIn, user_id: str = Depends(user_id_param),
                   db: Session = Depends(get_db, scope="function")) -> WebhookCreated:
    """The signing secret is returned once and never stored."""
    return accounts.create_webhook(db, user_id, str(body.url))


@router.delete("/webhooks/{webhook_id}", status_code=204, tags=["webhooks"])
def delete_webhook(webhook_id: int, user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> Response:
    accounts.delete_webhook(db, user_id, webhook_id)
    return Response(status_code=204)


@router.post("/webhooks/{webhook_id}/test", response_model=DeliveryOut, status_code=202, tags=["webhooks"])
def test_webhook(webhook_id: int, user_id: str = Depends(user_id_param), db: Session = Depends(get_db, scope="function")) -> DeliveryOut:
    """Queues a signed test delivery; the worker sends it within 2 minutes."""
    return accounts.test_webhook(db, user_id, webhook_id)


@router.get("/webhooks/{webhook_id}/deliveries", response_model=list[DeliveryOut], tags=["webhooks"])
def list_deliveries(webhook_id: int, user_id: str = Depends(user_id_param),
                    db: Session = Depends(get_db, scope="function")) -> list[DeliveryOut]:
    return accounts.deliveries(db, user_id, webhook_id)
