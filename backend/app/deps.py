"""Shared FastAPI dependencies: DB session, API key, pagination."""
from __future__ import annotations

import hmac
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Header, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope


class ApiError(Exception):
    """Raised by services; turned into {"error": {"code", "message"}} by main.py."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


def get_db() -> Iterator[Session]:
    """One session per request, committed on exit. Routes use Depends(get_db, scope="function") so the
    commit happens BEFORE the response is sent: a client that re-reads right after a write (the dashboard
    does) sees it, and background tasks started by the route read committed data."""
    with session_scope() as s:
        yield s


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    """One key per client app (spec 6.11). Constant-time compare."""
    expected = get_settings().api_key
    if not x_api_key or not hmac.compare_digest(x_api_key.encode(), expected.encode()):
        raise ApiError(401, "unauthorized", "missing or invalid X-API-Key")


@dataclass
class PageParams:
    limit: int
    offset: int


def page_params(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)) -> PageParams:
    return PageParams(limit, offset)


def user_id_param(user_id: str = Query(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.@-]+$")) -> str:
    return user_id
