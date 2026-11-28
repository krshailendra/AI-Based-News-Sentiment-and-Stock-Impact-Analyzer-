# Project spec: NSE/BSE news and event impact engine

This is the design document the project was built against. Where the code and this spec differ, the reason is recorded in EVALUATION.md or LIMITATIONS.md.

---

## 1. Context

Take-home assignment for an ML role at Arihant Capital. Arihant wants working proofs of concept that could be integrated into their app, Arihant Plus. We picked Project 4.

**Problem statement (verbatim):**

> **Project 4: AI-Based News Sentiment and Stock Impact Analyzer**
> Thousands of financial news articles, earnings announcements and regulatory updates are published regularly. Investors cannot manually track all relevant information or understand which stocks and sectors may be affected.
>
> What students need to develop:
> 1. Build an NLP pipeline to process financial news and corporate announcements.
> 2. Identify mentioned companies, sectors and financial events.
> 3. Classify sentiment as positive, negative or neutral.
> 4. Extract significant events such as earnings surprises, acquisitions and management changes.
> 5. Study historical relationships between news events and stock movements.
> 6. Generate event alerts with relevance and confidence scores.
> 7. Build a searchable market news intelligence dashboard.
>
> Expected deliverable: News sentiment and event-impact analysis engine with stock-wise alerts.

**Data rule from Arihant:** we must use NSE bhavcopy and other datasets NSE and BSE publish on their portals. We may add other free sources if they are relevant.

**Goal:** a submission that covers every item above fully, runs end to end on real data, and holds up when a reviewer checks the claims.

---

## 2. The core idea (what makes this submission different)

Most news-sentiment projects stop at "this headline is positive". This one checks every event against how the market actually reacted, using NSE price data:

- **Exchange filings first, media second.** NSE/BSE corporate announcements are the main event stream: official, timestamped to the second, with years of history. Media news and RBI/SEBI releases add what companies don't file.
- **One story, one event.** A filing and the five articles about it are one story. The study counts stories (per affected company), dated by when the story was first seen, so near-duplicate documents never inflate the sample.
- **The market is the ground truth.** An event study on bhavcopy prices measures the abnormal return, volume and delivery % after each story. Those numbers become the training target for the impact model.
- **Filings vs media, measured.** Every event-study table is split by coverage (filing only, media only, both with filing first, both with media first). This shows whether news the company didn't file moves prices, and whether the market reacts before the official disclosure.
- **Evidence instead of claims.** Each alert shows similar past events and what happened to them ("19 similar events: median +1.4% over 5 days, 63% positive").
- **Cost-aware NLP.** Rules, then a small trained model, then the Groq LLM only for hard cases. This fits the Groq free tier and makes the system cheap to run.
- **Honest numbers.** Calibrated probabilities, time-based splits, baselines, sample counts and confidence intervals everywhere, and a limitations page.

---

## 3. Requirement coverage (definition of done)

Every row must be implemented, tested, and visible in the demo. None may be partial.

| # | Requirement | Component(s) | Acceptance check |
|---|---|---|---|
| 1a | Process financial **news** | Media ingestion (GDELT, RSS, full-text fetch) → pipeline | Live + backfill runs; documents-processed counts in EVALUATION.md |
| 1b | Process corporate **announcements** | NSE + BSE announcements, PDF text → pipeline | Same, plus PDF extraction success rate |
| 1c | Process **regulatory updates** (PS intro) | RBI, SEBI, PIB releases → same pipeline, with sector tagging and sector sentiment | Counts processed; sector-tag accuracy on gold set |
| 2a | Identify **companies** (all mentions) | Entity linking: alias match, fuzzy match, LLM check for ambiguous names; unlisted orgs tagged | Precision/recall on gold set |
| 2b | Identify **sectors** | Company → NSE industry; macro/regulatory text → affected sectors | Accuracy on gold set |
| 2c | Identify **financial events** in filings **and** media | Event cascade with fixed taxonomy; the classifier is trained and evaluated on both sources | Macro-F1 on gold set, reported per source |
| 2d | **Which stocks and sectors may be affected** (PS intro) | Affected-stocks list per story: direct (mentioned companies) + sector-exposed (stocks in affected sectors), each with relevance | Shown on every event and alert; tested on gold relevance ratings |
| 3a | Sentiment **positive / negative / neutral** per company | Per-company sentiment model (Kaggle notebook), plus SUE for results | Macro-F1 on Indian gold set, per source; calibration error (ECE) |
| 3b | Sentiment for **regulatory and macro updates** (no single company) | Per-sector sentiment for sector-tagged documents | Macro-F1 on gold set |
| 4a | **Earnings surprises** | SUE from results filings | Unit tests on known filings; event study by SUE bucket |
| 4b | **Acquisitions** | Event type + fields (target, stake %, value, counterparty) | Field-level accuracy on gold set |
| 4c | **Management changes** | Event type + fields (person, role, appointed/resigned, effective date) | Field-level accuracy on gold set |
| 4d | Other significant events | Rest of taxonomy (section 6.4) | Per-type F1 |
| 5a | News → **stock** moves | Story-level stock event study (AR, CAR, abnormal volume, abnormal delivery %, pre-event drift) | Tables with CIs and n per event type, sentiment, SUE bucket |
| 5b | News → **sector** moves | Sector event study on NSE sectoral indices | Same |
| 5c | **Filings vs media** | Every study table split by coverage: filing only, media only, both (filing first), both (media first) | Coverage split tables with n; story-fusion precision/recall on gold pairs |
| 5d | Does it **predict** anything? | Impact model on time-based split vs baselines | AUC, Brier, calibration plot vs baselines |
| 6a | **Event alerts** | Live scheduler → alert engine → dashboard + webhook | Filing-to-alert latency from a live demo log |
| 6b | **Relevance score** | Salience × entity-link confidence (section 6.9) | Agreement with human relevance ratings |
| 6c | **Confidence score** | Calibrated prob + analog agreement + extraction confidence | Calibration plot |
| 7a | **Searchable** | Hybrid keyword + semantic search with filters | Search test set (10–20 queries) |
| 7b | **Intelligence dashboard** | Alerts feed, stock page, sector page, event-study explorer, watchlists, evaluation page | Demo walkthrough |
| D1 | **Stock-wise alerts** | Watchlists by stock or sector | Demo: subscribe → filing arrives → alert |
| D2 | **Integration-ready POC** | FastAPI + OpenAPI, webhook, Docker Compose, INTEGRATION.md | One-command start; API contract doc |

---

## 4. Architecture

```
Sources
  NSE/BSE (required): bhavcopy, full bhavcopy with delivery, corporate actions,
                      announcements, financial results, security master, index data
  Media (free): GDELT, RSS feeds of Indian outlets, full-text fetch for analysis
  Regulators (free): RBI, SEBI, PIB releases
        │
Ingestion and scheduler
  historical backfill (CLI) + live polling (worker)
        │
Understanding pipeline
  text extraction → entity linking (all mentions, sectors) → story fusion
  → event extraction cascade (+ SUE) → per-company sentiment
        │
Market reaction engine
  adjusted prices → event-day mapping → stock event study → sector event study
        │
Impact and alerts
  impact model (LightGBM, calibrated) → analog events → alert engine (watchlists, scores)
        │
Serving
  FastAPI (REST + webhooks) · React dashboard · evaluation suite
```

Bhavcopy also feeds the market reaction engine directly (prices do not pass through NLP).

**Runtime processes:**
- `api`: FastAPI, read-mostly.
- `worker`: scheduler (APScheduler). Runs live polling, the NLP pipeline on new documents, the evening price update, event-return computation and alert dispatch.
- `frontend`: built React app served as static files.

---

## 5. Stack

| Concern | Choice | Reason |
|---|---|---|
| Language | Python 3.11+ (backend, pipeline), TypeScript (frontend) | Data/ML in Python; typed UI |
| API | FastAPI + Uvicorn, Pydantic v2 | Auto OpenAPI docs for integration |
| Operational DB | SQLite (WAL mode) via SQLAlchemy 2.0 | One file, switchable to Postgres by URL |
| Analytics store | Parquet files + DuckDB | Fast columnar queries over years of prices and returns |
| Keyword search | SQLite FTS5 | No extra service |
| Semantic search | `BAAI/bge-small-en-v1.5` embeddings (sentence-transformers, CPU) + NumPy cosine, merged with FTS5 by reciprocal rank fusion | Simple; enough for this data size |
| LLM | Groq API, official `groq` Python SDK | Free tier; fast |
| Trained models | DeBERTa-v3 / FinBERT-family fine-tuned on Kaggle/Colab; LightGBM on CPU | Notebooks in `notebooks/` |
| Scheduler | APScheduler in the worker process | In-process; no broker needed |
| HTTP client | httpx with timeouts | |
| PDF text | PyMuPDF; OCR not in scope (log and skip scanned PDFs) | |
| Entity matching | pyahocorasick (or flashtext) + rapidfuzz | Fast multi-pattern match |
| Frontend | Vite + React + TypeScript, Tailwind with custom tokens, TanStack Query, Zod for response validation | Typed UI, validated API responses |
| Charts | `lightweight-charts` (price + event markers), Recharts for CAR curves and bars | |
| Packaging | Docker Compose (api, worker, frontend) | Required for integration story |
| Tests | pytest, FastAPI TestClient, Vitest for frontend logic | |

Every other dependency needs a one-line reason in the PR/commit that adds it.

---

## 6. Component specs

### 6.1 Data sources

Phase 0 must confirm each source works (real request, real file) and write the confirmed endpoints, formats and quirks into `docs/DATA_SOURCES.md` **before** writing ingestion code. URLs below are starting points from research and **must be verified**. Do not invent endpoints. If one doesn't work, find the documented or observable alternative (inspect the NSE/BSE website's network requests), and record it.

| Data | Source (verify) | Use |
|---|---|---|
| CM bhavcopy (UDiFF, mid-2024 onward) | `https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip` | Daily OHLCV |
| CM bhavcopy (legacy, before UDiFF) | NSE archives legacy `cm{DD}{MON}{YYYY}bhav.csv.zip` | Backfill years before UDiFF |
| Full bhavcopy with delivery | `https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv` | Delivery %, also OHLCV cross-check |
| Corporate actions | NSE corporate filings → Corporate Actions (website API / CSV export) | Split/bonus/dividend adjustment |
| Announcements | NSE corporate filings → Announcements (website API, date range), BSE announcements | Main event stream |
| Financial results | NSE/BSE financial results filings (XBRL where available) | SUE, results fields |
| Board meetings / event calendar | NSE corporate filings | Scheduled results dates |
| Security master | NSE `EQUITY_L.csv`, Nifty index constituent CSVs (contain Industry) from niftyindices.com | Universe, names, ISIN, industry |
| Index levels | Nifty 50, Nifty 500 and sectoral index historical data (NSE / niftyindices.com) | Market model, sector study |
| Media history | GDELT DOC 2.0 API (no key). Check its historical range. If limited, use GDELT GKG/Events raw files for backfill | Media backfill |
| Media live | RSS feeds of ET Markets, Moneycontrol, Livemint, Business Standard, BusinessLine (verify each URL) | Live media |
| Media per watched stock | Google News RSS search, one query per **watchlist** stock (company name + symbol), polled every 30 min at most. Unofficial endpoint: record it as such | Company news the broad feeds miss, for stock-wise alerts |
| Regulators | RBI press releases, SEBI orders/press releases, PIB releases | Macro and regulatory events |
| Labelled data | Indian financial news datasets on Hugging Face / Zenodo / Kaggle (check licence and how labels were made); Financial PhraseBank (non-commercial licence; check) | Training aid only; evaluation uses our own gold sets |

**Fetching rules:** browser-like headers, a session that first loads the NSE homepage for cookies, 1–2 s delay between requests, exponential backoff on 403/429/5xx, and every raw file cached under `data/raw/` so nothing is downloaded twice. Respect robots and terms; no parallel hammering.

**Trading calendar:** a date is a trading day if a CM bhavcopy exists for it. Do not hand-maintain holiday lists.

### 6.2 Universe and backfill window

- Event study and model training: **Nifty 500** constituents (current list; note survivorship bias in LIMITATIONS.md).
- Entity linking: all NSE EQ-series symbols plus BSE codes where available.
- Backfill window: configurable, default **2022-01-01 to today** (chosen in Phase 0: GDELT DOC history is only ~3 months, and a full 2020 backfill is a much larger throttled job; 2022 still gives a clean time split — train ≤2023, validate 2024, test 2025+). Extensible to 2020-01-01 later. Prices start 300 trading days earlier for the beta estimation window.

### 6.3 Text extraction and story fusion

- Announcements: subject, short description and attachment PDF. Download PDFs only for event types that need fields (results, acquisitions, management changes, orders, ratings, fundraising, regulatory) or when the subject is ambiguous. Store extracted text plus a hash.
- Media: title, snippet, URL, publish time (RSS `pubDate` preferred over GDELT `seendate`). Fetch full text at analysis time for entity and event extraction. **Store only derived fields, the link and a snippet of at most 300 characters. Never republish full articles.**
- **Story fusion:** embed title + first 500 chars. Documents sharing at least one company (or, for macro documents, at least one sector), within ±48 h, with cosine ≥ a threshold tuned on the gold pair set, join the same story. A document joins at most one story.
- Per story, record `first_seen_at`, `first_source`, `first_filing_at`, `first_media_at`, `media_lead_minutes` (first_filing_at − first_media_at; positive means media came first) and `coverage`:
  - `filing_only`: no media document in the story
  - `media_only`: no exchange filing in the story
  - `both_filing_first`: filing first, media within 48 h
  - `both_media_first`: media first, filing within 48 h
- Regulator documents count as `media` for coverage, with `source_group = regulator` kept for filtering.
- **Coverage is known only after the 48 h window closes.** It's a descriptive label for the event study. It is never a feature for the impact model or an input to alert scoring (see 6.9).

### 6.4 Event taxonomy

Fixed enum. Every event has `event_type`, `fields` (typed per type) and `extraction_method` ∈ {rule, model, llm}.

| Event type | Required fields |
|---|---|
| `results` | period, standalone/consolidated, revenue, PAT, EPS, YoY %, SUE (if computable) |
| `acquisition` / `merger` | counterparty, stake %, consideration (₹), listed? |
| `divestment` | counterparty, stake %, consideration |
| `management_change` | person, role (CEO/MD/CFO/director/KMP/auditor), action (appointed/resigned/removed), effective date |
| `auditor_resignation` | auditor, reason given |
| `order_win` | client, value (₹), duration |
| `credit_rating` | agency, instrument, old → new rating, action (upgrade/downgrade/reaffirm/watch) |
| `dividend` / `buyback` / `bonus_split` | amount or ratio, record date |
| `fundraise` | instrument (QIP/rights/preferential/NCD/IPO), amount |
| `pledge` | promoter, shares pledged/released, % of holding |
| `insider_trade` | person, buy/sell, value |
| `regulatory_action` | regulator, action, penalty amount |
| `litigation` | counterparty, forum, amount at stake |
| `capex_expansion` | capacity, amount |
| `operational_disruption` | type (fire/strike/shutdown), facility |
| `guidance_update` | metric, direction |
| `macro_policy` | issuer (RBI/SEBI/Govt), measure, affected sectors |
| `board_meeting_notice` | purpose, date (low signal; kept for scheduling) |
| `routine` | none (trading window closure, newspaper ads, duplicate certificates, etc.); kept out of alerts and event studies |

**Cascade:**
1. **Rules** map NSE/BSE subject categories and keyword patterns to types (covers most filings, including `routine`).
2. **Classifier** (notebook 01) handles what rules leave ambiguous. Accept if calibrated prob ≥ threshold (default 0.8).
3. **Groq LLM** handles the remaining low-confidence items, plus **field extraction** for the types above. Output is validated by Pydantic. One retry with the validation error, then mark `needs_review`.

### 6.5 Earnings surprise (SUE)

- Expected EPS for quarter q = EPS(q−4) + mean of [EPS(t) − EPS(t−4)] over the previous 8 quarters (seasonal random walk with drift).
- SUE = (EPS(q) − expected) / std of [EPS(t) − EPS(t−4)] over those 8 quarters.
- Use consolidated if available for all quarters, else standalone; never mix within a series. Fall back to PAT if EPS is missing; record which.
- Require ≥ 6 prior quarters; otherwise `sue = null` with reason `insufficient_history`.
- Name it "SUE (vs company's own trend)" everywhere. Never call it "vs consensus".

### 6.6 Entity linking and sectors

- Alias table from the security master: official name, normalised name (strip Ltd/Limited/punctuation), symbol, BSE code, plus a hand-curated `data/aliases_manual.csv` for short names and group names (Tata, Adani, Reliance, Bajaj, Mahindra, HDFC).
- Multi-pattern match → candidates; rapidfuzz for near-misses; ambiguous candidates (group names, common words) go to the LLM with the sentence and candidate list. The LLM may only pick from candidates or "none".
- Every mention gets `mention_type` ∈ {filer, headline, body_repeated, body_once}, `link_confidence` and `is_listed`. Unlisted organisations are stored by name.
- Sector: company → NSE industry from the security master. For macro/regulatory docs, an LLM picks affected sectors from a fixed sector list, plus a rules dictionary (e.g. repo rate → banks, NBFCs, real estate, autos).
- **Affected stocks (answers "which stocks and sectors may be affected"):** each story gets a list of affected stocks and sectors:
  - `direct`: companies mentioned in the story, with relevance from 6.9
  - `sector_exposed`: for sector-tagged or macro stories, the Nifty 500 stocks in each affected sector, with relevance = sector-tag confidence × `SECTOR_EXPOSURE_WEIGHT` (default 0.6). Capped at the 20 largest by turnover per sector in the UI; the full list is in the API.
  - Shown on every event and alert, labelled "mentioned" or "sector exposure".

### 6.7 Sentiment

- Unit: (document, company) pair. Output: `label` ∈ {positive, negative, neutral}, calibrated `prob`, signed `score` = P(pos) − P(neg), `method`.
- Model: notebook 02 fine-tunes on target-marked input (`<t>Company</t>` markers around the target).
- For `results` events, store SUE alongside; the dashboard shows both. Do not overwrite text sentiment with SUE.
- A document-level label is also stored (filer or most salient company).
- **Sector sentiment:** for sector-tagged documents (macro, regulatory, sector news), a (document, sector) label with the same output fields. Produced by the LLM with the same prompt rules, and evaluated on its own gold set.
- **Story-level sentiment per company, as of day 0:** the confidence-weighted label from documents seen **up to the day-0 cutoff** (event time, or 15:30 IST for after-hours mapping). This is the value the study and the impact model use. Later documents update the dashboard view but never the study input.
- Training data and gold sets for sentiment include filings, media and regulator documents, stratified by source. Report metrics per source.

### 6.8 Market reaction engine

- **Unit of analysis: the story–company pair** for the stock study, and the story–sector pair for the sector study. Never the document, so a filing plus five articles counts once. Day 0 comes from the story's `first_seen_at` (with `time_precision` from that first document). Event type = the highest-confidence non-routine event type in the story; ties go to the filing's type.
- Phase 3 runs before story fusion exists, so each filing is its own story then. Phase 6 re-runs the study on fused stories, and EVALUATION.md reports both runs.

- **Price adjustment:** back-adjust OHLC and volume for splits and bonuses from corporate actions. Unit-test against a known split. Dividends do not change prices (total return not needed for short windows; note it).
- **Event-day mapping (IST):** if the timestamp is on a trading day before 15:30, day 0 = that day (flag `intraday` if between 09:15 and 15:30). Otherwise day 0 = next trading day.
- **Market model:** returns are log returns. Beta and alpha are estimated by OLS on days [−250, −30] against Nifty 500 (require ≥ 120 observations).
- **Outputs per story–company pair:** AR(0), CAR[0,+1], CAR[0,+5], CAR[0,+20], pre-event drift CAR[−5,−1], abnormal volume = log(vol / mean vol in the estimation window), abnormal delivery % = delivery % − estimation-window mean, `confounded` flag (another non-routine story for the same stock within [−2, +2]).
- **Sector study:** for sector-tagged and macro events, the sectoral index return minus Nifty 500, same windows.
- **Aggregates:** by event type × sentiment label × SUE bucket (and size bucket). Report mean and median CAR, % positive, n, and a 95% bootstrap CI (2,000 resamples). Exclude confounded stories by default; show counts with and without. Never show a statistic without its n.
- **Coverage split:** every aggregate table and CAR curve is available split by `coverage` (6.3), with a pooled row. Media is never silently pooled with filings. Headline comparisons:
  - filing_only vs both_filing_first: does media coverage after a filing go with a larger move?
  - both_media_first: pre-event drift before the filing (did the market move on the news before the official disclosure?), with the median `media_lead_minutes`.
  - media_only: the reaction to news the company never filed. Its day 0 uses `time_precision`; approximate-time stories are reported separately within this group.
- Coverage is an ex-post label. Tables say so in their caption.

### 6.9 Impact model, analogs, alerts

**Impact model (LightGBM, CPU):**
- Targets:
  - `large_move` = |CAR[0,+1]| > 2 × the stock's estimation-window residual std.
  - `direction` = sign of CAR[0,+1], for large moves.
- Unit: story–company pair (same as the study), one row each.
- Features, all known at the story's first-seen time: event type, extraction confidence, day-0 sentiment prob and label, SUE, first source (filing/media/regulator), media documents seen so far for this story (count at first-seen time, usually 0 or 1), relevance (direct or sector exposure), sector, size bucket from trailing turnover (state the proxy), pre-event volatility, pre-event drift up to day −1, intraday flag, day of week, recent story count for the stock.
- **Not allowed as features:** `coverage`, final media count, or anything else known only after first-seen time. A test enforces this.
- Split by time: train ≤ 2023-12-31, validate 2024, test 2025-01-01 onward (adjust if data starts later; document).
- Baselines: (a) event-type base rate; (b) logistic regression on event type + sentiment.
- Calibrate with isotonic regression on the validation set. Report AUC, Brier score and a reliability plot on the test set.

**Analog events:** for a new story–company pair, find past pairs with the same event type, link kind (direct/sector exposure) and sector group, nearest by [day-0 sentiment score, SUE, size bucket, summary embedding]. Use only past stories whose return windows had closed before the new story's first-seen time. Return n, median CAR[0,+5], % positive and the interquartile range. If n < 10, say "too few similar past stories" and show nothing numeric. Analogs ignore coverage, because it isn't known yet when the alert fires.

**Alert engine:**
- `relevance` = salience weight (filer 1.0, headline 0.8, body_repeated 0.5, body_once 0.2) × `link_confidence` for direct mentions. For sector exposure, the formula in 6.6.
- `confidence` = weighted combination of calibrated impact probability, analog agreement (share of analogs moving in the predicted direction) and extraction confidence. Weights are documented in code and in EVALUATION.md, and checked with a reliability plot.
- An alert fires when a story (not `routine`) affects a watched stock (directly or by sector exposure) or a watched sector, with relevance ≥ 0.5 and confidence ≥ threshold (both configurable). One alert per (story, stock); later documents in the same story update it, and the alert shows the story timeline (when the filing and each article arrived).
- Sector-exposure alerts are labelled as such, and a watcher can turn them off per watchlist.
- Explanation text: Groq writes 1–2 sentences from structured fields. **All numbers in alert text are inserted by code from the database, never generated by the LLM.**
- Delivery: dashboard feed and webhook (POST JSON, HMAC-SHA256 signature header, retries with backoff).

### 6.10 Live mode

The worker runs:
- every 5 min, 08:00–22:00 IST: NSE + BSE announcements, RSS feeds, regulator pages → pipeline → story fusion → alerts.
- every 30 min, 08:00–22:00 IST: Google News RSS for watchlist stocks only (deduplicated against stories already seen).
- daily at 19:30 IST: bhavcopy, full bhavcopy, corporate actions, index data → adjust prices → compute event returns for events whose windows have completed → refresh aggregates.
- weekly: refresh security master and aliases.

Each job logs what it fetched, processed and failed. Jobs are idempotent (re-running a day changes nothing).

### 6.11 API (all under `/api`, JSON, paginated lists: `limit` ≤ 100, `offset`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness, last successful run of each worker job |
| GET | `/alerts` | Filter by symbol, sector, min_confidence, since |
| GET | `/alerts/{id}` | Alert with event, scores, analogs, explanation |
| GET | `/events/{id}` | Full event: document, entities, sentiment, fields, returns, analogs |
| GET | `/stories/{id}` | Story timeline (documents with source and time), coverage, affected stocks and sectors, returns per affected stock |
| GET | `/stocks/{symbol}` | Profile, latest events, sentiment trend |
| GET | `/stocks/{symbol}/events` | Paginated, filterable |
| GET | `/stocks/{symbol}/prices` | Adjusted daily OHLCV + delivery % |
| GET | `/sectors` and `/sectors/{sector}/events` | Sector view |
| GET | `/search` | `q`, `mode` (keyword/semantic/hybrid), filters: symbol, sector, event_type, sentiment, source, date range |
| GET | `/studies/event-types` | Aggregated CAR stats (with n and CI); `coverage` and `scope` (stock/sector) filters |
| GET | `/studies/event-types/{type}` | CAR curve by day, split by sentiment, SUE bucket or coverage |
| GET | `/studies/coverage` | The filings-vs-media comparison tables from 6.8 |
| GET/POST/DELETE | `/watchlists`, `/watchlists/{id}/items` | Stock or sector watchlists |
| POST/GET/DELETE | `/webhooks` | Register endpoint + secret; `POST /webhooks/{id}/test` |
| GET | `/evaluation` | Metrics summary for the dashboard's evaluation page |

Integration auth: `X-API-Key` header per client app plus a `user_id` parameter for watchlists. No end-user login (out of scope; Arihant Plus owns identity). State this in INTEGRATION.md.

### 6.12 Dashboard pages

1. **Alerts:** live feed, filters, confidence and relevance shown as numbers with short "why" text, "mentioned" vs "sector exposure" label, links to the story view (timeline of filing and articles, affected stocks, evidence from similar past stories).
2. **Stock page:** price chart with event markers (colour by event type, shape by sentiment), event table, sentiment trend, this stock's historical reaction to each event type.
3. **Sector page:** sector index chart, sector-tagged events, macro events.
4. **Search:** hybrid search with filters; result snippets with highlights.
5. **Event study explorer:** pick an event type → CAR curve from −5 to +20 with a CI band, split by sentiment, SUE bucket or coverage, n shown. A "filings vs media" tab shows the coverage comparison tables.
6. **Watchlists:** create, add or remove stocks and sectors, register a webhook, send a test alert.
7. **Model and data page:** evaluation metrics, calibration plots, data coverage, limitations.

Design direction: a dense, calm market terminal for Indian equities. Off-white background, near-black text, one accent, red/green only for direction (always paired with a sign or arrow), monospace for numbers, IST times, Indian number formatting (₹1,24,500; lakh/crore where natural).

---

## 7. Data model

Operational tables (SQLite). All tables have `id`, `created_at`, `updated_at` (UTC); show times in IST in the UI.

- `securities` (symbol PK-unique, isin, bse_code, name, series, industry, sector, in_nifty500, listed_on)
- `aliases` (alias, symbol FK, kind: official/normalised/manual/symbol, unique(alias, symbol))
- `documents` (source enum, source_id, url, title, snippet, text_hash, published_at, fetched_at, raw_path, status enum, unique(source, source_id))
- `document_entities` (document FK, symbol FK nullable, org_name, mention_type, salience, link_confidence, is_listed)
- `document_sectors` (document FK, sector, confidence, method)
- `stories` (first_seen_at, first_source, first_filing_at, first_media_at, media_lead_minutes, coverage enum, coverage_final bool, time_precision, primary_event_type) + `story_documents` join (unique document)
- `story_affected` (story FK, symbol nullable, sector nullable, link_kind: direct/sector_exposed, relevance, check exactly one of symbol/sector, unique(story, symbol, sector))
- `events` (document FK, story FK, symbol FK nullable, sector nullable, event_type enum, fields JSON validated by Pydantic per type, extraction_method, extraction_confidence, needs_review, event_time, event_day, intraday)
- `entity_sentiment` (document FK, symbol FK, label enum, prob, score, method, model_version)
- `sector_sentiment` (document FK, sector, label enum, prob, score, method, model_version)
- `story_sentiment` (story FK, symbol or sector, day0_label, day0_prob, day0_score, latest_label, latest_prob)
- `earnings` (symbol, period_end, basis, eps, pat, revenue, sue, sue_reason)
- `reaction_returns` (story FK, symbol or sector, scope: stock/sector, day0, ar0, car_0_1, car_0_5, car_0_20, pre_drift, abn_volume, abn_delivery, beta, est_n, confounded, unique(story, symbol, sector, scope))
- `impact_predictions` (story FK, symbol, p_large, p_up, model_version, predicted_at)
- `alerts` (event FK, story FK, symbol, relevance, confidence, analogs JSON, explanation, status, unique(story, symbol))
- `watchlists`, `watchlist_items` (symbol or sector, check exactly one), `webhooks` (url, secret_hash), `webhook_deliveries`
- `llm_calls` (task, model, latency_ms, prompt_tokens, completion_tokens, cache_hit, ok)
- `job_runs` (job, started_at, finished_at, fetched, processed, failed, error)

Analytics (Parquet under `data/processed/`, queried with DuckDB): `prices_adj` (symbol, date, OHLC, volume, delivery_pct), `index_levels` (index, date, close), `returns_daily`, `event_study_aggregates`.

---

## 8. ML work on Kaggle/Colab

Training runs in notebooks on a GPU (local, Kaggle or Colab):

- `notebooks/01_event_classifier.ipynb`: DeBERTa-v3 (small or base) on subject + first 512 tokens. Labels come from rules + Groq teacher labels. Evaluated on the **human** gold set.
- `notebooks/02_entity_sentiment.ipynb`: target-marked sentiment classifier. Training data: our teacher-labelled Indian data, plus public datasets if licences allow. Temperature-scaled on validation. Evaluated on the human gold set.

Each notebook exports `model/`, `metrics.json` and `label_map.json`, which go into `models/<name>/` in the repo. The app loads them at startup and falls back to rules + LLM if they're missing (logged clearly).

Training data for both notebooks includes filings, media and regulator documents, with `source` as an input feature (a prefix token) so one model handles all three.

**Gold sets (human-labelled, in `data/gold/`):**
- 300 filings + 150 media/regulator documents for event type and fields
- 300 (document, company) pairs for sentiment, at least 100 of them from media
- 100 (document, sector) pairs for sector sentiment and sector tagging
- 200 documents for entity linking
- 200 document pairs for story fusion (same story or not), sampled near the similarity threshold
- 100 story–stock pairs for relevance, including sector-exposure cases
- 15 search queries with expected results Build a small labelling tool (`labeling/`, a CLI or one local web page) that shows LLM pre-labels for a labeller to confirm or fix. **Gold labels are human-confirmed; never evaluate on raw LLM labels.**

---

## 9. Build phases

Work one phase at a time. At the end of each phase: run tests, run the phase's acceptance check, commit, and report what works, what doesn't and what's next. Phase 0 ends with a review of the data sources before any building starts.

| Phase | Scope | Acceptance |
|---|---|---|
| 0 | Verify every data source with real requests; list Groq models available to this key; write `docs/DATA_SOURCES.md`; confirm the plan, file tree and data model | Sample files saved; each source marked works / blocked / alternative found. **Review before Phase 1.** |
| 1 | Repo skeleton, config, DB, CLI. Security master + aliases. Bhavcopy (both formats) + delivery + corporate actions + index levels → adjusted prices Parquet. Trading calendar | Tests pass for parsing both bhavcopy formats, split adjustment and calendar. Backfill for the chosen window completes |
| 2 | NSE + BSE announcements backfill + live fetcher; PDF text extraction; rule-based event typing incl. `routine` | Counts per year and type; rule coverage % reported |
| 3 | Market reaction engine (stock + sector) on rule-typed events; aggregates with CIs | First event-study tables and CAR curves; event-day mapping tests pass |
| 4 | Groq LLM layer (client, cache, rate limiter, mock mode, prompts as versioned files); field extraction; teacher-labelling job; labelling tool; SUE from results | Mock mode works offline; teacher labels collected; user labels gold sets |
| 5 | Write notebooks 01 and 02 → **user trains them** → integrate models with fallback; per-company sentiment end to end | Gold-set metrics in EVALUATION.md |
| 6 | Media (GDELT + RSS + full-text + Google News for watchlists) and regulators; entity linking for all mentions; sector tagging and sector sentiment; story fusion with coverage; affected-stocks lists; re-run the study at story level with coverage splits | Entity-linking and story-fusion P/R on gold sets; coverage comparison tables with n; Phase 3 vs Phase 6 study results compared in EVALUATION.md |
| 7 | Impact model + baselines + calibration; analogs; alert engine; watchlists; webhooks; live worker | Time-split metrics; live demo log showing filing → alert latency |
| 8 | Full API + React dashboard (all pages in 6.12) with loading, empty and error states | Every page works on real data; no console errors |
| 9 | Evaluation suite, EVALUATION.md, LIMITATIONS.md, INTEGRATION.md, README, Docker Compose, demo seed snapshot (real data subset), demo script | `docker compose up` from a clean clone shows a populated app |

---

## 10. Non-negotiables

1. **No fabricated data presented as real.** Seed data is a real snapshot. Synthetic test fixtures live only in `tests/` and are labelled.
2. **No lookahead.** Features, betas and thresholds use only information available at event time. Add tests for this.
3. **No LLM-generated numbers** in alerts, reports or the UI. Code inserts numbers.
4. **Every statistic shows n.** Every probability shown is calibrated, or labelled uncalibrated.
5. **Evaluation on human-labelled gold sets and time-based splits only.**
6. **Secrets in `.env` only.** `.env.example` lists every variable.
7. **Respect sources:** throttle, cache raw files, store media as derived data + link + short snippet.
8. **Not investment advice:** shown in the UI footer and README.
9. **Count stories, not documents.** The study and impact model use one row per story–company (or story–sector) pair. Coverage is a descriptive, after-the-fact label and never a model feature.

## 11. Limitations to disclose (keep updated in LIMITATIONS.md)

- SUE measures surprise vs the company's own history, not analyst consensus (consensus is not freely available).
- Media timestamps (especially GDELT `seendate`) are approximate, so the media event study is less precise than the filings study.
- The Nifty 500 universe uses the current constituent list (survivorship bias).
- Rare event types have small samples; their statistics are directional.
- Scanned PDFs without a text layer are skipped (no OCR).
- Groq free-tier limits cap LLM throughput; the cascade sends most items to rules and the trained model.
- No end-user authentication; the integrating app provides identity.
- Story fusion can merge unrelated documents or split one story in two. Its precision/recall on the gold pairs bounds how much the coverage comparison can be trusted.
- Coverage is known only after a 48 h window, so the filings-vs-media tables describe history; they aren't something the live system knows at alert time.
- Google News RSS is an unofficial endpoint and is used only for watchlist stocks at low frequency. It may change or stop working.
- Sector-exposure relevance uses a fixed weight, not a measured sensitivity of each stock to its sector.
