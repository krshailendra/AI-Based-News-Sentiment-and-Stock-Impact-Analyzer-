"""Signed webhook delivery (spec 6.9): POST JSON with an HMAC-SHA256 signature,
retries with back-off.

Headers: X-Webhook-Id, X-Timestamp (unix seconds), X-Signature-256:
"sha256=" + hex(HMAC_SHA256(secret, f"{timestamp}.{body}")). Receivers recompute
it with the secret they were shown at registration and reject stale timestamps.
The secret is never stored: it is HMAC(WEBHOOK_MASTER_KEY, f"{id}:{nonce}").
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.models import Webhook, WebhookDelivery
from app.timeutil import now_utc

log = logging.getLogger("alerts.webhook")

RETRY_DELAYS = [dt.timedelta(minutes=1), dt.timedelta(minutes=5), dt.timedelta(minutes=30), dt.timedelta(hours=2)]
TIMEOUT = 10.0


def derive_secret(webhook_id: int, nonce: str, master: str | None = None) -> str:
    key = (master or get_settings().webhook_master_key).encode("utf-8")
    return hmac.new(key, f"{webhook_id}:{nonce}".encode(), hashlib.sha256).hexdigest()


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def new_nonce() -> str:
    return secrets.token_hex(16)


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


def verify(secret: str, timestamp: int, body: bytes, signature: str, max_age: int = 300) -> bool:
    """What a receiver does (also used in tests)."""
    if abs(int(time.time()) - int(timestamp)) > max_age:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


def _host_addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]


def url_problem(url: str, resolve: bool) -> str | None:
    """Why a webhook URL must not be called, or None. Blocks requests to the server's own network
    (SSRF): loopback, private, link-local, reserved addresses and local names. HTTPS is required
    unless WEBHOOK_ALLOW_INSECURE is set (local testing). With resolve=False an unresolvable public
    hostname is accepted at registration; every delivery re-resolves it (DNS rebinding)."""
    from app.config import get_settings

    allow = get_settings().webhook_allow_insecure
    u = urlsplit(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        return "url must be an http(s) URL with a host"
    if u.scheme != "https" and not allow:
        return "url must use https"
    if allow:
        return None
    host = u.hostname.lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        return "url points to a local host"
    try:
        addrs = _host_addresses(host)
    except OSError:
        return None if not resolve else "host does not resolve"
    for a in addrs:
        if not a.is_global:
            return "url resolves to a private, loopback or reserved address"
    return None


def _post(hook: Webhook, payload: dict) -> tuple[int | None, str | None]:
    problem = url_problem(hook.url, resolve=True)
    if problem:
        return None, f"blocked: {problem}"
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    ts = int(time.time())
    secret = derive_secret(hook.id, hook.secret_nonce)
    headers = {"Content-Type": "application/json", "X-Webhook-Id": str(hook.id), "X-Timestamp": str(ts),
               "X-Signature-256": sign(secret, ts, body), "User-Agent": "news-impact-analyzer-webhook/1"}
    try:
        r = httpx.post(hook.url, content=body, headers=headers, timeout=TIMEOUT, follow_redirects=False)
        return r.status_code, None if r.status_code < 300 else r.text[:300]
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}"[:300]


def deliver_pending(payload_for) -> dict:  # noqa: ANN001 - callable(alert_id) -> dict
    """Send due deliveries. `payload_for(delivery)` builds the JSON body."""
    sent = failed = retried = 0
    now = now_utc()
    with session_scope() as s:
        due = s.scalars(select(WebhookDelivery).where(WebhookDelivery.status == "pending",
                                                      (WebhookDelivery.next_attempt_at.is_(None))
                                                      | (WebhookDelivery.next_attempt_at <= now))).all()
        for d in due:
            hook = s.get(Webhook, d.webhook_id)
            if hook is None or not hook.active:
                d.status, d.last_error = "failed", "webhook inactive or deleted"
                failed += 1
                continue
            code, err = _post(hook, payload_for(d))
            d.attempts += 1
            d.last_status_code, d.last_error = code, err
            if code is not None and 200 <= code < 300:
                d.status, d.delivered_at = "delivered", now_utc()
                sent += 1
            elif d.attempts > len(RETRY_DELAYS):
                d.status = "failed"
                failed += 1
            else:
                d.next_attempt_at = now_utc() + RETRY_DELAYS[d.attempts - 1]
                retried += 1
    return {"delivered": sent, "failed": failed, "retry_scheduled": retried}
