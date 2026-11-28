# News Sentiment and Stock Impact Analyzer

Reads NSE and BSE corporate announcements, Indian financial news and RBI/SEBI releases. Groups them into stories, finds the companies, sectors and events in them, and scores sentiment. Measures how stocks moved after similar past stories, and sends stock-wise alerts with relevance and confidence scores. Built for Arihant Capital's Project 4 assignment (AI-based news sentiment and stock impact analyser).

## Features

- 832,667 NSE filings (2022-01 → 2026-11), plus live BSE filings from BSE's official announcements feed (all 4,329 BSE equities, 1,878 of them BSE-only, with BSE bhavcopy prices). Also 15,976 news articles covering every Nifty 500 company, and RBI releases. Each document gets an event type from a fixed 22-type taxonomy, company and sector links, and per-company sentiment.
- Measured on seven gold sets (1,483 items, AI-annotated; see EVALUATION §2):
  - event-type macro-F1 0.74 and sentiment macro-F1 0.60 (majority baseline 0.25);
  - entity precision 0.79 and recall 0.87;
  - relevance Spearman 0.82;
  - search P@5 0.81 (lower bound);
  - deal/management field accuracy 0.78.
- Event study on 3.3M split/bonus/rights-adjusted NSE price rows. For each story and company it computes AR, CAR [0,+1] / [0,+5] / [0,+20], pre-drift, abnormal volume and delivery, all with n and 95% bootstrap CIs. Splits are by event type, sentiment, SUE and coverage (filing vs media).
- Story fusion across filings, news and regulator releases, with an after-the-fact coverage label: filing only, media only, or both (and which came first).
- An impact model (LightGBM + isotonic) on a time split, against baselines. Plus "similar past stories" evidence on each alert.
- Alerts for watchlists of stocks or sectors: a dashboard feed and signed webhooks with retries. Explanation numbers are always inserted by code.
- **Watchlists drive the alert feed.** Each user follows stocks or sectors with their own relevance and confidence thresholds. Adding a stock back-fills its alerts from the last 30 days within seconds, and webhooks push new alerts, signed. Video walkthrough: [docs/media/watchlists_demo.mp4](docs/media/watchlists_demo.mp4) (re-record with `python scripts/record_watchlist_demo.py`).
- Hybrid search (SQLite FTS5 + bge-small embeddings, merged by reciprocal rank fusion) with filters. Results come newest first by default. In semantic and hybrid modes, only close semantic matches (within 0.08 cosine of the best, top 50) are kept before re-ordering by date, so old exact hits don't get buried under recent weak ones. "Best match" (`sort=relevance`) restores pure relevance order.
- **Help & glossary** (`/glossary`): about 80 terms in plain language for readers without a finance background, such as n, CAR, 95% CI, SUE, relevance, confidence, "no edge" and "outside Nifty 500". Dotted-underlined terms across the dashboard show a one-line meaning on hover and link to their entry.
- **News Pulse** home dashboard. It has:
  - a scrolling headline ticker and an index tape with sparklines;
  - a live feed (one card per story) with company chips showing relevance, price, 1-day change and sparkline, plus a sentiment meter, the impact model's P(large move) and expandable "why it matters" details;
  - filters, all kept in the URL;
  - a right rail of clickable widgets that filter the feed: most-affected stocks, sentiment donut, sector heat map, event mix, Nifty 500 movers, breadth and highest-impact stories.

  Prices are end-of-day closes and are labelled as such.
- FastAPI service with OpenAPI docs, a React dashboard (Arihant-style green/orange theme), an APScheduler worker (NSE every 5 min, BSE every minute, news every 30 min) and Docker Compose.

## Live demo

**https://news-impact-analyzer.onrender.com** is an **online snapshot** on free hosting. API docs are at `/docs`; send the header `X-API-Key: public-demo`. **Narrated walkthrough of the full version (4 min 22 s):** [docs/media/demo.mp4](docs/media/demo.mp4). Re-record it with `python scripts/record_demo.py` (see the script header).

Free hosting gives 512 MB of memory. The full app needs about 3 GB: two transformer models, the embedding model, and the live worker's price data. So the hosted copy serves a real snapshot of the full pipeline's output. That snapshot covers every document and story since 1 Nov 2026 and every story behind a demo alert, plus prices, event studies, evaluation results and the glossary. All of it was produced by the full system with the trained models.

| Feature | Online snapshot | Full version (Docker, see below) |
|---|---|---|
| News Pulse, stories, stock and sector pages, price charts | ✅ | ✅ |
| Event studies, SUE split, filings vs media | ✅ (full history) | ✅ |
| Alerts with relevance, confidence, tone, direction, similar past stories | ✅ (as in the snapshot) | ✅ |
| Model & data page, Help & glossary, REST API | ✅ | ✅ |
| Keyword search, newest first | ✅ | ✅ |
| Semantic and hybrid search (meaning-based) | ❌ keyword only (no embedding model) | ✅ |
| New filings and news every 5 minutes, prices every evening | ❌ data stays at the snapshot date | ✅ |
| Trained event and sentiment models on new documents | ❌ (no new documents arrive) | ✅ |
| Watchlist back-fill of the last 30 days for a newly added stock | ❌ (alerts already in the snapshot still show) | ✅ |

The site says this itself. A banner on every page names the snapshot date, and the meaning-based search modes are greyed out with an explanation.

## Run it on your machine

Everything below works from a fresh clone. Pick one option.

    git clone https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-.git
    cd AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-

The two trained classifiers (event type, sentiment) are about 420 MB each, too big for git. They are published as release assets, and the commands below download them and check their SHA-256 checksums. Without them the app still runs, and event typing and sentiment fall back to rules.

### Option A: Docker (one command, recommended)

Needs Docker Desktop (or Docker Engine with Compose).

    cp .env.example .env              # optional; add GROQ_API_KEY and set LLM_MOCK=0 for real LLM calls
    docker compose up --build -d
    docker compose exec api python -m pipeline.cli fetch-models --base-url https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-/releases/download/models-v1
    docker compose restart api worker

- The dashboard is at http://localhost:5173. API docs are at http://localhost:8000/docs (API key `dev-change-me`).
- On first start, the data volume is filled from `data/seed/`, a real subset of the full build:
  - documents and stories since 2026-11-01, plus every story behind a demo alert;
  - the security master, earnings and SUE, and the demo watchlists;
  - NSE prices for every symbol since mid-2024, BSE-only prices and index levels;
  - the full-history event-study outputs, the gold labels and the evaluation reports.
- After that, the worker keeps the data current:
  - at start, it catches up on filings missed since the seed was built;
  - every 5 minutes (hourly overnight), it polls NSE, BSE, regulators and news;
  - every evening at 19:30 IST, it appends the day's prices and rescores recent alerts.
- A seed install keeps the shipped full-history event study and impact model. It does not recompute them on its smaller subset.

Verified on Windows 11 with Docker Desktop (WSL 2).

### Option B: without Docker, from the seed (about 10 minutes)

Needs Python 3.13 and Node 22. Open two terminals.

    # terminal 1: API + worker
    python -m venv .venv
    source .venv/bin/activate                      # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env                           # Windows: copy .env.example .env
    cd backend
    python -m pipeline.bootstrap true              # copies data/seed/ into data/ and creates the database
    python -m pipeline.cli fetch-models --base-url https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-/releases/download/models-v1
    uvicorn app.main:app --port 8000               # API on http://localhost:8000 (docs at /docs)
    # optional, in another terminal (same venv, from backend/): live updates
    python -m worker

    # terminal 2: dashboard
    cd frontend
    npm install
    npm run dev                                    # http://localhost:5173

### Option C: rebuild everything from the original sources (hours)

This rebuilds the full dataset rather than the seed: 832k NSE filings since 2022, 3.3M price rows since 2020, earnings, news, the event study and the impact model. Run these from `backend/` after the setup in option B, without the `bootstrap` step:

    alembic upgrade head
    python -m pipeline.cli backfill-securities
    python -m pipeline.cli backfill-prices --from 2020-10-01
    python -m pipeline.cli backfill-corp-actions --from 2020-10-01
    python -m pipeline.cli build-prices
    python -m pipeline.cli adjust-prices
    python -m pipeline.cli backfill-announcements --from 2022-01-01      # ~1.5 h, one request per day
    python -m pipeline.cli type-events
    python -m pipeline.cli build-stories
    python -m pipeline.cli run-study --run phase3
    python -m pipeline.cli fetch-models --base-url https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-/releases/download/models-v1
    python -m pipeline.cli analyze --llm-budget 150
    python -m pipeline.cli fuse-stories --full --force                   # initial build only: replaces the phase 3 stories
    python -m pipeline.cli run-study --run phase6
    python -m pipeline.cli backfill-bse-prices                           # BSE closes for BSE-only companies
    python -m pipeline.cli backfill-earnings                             # resumable, slow (polite NSE fetching)
    python -m pipeline.cli extract-fields --rules                        # management, deal and rating fields
    python -m pipeline.cli tag-sectors                                   # LLM sector tags for macro/regulatory items
    python -m pipeline.cli train-impact
    python -m pipeline.cli build-search-index
    python -m pipeline.cli evaluate --task all                           # gold-set metrics -> data/reports/
    python -m pipeline.cli run-alerts --replay                           # demo alerts for the demo watchlists
    python -m pipeline.cli score-impact --since 2026-09-01               # impact scores for the news feed

`python -m pipeline.cli --help` lists every command. Retraining the two classifiers (optional, NVIDIA GPU):

    python -m pipeline.cli export-training-data                          # writes data/training/
    python -m venv .venv-train
    .venv-train/bin/pip install torch --index-url https://download.pytorch.org/whl/cu130   # Windows: .venv-train\Scripts\pip
    .venv-train/bin/pip install -r notebooks/requirements-local.txt
    .venv-train/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/01_event_classifier.ipynb
    .venv-train/bin/jupyter nbconvert --to notebook --execute --inplace notebooks/02_entity_sentiment.ipynb

Each notebook installs its model into `models/<name>/`; restart the API and worker to load it.

### Tests

    cd backend && pytest                             # 237 tests
    cd frontend && npm test && npm run lint
    python scripts/e2e_smoke.py http://localhost:5173  # browser click-through test (needs Chrome)

### Configuration

All settings live in `.env`; `.env.example` lists every one with a comment. The ones you are most likely to change:

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | empty | LLM for hard cases and alert wording (free key at console.groq.com) |
| `LLM_MOCK` | `1` | `1` runs fully offline with mocked LLM answers; `0` makes real calls |
| `API_KEY` | `dev-change-me` | Key the API expects in `X-API-Key` |
| `DATABASE_URL` | SQLite file | Change this URL to use Postgres |
| `WEBHOOK_MASTER_KEY` | placeholder | Signs webhook payloads; set a long random value |

## Deployment

The online snapshot runs on **Render's free tier** (512 MB) as one Docker container. The blueprint is [`render.yaml`](render.yaml) and the image is [`deploy/render/Dockerfile`](deploy/render/Dockerfile).

- **What the image contains.** It builds the dashboard, then installs the backend without PyTorch and the transformer libraries. It copies `data/seed/` in.
- **How it runs.** It sets `LITE_MODE=1`, and the API also serves the dashboard (`STATIC_DIR`), so one address serves both.
- **Memory.** It was tested in Docker with a hard 512 MB limit: it peaked at 245 MB while the browser smoke test clicked through every page.
- **`LITE_MODE` is off everywhere else.** Local runs and `docker compose` behave exactly as described above. The tests check both modes (`tests/test_operations.py`).
- **Secrets.** `GROQ_API_KEY` is set in the Render dashboard, and `WEBHOOK_MASTER_KEY` is generated by Render.
- **Staying awake.** Render's free services sleep after 15 minutes without traffic. A scheduled GitHub Actions job ([`.github/workflows/keep-awake.yml`](.github/workflows/keep-awake.yml)) calls `/healthz` every few minutes, so visitors don't wait for a cold start.

To deploy your own copy, sign up at render.com with GitHub, choose **New → Blueprint**, pick this repository and press **Apply**.

**Refreshing the snapshot.** On a machine with the full build (option C, or a running Docker install), rebuild the seed and push it. Render redeploys automatically.

    cd backend
    python -m pipeline.cli build-seed --since 2026-11-01     # real subset of the full database -> data/seed/
    cd .. && git add data/seed && git commit -m "Refresh online snapshot" && git push

## Architecture, in plain language

**In one sentence:** the system reads company news, works out which stocks it is about and whether it is good or bad, then checks how those stocks actually moved after similar news in the past, and uses that history to decide which alerts to send and how much to trust them.

```mermaid
flowchart TB
    subgraph S["1 · Sources"]
        EX["NSE + BSE<br/>filings, daily prices (bhavcopy),<br/>corporate actions, quarterly results"]
        NEWS["News<br/>Google News, ET, Mint,<br/>Moneycontrol, Business Standard"]
        REG["Regulators<br/>RBI, SEBI"]
    end

    W["2 · Worker (scheduler)<br/>NSE every 5 min · BSE every minute · news every 30 min<br/>prices every evening at 19:30 IST · polite, cached requests"]

    subgraph U["3 · Understanding the text"]
        direction TB
        ENT["Which companies and sectors?<br/>(entity linking)"]
        EVT["What happened?<br/>(event type: rules → trained model → LLM)"]
        SEN["Good or bad for each company?<br/>(trained sentiment model)"]
        FUS["Same event as before?<br/>(story fusion: filing + articles = one story)"]
        ENT --> EVT --> SEN --> FUS
    end

    P["4 · Price store<br/>prices adjusted for splits, bonuses, rights<br/>3.3M rows (Parquet)"]

    ES["5 · Event study — the core<br/>how much did the stock move beyond the market?<br/>averaged by event type, earnings surprise and coverage, with n and 95% CI"]

    subgraph A["6 · Impact and alerts"]
        IM["Impact model<br/>chance of a large move (calibrated)"]
        AN["Similar past stories<br/>what happened after them"]
        AL["Alert engine<br/>relevance × confidence vs each watchlist"]
        IM --> AL
        AN --> AL
    end

    subgraph O["7 · Where people see it"]
        API["FastAPI service<br/>REST + OpenAPI docs + webhooks"]
        UI["React dashboard<br/>News Pulse, alerts, search, studies, help"]
        APP["Your app (e.g. Arihant Plus)<br/>signed webhooks"]
    end

    EX --> W
    NEWS --> W
    REG --> W
    W -- documents --> U
    W -- daily prices --> P
    U -- stories with tone --> ES
    P -- returns --> ES
    ES -- measured history --> A
    U -- new story --> A
    A --> API
    API --> UI
    API --> APP
```

**The seven boxes, explained:**

1. **Sources.** These are the official exchange data Arihant asked for (NSE and BSE announcements and the daily *bhavcopy* price files), plus free news and regulator feeds. Each source was tested with real requests before use ([docs/DATA_SOURCES.md](docs/DATA_SOURCES.md)). BSE's JSON API blocks automated clients, so BSE filings come from BSE's official RSS feed instead.
2. **Worker.** This background process fetches new items on a timer and runs them through the rest of the pipeline. If it was off for a while, it catches up on the days it missed when it starts.
3. **Understanding the text.** Most of the work is done by cheap, precise steps:
   - keyword rules;
   - two small models trained for this project, one for event type and one for per-company sentiment (DeBERTa-v3-small);
   - an LLM (Groq), used only for the cases the first two can't settle.

   Documents about the same event are merged into one **story**, so ten articles about one order win count once.
4. **Price store.** Daily closing prices, adjusted so that a stock split or bonus issue doesn't look like a crash.
5. **Event study.** This is the core of the project. For every past story it measures the stock's *abnormal return*: the move left over after removing what the whole market did that day. Averaging over many stories shows what each kind of news really does. For example, order wins move stocks about +0.9% in two days, and earnings misses about −2.0%. This measured history is the evidence behind every alert.
6. **Impact and alerts.** Each new story then gets three things:
   - a **calibrated probability** of an unusually large move, from a LightGBM model trained only on what was known at the time;
   - the outcomes of **similar past stories**;
   - **relevance** (how central the company is to the story) and **confidence** (how strong the evidence is).

   Watchlists decide who gets which alert. Every number in an alert is inserted by code, never written by the LLM.
7. **Where people see it.** People see the results in three places:
   - the dashboard;
   - the REST API (with OpenAPI docs at `/docs`);
   - signed webhooks that another app, such as Arihant Plus, can receive.

   Unfamiliar terms are explained on the in-app **Help & glossary** page.

**Where data is kept:**
- SQLite holds documents, stories, alerts and watchlists. It can be swapped for Postgres by changing one URL.
- Parquet files, queried with DuckDB, hold prices and study results.

Three Docker containers run the API, the worker and the dashboard.

## Code map

1. **Ingest** (`backend/pipeline/ingest/`): throttled, cached fetchers for NSE (announcements, bhavcopy, delivery, corporate actions, results XBRL), BSE announcements RSS and bhavcopy, RSS, Google News, RBI, SEBI and GDELT. Endpoints are confirmed in `docs/DATA_SOURCES.md`.
2. **Prices** (`prices/`): Parquet store; split, bonus and rights factors confirmed against the observed price jump.
3. **NLP** (`nlp/`, `llm/`): a cascade of rules → trained models (Kaggle notebooks) → the Groq LLM for hard cases only. Aho-Corasick entity linking with fuzzy and LLM checks, sector tagging, sentiment, SUE, and story fusion on embeddings.
4. **Study** (`study/`): market-model event study per story–company and story–sector pair, with confounding flags and bootstrap aggregates.
5. **Impact and alerts** (`impact/`, `alerts/`): calibrated large-move probability, analogs that use only windows closed before first-seen, then relevance × confidence → alert → webhook.
6. **API and UI**: `backend/app/` (FastAPI routers → services) and `frontend/` (Vite, React, TanStack Query, Zod).

| Requirement (problem statement) | Where | Measured in |
|---|---|---|
| 1a–1c news, filings, regulators | `pipeline/ingest/`, `pipeline/media_jobs.py` | EVALUATION §1 |
| 2a–2d companies, sectors, events, affected stocks | `nlp/entities.py`, `nlp/sectors.py`, `nlp/events_rules.py`, `nlp/stories.py` | EVALUATION §2 |
| 3a–3b sentiment | `nlp/sentiment.py`, `notebooks/02_*` | EVALUATION §2 |
| 4a–4d SUE, acquisitions, management, other | `nlp/sue.py`, `schemas/event_fields.py`, `llm/tasks.py` | EVALUATION §2–3 |
| 5a–5c stock, sector, filings-vs-media study | `study/` | EVALUATION §3 |
| 5d, 6c impact model, confidence | `impact/` | EVALUATION §4 |
| 6a, 6b, D1 alerts, relevance, watchlists | `alerts/`, `live.py`, `worker.py` | EVALUATION §5 |
| 7a search | `pipeline/search.py` | EVALUATION §2 |
| 7b, D2 dashboard, API, Docker | `frontend/`, `backend/app/`, `docker-compose.yml` | `docs/INTEGRATION.md`, `docs/DEMO.md` |

## Project structure

    backend/app/        FastAPI: routers, services, schemas, models, config
    backend/pipeline/   ingest/, prices/, nlp/, llm/, study/, impact/, alerts/, search.py, cli.py
    backend/worker.py   scheduled jobs (IST)
    frontend/           dashboard
    notebooks/          Kaggle/Colab training notebooks
    labeling/           gold-set labelling tool (python labeling/server.py)
    data/seed/          committed demo snapshot (real data)
    docs/               spec, data sources, evaluation, limitations, integration, demo
    deploy/render/      online snapshot image for free 512 MB hosting (render.yaml at the root)
    scripts/            browser smoke test, demo video recorder
    models/             trained models (downloaded with fetch-models; manifest.json has the checksums)

## Decisions and trade-offs

- SQLite (WAL) plus Parquet/DuckDB keeps setup to one command. The database URL is the only thing to change for Postgres.
- One study row and one alert per story–company pair, so a story covered by ten articles counts once.
- Coverage (filing vs media) is a label applied after 48 hours and never a model feature; a test enforces this.
- The LLM never produces numbers shown to users: it writes text with placeholders, and code fills them in.

## Known limitations

Several limits remain:

- BSE announcements are live-only, from the official RSS; there is no BSE filing history, because BSE's JSON API refuses scripted clients.
- News history before 2025 is thin, and 57% of Google News items carry a date only.
- The gold labels are AI-annotated and need a human spot-check.
- Sector-exposure links are low-precision; story fusion is at 0.56 precision on hard pairs.
- The impact model beats the event-type base rate only modestly (AUC 0.641 vs 0.624).
- Price direction is shown only where the evidence supports it; ratings and management changes mostly say "no edge".

Full list: [docs/LIMITATIONS.md](docs/LIMITATIONS.md). Results: [docs/EVALUATION.md](docs/EVALUATION.md). Integration: [docs/INTEGRATION.md](docs/INTEGRATION.md).

Not investment advice.
