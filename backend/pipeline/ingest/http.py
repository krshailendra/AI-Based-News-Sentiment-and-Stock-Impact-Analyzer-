"""Polite HTTP session shared by all source fetchers (guideline 16).

One session: browser-like headers, NSE cookie warm-up, 1-2 s spacing,
exponential backoff on 401/403/429/5xx, and every raw response cached under
data/raw/ so nothing downloads twice.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from app.config import RAW_DIR, get_settings

log = logging.getLogger("ingest.http")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_BASE_HEADERS = {
    "User-Agent": _UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    # gzip/deflate only: NSE serves brotli if we advertise 'br' and httpx needs the
    # brotli package to decode it. We keep decoding predictable here.
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
}
_NSE_HOME = "https://www.nseindia.com/"


class RequestFailedError(RuntimeError):
    """A polite request exhausted its retries."""


class PoliteClient:
    def __init__(self, *, warm_nse: bool = False, warm_url: str | None = None) -> None:
        s = get_settings()
        self._min_delay = s.http_min_delay_seconds
        self._max_retries = s.http_max_retries
        self._client = httpx.Client(
            headers=_BASE_HEADERS,
            timeout=s.http_timeout_seconds,
            follow_redirects=True,
        )
        self._last_request_at = 0.0
        self._nse_warmed = False
        if warm_nse:
            self.warm_nse()
        if warm_url:
            self.warm(warm_url)

    # -- lifecycle -------------------------------------------------------
    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- internals -------------------------------------------------------
    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._min_delay:
            time.sleep(self._min_delay - elapsed)

    def warm(self, url: str) -> bool:
        """Load a site's homepage so the session receives its access cookies
        (NSE and BSE both refuse cookie-less clients)."""
        try:
            self._throttle()
            r = self._client.get(url)
            self._last_request_at = time.monotonic()
            log.debug("warm-up %s %s cookies=%s", url, r.status_code, list(self._client.cookies.keys()))
            return r.status_code == 200
        except httpx.HTTPError as exc:
            log.warning("warm-up %s failed: %s", url, exc)
            return False

    def warm_nse(self) -> None:
        self._nse_warmed = self.warm(_NSE_HOME)

    # -- fetch -----------------------------------------------------------
    def fetch(
        self,
        url: str,
        *,
        referer: str | None = None,
        accept: str | None = None,
        is_nse: bool = False,
        allow_status: tuple[int, ...] = (),
    ) -> httpx.Response:
        """GET with throttle + backoff. Returns the response on 200 (or an
        allowed status). Raises RequestFailedError after exhausting retries."""
        if is_nse and not self._nse_warmed:
            self.warm_nse()
        headers: dict[str, str] = {}
        if referer:
            headers["Referer"] = referer
        if accept:
            headers["Accept"] = accept

        last_detail = "no attempt"
        for attempt in range(self._max_retries):
            self._throttle()
            try:
                resp = self._client.get(url, headers=headers)
                self._last_request_at = time.monotonic()
            except httpx.HTTPError as exc:
                last_detail = f"{type(exc).__name__}: {exc}"
                self._backoff(attempt)
                continue

            if resp.status_code == 200 or resp.status_code in allow_status:
                return resp
            last_detail = f"HTTP {resp.status_code}"
            if resp.status_code in (401, 403) and is_nse:
                self.warm_nse()  # refresh cookies once
            if resp.status_code not in (401, 403, 429, 500, 502, 503, 504):
                break  # not a retryable status
            self._backoff(attempt)

        raise RequestFailedError(f"{url} failed: {last_detail}")

    def post(self, url: str, *, data: dict[str, str], referer: str | None = None) -> httpx.Response:
        """Form POST with the same throttle and back-off (SEBI's listing is a POST)."""
        headers = {"X-Requested-With": "XMLHttpRequest"}
        if referer:
            headers["Referer"] = referer
        last_detail = "no attempt"
        for attempt in range(self._max_retries):
            self._throttle()
            try:
                resp = self._client.post(url, data=data, headers=headers)
                self._last_request_at = time.monotonic()
            except httpx.HTTPError as exc:
                last_detail = f"{type(exc).__name__}: {exc}"
                self._backoff(attempt)
                continue
            if resp.status_code == 200:
                return resp
            last_detail = f"HTTP {resp.status_code}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
            self._backoff(attempt)
        raise RequestFailedError(f"POST {url} failed: {last_detail}")

    def _backoff(self, attempt: int) -> None:
        time.sleep(self._min_delay * (2 ** attempt))

    # -- cached fetch ----------------------------------------------------
    def fetch_to_cache(
        self,
        url: str,
        cache_path: Path,
        *,
        referer: str | None = None,
        accept: str | None = None,
        is_nse: bool = False,
        allow_status: tuple[int, ...] = (),
        min_bytes: int = 1,
        validate: Callable[[bytes], bool] | None = None,
    ) -> tuple[Path | None, bool]:
        """Return (path, from_cache). If the file is already cached, no request
        is made. A non-200 allowed status (e.g. a 404 holiday), a too-small body,
        or a body failing `validate` (e.g. an HTML error page served with 200)
        returns (None, False) and writes nothing."""
        if cache_path.exists() and cache_path.stat().st_size >= min_bytes:
            return cache_path, True
        resp = self.fetch(url, referer=referer, accept=accept, is_nse=is_nse, allow_status=allow_status)
        if resp.status_code != 200:
            return None, False
        if len(resp.content) < min_bytes:
            return None, False
        if validate is not None and not validate(resp.content):
            log.warning("rejected non-data body from %s (%d bytes)", url, len(resp.content))
            return None, False
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(resp.content)
        return cache_path, False


def is_zip(body: bytes) -> bool:
    return body[:2] == b"PK"


def is_csv(body: bytes) -> bool:
    head = body[:500].lstrip()
    return not head.startswith(b"<") and b"," in head


def is_json(body: bytes) -> bool:
    return body.lstrip()[:1] in (b"[", b"{")


def raw_path(source: str, filename: str, when: dt.date | None = None) -> Path:
    """data/raw/<source>/<yyyy>/<mm>/<filename> (date-partitioned when given)."""
    base = RAW_DIR / source
    if when is not None:
        base = base / f"{when:%Y}" / f"{when:%m}"
    return base / filename
