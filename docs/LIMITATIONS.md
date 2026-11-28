# Limitations

What this build does not do, or does with caveats. Numbers are from the build of 2026-11-27/28; measured values are in `EVALUATION.md`.

## Data sources

- **BSE announcements: live only, no history.**
  - New BSE filings come from BSE's official public RSS feed (`bseindia.com/data/xml/announcements.aspx`). The worker polls it every minute from 07:00 to 23:00 IST and keeps equity scrip codes only (`DATA_SOURCES.md` §10c).
  - The feed carries only the latest ~50 items, so BSE filings published before 2026-11-28 are not in the database. BSE-only companies (1,878 in the security master) therefore have no filing history in the event study.
  - BSE's JSON announcement API (`api.bseindia.com`) sits behind bot management (Akamai) and refuses scripted clients. Getting past that would mean imitating a browser, which the project rules forbid. A licensed BSE data feed would close this gap.
  - Many filings appear on both exchanges. The two copies fuse into one story when the text matches; otherwise the story has two documents, but it is still counted once per company.
- **BSE-only prices are unadjusted.**
  - Daily closes for the 1,878 BSE-only companies come from the BSE bhavcopy, 2025-10-01 → 2026-11-27 (453,882 rows).
  - They are shown on stock pages with a caption. They are not split- or bonus-adjusted, and they are not used in the event study, which runs on the NSE-listed Nifty 500.
- **Media history comes from Google News RSS.**
  - GDELT DOC 2.0 still rate-limits this machine's IP (HTTP 429), so news history for all Nifty 500 companies was pulled from Google News RSS instead: 15,976 articles, mostly 2025–2026.
  - Coverage before 2025 is thin, so pre-2025 stories are nearly all `filing_only`.
  - Google News RSS is an unofficial endpoint and may stop working at any time. Only the headline, link, ≤300-character snippet and derived fields are stored.
- **Regulators.**
  - RBI comes from its RSS feed (20 recent releases).
  - `sebi.gov.in` does not resolve from this network, so SEBI releases come through Google News (`site:sebi.gov.in`): 55 documents since 2025-12, linking to the originals. Google's index can lag SEBI by hours and misses some releases.
  - PIB publishes Hindi-only RSS with no dates, so it isn't polled.
- **Media timestamps are often date-only.** 9,194 of 15,976 Google News items carry only a publication date (they arrive as a round hour). They are stored as `approximate` and shown as "date only". A story first seen through one is timed at the end of that day (no lookahead), and it counts as "media first" only if dated an earlier day than the filing. So the media-first group is small (152 stories, 61 studied pairs).
- **Scanned PDFs** without a text layer are skipped (no OCR). Text is extracted only for the event types that need fields.

## Models and labels

- **The gold labels are AI-annotated, not human-labelled.**
  - At the project owner's request, the 1,483 gold items were labelled by an AI annotator (a large language model), blind to the system's outputs.
  - The evaluation numbers measure agreement with an independent second reader, not verified accuracy.
  - A person should re-label a sample before the numbers are used for decisions (`LABELING.md`).
- **Sentiment is moderate.** All 352,833 company mentions are scored by the trained model (gold macro-F1 0.60, ECE 0.097; RSS snippets are weaker). The full history was re-scored on a local GPU on 2026-11-28, so training and live inputs of the impact model match. The lexicon remains only as the fallback when no model is installed, and is then labelled `uncalibrated`.
- **Entity linking** has precision 0.79 and recall 0.87 on 200 documents. RBI releases still pick up false company links, because general words match company names; there were 8 such releases in gold.
- **Sector tags are low-precision.**
  - 0.44 of LLM sector tags on news and regulator items had a real effect.
  - Sector-exposed stock links were judged affected in only 1 of 13 gold cases. Exposure is listed only for sector-wide events, and sector-exposure alerts are opt-in for new watchlists.
  - Sector exposure is listed only when the item has a directional sector sentiment (|score| ≥ 0.5), and sector-exposure alerts can be switched off per watchlist. It is still the weakest part of the system.
- **Story fusion is imperfect.**
  - On hard gold pairs near the threshold, precision is 0.56 and recall 0.64.
  - Unrelated items are no longer chained together through a middle document, and items with different known event types are not merged (section 7 of EVALUATION). The cost is that some related coverage stays as separate stories.
  - The exact same-company / same-type / same-day rule still joins different filings of one company.
- **The impact model's edge is modest.**
  - On the 2025+ test set (n = 27,353), LightGBM beats the event-type base rate on all three metrics: AUC 0.641 vs 0.624, PR-AUC 0.336 vs 0.309, Brier 0.1616 vs 0.1626. The margin is small; most of the signal is still the event type.
  - The direction model is weak (AUC 0.55). The alert's direction therefore comes from that model only when it is decisive. Otherwise it uses the earnings surprise for results (56.8% out-of-sample hit rate) or a clear news tone, and failing those it says "no edge".
  - For credit ratings and management changes, history shows no reliable direction at all, so most of those alerts say "no edge". That reflects the evidence, not a missing feature.
- **SUE** measures surprise against the company's own history (seasonal random walk with drift, EPS restated for bonuses and splits), not analyst consensus, which isn't freely available.
  - Earnings are backfilled for most of the Nifty 500; the job is resumable, and its end recomputes the SUE split of the event study.
  - Banks' XBRL filings parse into fewer quarters, so many banks lack the 6 year-on-year changes SUE needs.
- **Structured fields come mostly from rules.**
  - Regex rules on the filing subject and the first part of the text fill fields for 40,819 events: management changes, deals and credit ratings. Accuracy on gold is 0.78 over the 31 of 46 items covered.
  - The LLM (Groq free tier: per model 1,000 requests and 200,000 tokens per day) fills more only where attachment text exists and quota allows.
  - Values the text does not state are left empty, never guessed.
- **LLM output validation discards batches.** For example, 60 of 227 disambiguation batches returned a different id set from the one requested and were discarded.

## Method

- **Survivorship bias:** the study universe is the current Nifty 500 list.
- **Rare event types** (auditor resignation, pledge, bonus/split: n of tens) have wide intervals; treat them as directional.
- **Daily data only.** A filing at 14:00 is measured on that day's close-to-close return, and the intraday reaction before it isn't separated.
- **Confounding:** pairs with another non-routine story for the same stock within ±2 sessions are excluded (about half of all pairs). That removes noise but also busy periods, which may be the most informative.
- **Coverage is known only after 48 hours,** so the filings-vs-media tables describe history. The live system can't know a story's coverage when an alert fires, and no model uses it.
- **Many comparisons:** 22 event types × 4 coverage groups × 3 sentiment labels. Some intervals exclude zero by chance.
- **Replayed alerts:** the demo alert feed was produced by scoring stories since 2026-09-01 against the demo watchlists (`run-alerts --replay`). These alerts carry no latency figure and were never delivered by webhook; the UI marks them "replayed from history". Live latency is recorded by the worker during market hours.

## Product

- **No end-user authentication.** There is one API key per integrating app, and the app passes `user_id`; the host platform owns identity.
- **Rebuilding stories from scratch changes their ids.** `build-stories` is the backfill path: it deletes and recreates every story, so alerts and the story-keyed relevance gold labels must be rebuilt after it. Day-to-day changes use `fuse-stories` (incremental by default) and `resplit-stories` (applies new fusion rules and keeps ids). `build-stories` and `fuse-stories --full` refuse to run on a database that already has stories unless `--force` is given.
- **SQLite with one writer.** Long batch jobs can make concurrent writers wait. Jobs are resumable. Postgres needs only a different `DATABASE_URL`, but hasn't been tested.
- **Docker Compose** was verified on Windows 11 with Docker Desktop (WSL 2). It has not been tested on Linux or macOS hosts.
  - The container stack starts from the seed snapshot, not the full 850k-document build. It keeps itself current from there (filings every 5 minutes, prices every evening, catch-up after downtime).
  - It keeps the shipped full-history event study and impact model rather than recomputing them on its subset.
- **Trained classifiers are not in git** (about 550 MB each). A fresh clone runs the rules/lexicon fallback until `fetch-models` installs them from a published release (`models/README.md`).
- **Daily prices are appended, not rebuilt.**
  - The evening update reconstructs unadjusted history from the adjusted store (an exact inverse, verified on all 3.3M rows) and verifies new splits and bonuses against the observed jump.
  - It cannot detect a symbol rename (an ISIN changing symbol). The weekly full rebuild handles that where the raw archive exists; a seed install would show a renamed stock as a new symbol until then.
- **Not investment advice.**
