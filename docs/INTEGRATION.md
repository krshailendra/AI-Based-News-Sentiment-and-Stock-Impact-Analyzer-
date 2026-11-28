# Integrating with Arihant Plus

How a client app (for example Arihant Plus) would use this service. The full contract is the OpenAPI schema at `http://<host>:8000/docs` (and `/openapi.json`).

## Auth and identity

- Every request under `/api` needs an `X-API-Key` header: one key per client app, set as `API_KEY` in `.env`. A missing or wrong key returns `401 {"error": {"code": "unauthorized", ...}}`.
- There is no end-user login. The client app owns identity and passes its own `user_id` (1–64 characters from `A-Z a-z 0-9 _ . @ -`) on watchlist and webhook calls. Watchlists and webhooks are scoped to that `user_id`; another user's ids return 404.
- CORS allows only `FRONTEND_ORIGIN`. Server-to-server calls aren't affected by CORS.
- **The bundled dashboard is a demo client.** Its build embeds the API key in the browser JavaScript, so anyone who can load the dashboard can read the key. In production:
  - call the API from the host app's backend (or a proxy that adds the key after the user has logged in), never from a public page;
  - give each client app its own key;
  - put rate limiting in the host's gateway (the service has none of its own).

## Errors and paging

- Errors always have the shape `{"error": {"code": "<machine code>", "message": "<text>"}}`. Codes: `unauthorized`, `not_found`, `validation_error`, `unknown_symbol`, `unknown_sector`, `invalid_item`, `invalid_url`, `limit_reached`, `internal_error`.
- Lists take `limit` (1–100, default 20) and `offset`, and return `{"items": [...], "total": n, "limit": l, "offset": o}`.
- Times are UTC ISO-8601 (`2026-11-27T05:00:00`, no offset means UTC). Show them in IST.
- Returns and CARs are log-return fractions (`0.0104` = +1.04%). Scores are 0–1.

## Endpoints

| Method | Path | Use |
|---|---|---|
| GET | `/api/health` | Job runs (last success per worker job), model status, LLM mode, counts |
| GET | `/api/pulse/feed` | News feed, one card per story: headline, source, event type, affected companies with relevance, story sentiment, calibrated P(large move), end-of-day price and 1-day change. Filters: `q`, `event_type`, `source` (filing / media / regulator), `sentiment`, `hours`, `symbol`, `sector`, `sort` (latest / impact), `include_untyped` |
| GET | `/api/pulse/overview` | Dashboard overview over the last `days`: index tape, Nifty 500 movers and breadth (end-of-day), story counts by source / event type / coverage, sentiment pulse, most-affected stocks, sector heat, highest-impact stories, latest headlines |
| GET | `/api/alerts` | Alert feed. Filters: `symbol`, `sector`, `min_confidence`, `min_relevance`, `link_kind`, `since`, and `user_id`. With `user_id`, only the alerts that user's watchlists asked for are returned, each watchlist with its own relevance and confidence thresholds. Adding a stock or sector to a watchlist back-fills its alerts from the last 30 days within seconds. |
| GET | `/api/alerts/{id}` | Alert with confidence parts, analogs, explanation and the full story |
| GET | `/api/events/{id}` | Event: document, entities, sentiment, fields, returns, analogs, SUE |
| GET | `/api/stories/{id}` | Timeline, coverage, affected stocks and sectors, returns |
| GET | `/api/stocks/{symbol}` | Profile, latest events, sentiment trend, past reaction by event type |
| GET | `/api/stocks/{symbol}/events` | Paginated events (`event_type`, `include_routine`, `date_from`, `date_to`) |
| GET | `/api/stocks/{symbol}/prices` | Adjusted daily OHLCV + delivery % (`date_from`, `date_to`) |
| GET | `/api/sectors`, `/api/sectors/{sector}/events`, `/api/sectors/{sector}/index` | Sector list, events, sectoral index series |
| GET | `/api/search` | `q`, `mode` (keyword / semantic / hybrid) and filters: `symbol`, `sector`, `event_type`, `sentiment`, `source`, `date_from`, `date_to` |
| GET | `/api/studies/event-types` | CAR statistics by event type with n and 95% CI (`scope`, `coverage`) |
| GET | `/api/studies/event-types/{type}` | CAR curve −5..+20 with CI band; `split` = sentiment, sue, coverage or intraday |
| GET | `/api/studies/coverage` | Filings-vs-media comparison tables |
| GET / POST / DELETE | `/api/watchlists`, `/api/watchlists/{id}`, `/api/watchlists/{id}/items[/{item_id}]` | Watchlists of stocks or sectors |
| GET / POST / DELETE | `/api/webhooks`, `/api/webhooks/{id}` | Register an endpoint (secret returned once) |
| POST | `/api/webhooks/{id}/test` | Queue a signed test delivery |
| GET | `/api/webhooks/{id}/deliveries` | Delivery attempts and status |
| GET | `/api/evaluation` | Metrics for the evaluation page |

Example: subscribe a user to two stocks and a sector.

```bash
curl -X POST "http://localhost:8000/api/watchlists?user_id=u123" \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Holdings", "items": [{"symbol": "HDFCBANK"}, {"symbol": "LT"}, {"sector": "Power"}],
       "include_sector_exposure": true, "min_relevance": 0.5, "min_confidence": 0.3}'
```

## Webhooks

Register with `POST /api/webhooks?user_id=u123` and body `{"url": "https://..."}`. The response includes `secret` once. The server keeps only a hash, and derives the secret from `WEBHOOK_MASTER_KEY`.

**Allowed URLs.** The URL must be `https://` and must resolve to a public address.
- Loopback, private, link-local and reserved addresses (including `169.254.169.254`) and `.local` / `.internal` names are refused with `422 invalid_url`.
- Every delivery re-resolves the host before posting and does not follow redirects. This prevents the service from being used to reach its own network.
- For local testing only, `WEBHOOK_ALLOW_INSECURE=1` lifts both rules.

Each delivery is a `POST` with a JSON body and these headers:

- `X-Webhook-Id`: the webhook id
- `X-Timestamp`: unix seconds
- `X-Signature-256`: `sha256=` + hex HMAC-SHA256(secret, `"{timestamp}.{raw body}"`)

Alert payload:

```json
{"type": "alert", "alert_id": 812, "story_id": 104233, "symbol": "LT", "sector": null,
 "link_kind": "direct", "event_type": "order_win", "relevance": 1.0, "confidence": 0.47,
 "direction": "up", "explanation": "...", "analogs": {"n": 30, "enough": true, "median_car_5": 0.009, ...},
 "first_seen_at": "2026-11-27T09:12:40", "documents": 2, "disclaimer": "Not investment advice."}
```

A test delivery has `{"type": "test", ...}`. Verify the signature before trusting the body, and reject timestamps older than 5 minutes:

```python
import hashlib, hmac, time

def verify(secret: str, timestamp: str, raw_body: bytes, signature: str, max_age: int = 300) -> bool:
    if abs(time.time() - int(timestamp)) > max_age:
        return False
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={mac}", signature)
```

Answer with any 2xx within 10 seconds. Anything else is retried after 1 min, 5 min, 30 min and 2 h, then marked `failed`.

Alerts are one per (story, stock). A later document in the same story updates the alert (`status: "updated"`); it doesn't create a new alert or a new delivery.

## Latency and refresh

| What | When (IST) |
|---|---|
| NSE announcements, RSS, RBI, SEBI → analysis → fusion → alerts | every 5 minutes, 08:00–21:59 |
| Google News RSS for watchlist stocks | every 30 minutes, 08:00–21:59 |
| Pending webhook deliveries | every 2 minutes |
| Bhavcopy, delivery, indices, corporate actions → adjusted prices → returns for closed windows → aggregates | 19:30 daily |
| Security master and aliases | Sunday 07:00 |

A filing therefore reaches an alert within one polling cycle (at most about 5 minutes) plus processing time. `latency_seconds` on each live alert records first-seen → alert. CARs for a story appear after its window closes: [0,+1] the next trading day, [0,+5] after five sessions.

## Deployment

- `docker compose up --build` starts `api` (:8000), `worker` and `frontend` (:5173). On first start, an empty data volume is filled from the real-data seed snapshot in `data/seed/`.
- Run one API process and one worker. SQLite has a single writer; for several API replicas, set `DATABASE_URL` to Postgres (untested here).
- Secrets live only in `.env`: `GROQ_API_KEY`, `API_KEY`, `WEBHOOK_MASTER_KEY`. With `LLM_MOCK=1` everything runs offline using canned LLM responses, which are labelled as mock.
- Trained models go in `models/` (see `models/README.md`). Without them the service uses rules and the LLM, and says so in `/api/health`.
