# Evaluation

Results from the build of 2026-11-28, after the audit described in section 7. Data covers 2022-01-01 → 2026-11-28.

- Every number shows its n.
- Splits are by time or by group, never random rows.
- Regenerate with `python -m pipeline.cli evaluate --task all`. That writes `data/reports/eval_<task>.json`, which the Model & data page also shows.

**About the gold labels.** The seven gold sets (1,483 items) were labelled by an AI annotator (a large language model) at the project owner's request. The annotator was blind to every system output, and each decision carries `labeler: "llm-annotator (AI annotator)"`. Section 2 therefore measures agreement with an independent, careful second reader, **not** human-verified accuracy. A person should re-label a sample before these numbers are quoted as accuracy (`LABELING.md`).

## 1. What was processed (1a, 1b, 1c)

| Source | Documents | Range | Notes |
|---|---:|---|---|
| NSE corporate announcements | 832,667 | 2022-01-01 → 2026-11-28 | one API request per day |
| BSE corporate announcements | live | from 2026-11-28 | BSE's official RSS feed, every minute; equities only (DATA_SOURCES §10c) |
| BSE bhavcopy | 4,329 equities | daily | BSE codes for 2,451 NSE companies; 1,878 BSE-only companies with unadjusted daily prices |
| News: Google News RSS (all Nifty 500 companies) | 15,976 | mostly 2025 → 2026-11 | 9,194 carry a date only (time unknown) and are treated as such; link + ≤300-character snippet |
| News: RSS (ET, Moneycontrol, Livemint, Business Standard, BusinessLine) | 210 | recent days | |
| Regulators: RBI RSS | 20 | recent | PIB has no usable feed; GDELT rate-limited |
| Regulators: SEBI (via Google News `site:sebi.gov.in`) | 55 | 2025-12 → 2026-11 | sebi.gov.in does not resolve from this network; orders, circulars, board decisions; 8 typed regulatory actions |
| Prices: NSE bhavcopy + delivery | 3,303,142 adjusted rows, 3,479 symbols | 2020-10-08 → 2026-11-27 | 567 splits/bonuses and 211 rights applied, each confirmed against the observed price jump |
| Quarterly results (XBRL) | 491 of the Nifty 500 | 2018 → 2026 | SUE for 7,201 quarters; EPS restated for bonuses and splits; the rest file no quarterly XBRL the parser reads |

- **Stories:** 139,372 after fusion: 130,301 filing-only, 7,998 media-only, 921 filing first then media, 152 media first then filing.
- **Company sentiment:** all 352,833 company mentions are scored by the trained, temperature-calibrated sentiment model. The earlier lexicon scores were replaced on 2026-11-28 by a GPU run.
- **Structured fields:** 40,819 events carry them:
  - management changes: person, role, action, effective date;
  - deals: counterparty, stake, consideration, whether the counterparty is listed;
  - credit ratings: agency, action.

## 2. NLP components on the gold sets (test split unless noted)

| # | Task | Metric | Result | n |
|---|---|---|---|---:|
| 2c | Event type, full cascade (rules → model) | macro-F1 [95% CI] | **0.740** [0.683, 0.801] | 237 |
| 2c | … by source: NSE filings / Google News / RSS | macro-F1 | 0.752 / 0.570 / 0.760 | |
| 2c | … keyword rules alone, where they fire | macro-F1 | 0.798 | 169 |
| 2c | … trained classifier alone | macro-F1 | 0.694 | 237 |
| 3a | Company sentiment, trained model | macro-F1 [95% CI]; ECE | **0.600** [0.496, 0.690]; 0.097 | 145 |
| 3a | … majority-label baseline | macro-F1 | 0.250 | 145 |
| 2a | Entity linking (unique listed company per document) | precision / recall | **0.788** [0.741, 0.834] / **0.865** [0.817, 0.907] | 200 docs |
| 2b | Sector tags on macro/regulatory/news items | precision | 0.44 [0.34, 0.53] | 100 |
| 3b | Sector sentiment where the sector is affected | macro-F1 | 0.633 | 44 |
| 4b, 4c | Deal and management fields | value accuracy (coverage) | **0.776** (31 of 46 items) | 49 values |
| 2d, 6b | Relevance vs graded labels | Spearman ρ [95% CI]; AUC | **0.816** [0.690, 0.902]; 0.911 | 52 |
| 5c | Story fusion, hard pairs near the threshold | precision / recall / F1 | **0.56 / 0.64 / 0.60** | 91 |
| 7a | Search, 15 queries | P@5 / MRR, hybrid | **0.813 / 0.900**; keyword 0.707 / 0.822; semantic 0.573 / 0.722 | 133 judgements |

What these say:

- **Events.** Keyword rules are the most precise step, and the trained classifier lifts the cascade to 0.74. News headlines are harder (0.57) because much price commentary has no event type.
- **Sentiment** clearly beats the majority baseline (0.60 against 0.25) and is reasonably calibrated.
- **Fields.** Rule extraction runs first, over every filing subject; the LLM handles the rest when quota allows. The gold field items are dev+test, and no rule was tuned on them. Correct values per field:
  - role: 13 of 13;
  - action: 12 of 13;
  - person: 10 of 13;
  - effective date: 8 of 11;
  - counterparty: 10 of 15;
  - counterparty listed: 11 of 16;
  - consideration: 5 of 6;
  - stake: 7 of 11.
- **Relevance.** n fell from 75 to 52 because the audit fixes removed 48 gold-labelled stock links. The labeller had judged 47 of those "not affected" and 1 "somewhat affected". The remaining links rank better: ρ 0.816, against 0.744 before.
  - Sector exposure is now listed only for sector-wide events (policy, regulatory action, disruption, regulator items), not for an unlisted company's own IPO, order or results.
  - It is still weak: 1 of 13 exposure links was judged affected. Sector-exposure alerts are therefore opt-in for new watchlists.
- **Fusion.** The anti-chaining and event-type rules (section 7) raised precision from 0.33 to 0.56 and F1 from 0.47 to 0.60. Recall fell from 0.82 to 0.64. Precision matters more here, because over-merging mislabels coverage.
- **Search.** Hybrid P@5 is a lower bound: 5 of the hybrid top-5 results have no gold judgement and count as not relevant.

## 3. Event study (5a, 5b, 5c)

Method (guideline 16):

- **Model:** market model against Nifty 500, estimated over trading days [−250, −30] with at least 120 observations, on log returns of split-, bonus- and rights-adjusted closes.
- **Day 0:** a filing after 15:30 IST counts from the next session. A story first seen through a **date-only** news item is timed as if published at the end of that IST day. That avoids lookahead; a same-day move then counts as pre-drift.
- **Exclusions:** confounded pairs are dropped: another non-routine story for the same stock within ±2 sessions, or an unadjustable corporate action in [−5, +20].
- **Intervals:** 95% bootstrap intervals of the mean (2,000 resamples).
- **Unit:** one story–company pair.

Two runs:

- **Phase 3, filings only:** each Nifty 500 filer's typed stories, timed by its own filing. 41,536 pairs.
- **Phase 6, fused stories with news:** directly named companies with relevance ≥ 0.5. 51,613 pairs and 231 sector-scope rows.

CAR[0,+1], directly named Nifty 500 companies, unconfounded:

| Event type | Phase 3 (filings) | Phase 6 (fused) |
|---|---|---|
| order_win | +1.00% [+0.75, +1.24] (n=956) | +0.89% [+0.65, +1.14] (n=926) |
| acquisition | +0.29% [+0.16, +0.42] (n=2,177) | +0.32% [+0.19, +0.46] (n=2,095) |
| capex_expansion | +0.25% [−0.03, +0.52] (n=400) | +0.27% [−0.01, +0.54] (n=380) |
| credit_rating | +0.13% [+0.01, +0.25] (n=2,278) | +0.18% [+0.04, +0.31] (n=2,131) |
| results | −0.28% [−0.46, −0.09] (n=3,558) | −0.27% [−0.46, −0.08] (n=3,434) |
| management_change | −0.04% [−0.12, +0.05] (n=5,680) | −0.04% [−0.12, +0.05] (n=5,340) |
| board_meeting_notice | −0.58% [−1.05, −0.12] (n=109) | −0.47% [−0.90, −0.01] (n=105) |

**Earnings surprise (4a).**

- **Definition.** SUE = (EPS − seasonal random-walk-with-drift forecast) ÷ σ of past forecast errors. It uses only the company's own filed history, with EPS restated for bonuses and splits.
- **Bug fixed in the audit.** Before, EPS was not restated: 426 quarters across 84 companies had a materially wrong SUE, e.g. a bonus issue read as a −6σ miss.

Results stories of 427 companies with a SUE, Phase 6, CAR[0,+1]:

| SUE bucket | CAR[0,+1] | % positive | n |
|---|---|---:|---:|
| miss (< −0.5σ) | −2.00% [−2.47, −1.52] | 37% | 541 |
| in line | −0.31% [−0.67, +0.07] | 44% | 648 |
| beat (> +0.5σ) | +1.18% [+0.66, +1.74] | 54% | 527 |

The reaction rises steadily with the surprise. Out of sample (2025+, n=511), the sign of SUE matched the CAR[0,+1] direction 56.8% of the time (2022–24: 60.9%, n=557); for misses, 61% went down. The alert engine now uses this (section 5).

**Filings vs media (5c).** Pooled CAR[0,+1]:

| Coverage | Stories | CAR[0,+1] | Pre-drift [−5,−1] |
|---|---:|---|---|
| filing only | 130,301 | +0.05% [−0.00, +0.10] (n=18,835) | +0.03% |
| media only | 7,998 | −0.05% [−0.14, +0.04] (n=3,845) | +0.10% |
| both, filing first | 921 | +0.27% [−0.24, +0.84] (n=334) | −0.15% |
| both, media first | 152 | +0.46% [−0.91, +1.58] (n=61) | **−1.25% [−2.14, −0.36]** |

- **Media-first stories.** When media genuinely came first (median lead 27 hours), stocks had already moved −1.25% over the 5 sessions before the story (n=61). Most of the move happens before the exchange filing.
- **Why there are far fewer of them now.** The earlier build counted 1,058 "media first" stories. Most were artefacts: Google News items whose only time was a placeholder (12:30 IST for date-only items), or auto-generated articles published within minutes of the filing. Media now counts as first only if it has an exact timestamp at least 15 minutes before the filing, or a date-only item from an earlier day.
- **Many comparisons:** 22 event types × 4 coverage groups × 3 sentiment labels. Some intervals will exclude zero by chance; the tables are descriptive.

## 4. Impact model (5d, 6c)

- **Target:** |CAR[0,+1]| > 2 × the stock's estimation-window residual σ.
- **Features:** only what was known at first-seen time. Coverage is forbidden, and a test enforces this.
- **Time split:** train ≤ 2023 (n = 13,161), validate 2024 (n = 9,362), test 2025+ (n = 27,353).
- **Base rate of large moves:** 23.2% (train), 24.8% (validate), 21.7% (test).
- **Model version:** `impact_v2`.

| Test set (n = 27,353) | AUC | PR-AUC | Brier |
|---|---:|---:|---:|
| LightGBM + isotonic (calibrated on 2024) | **0.641** | **0.336** | **0.1616** |
| Baseline: event-type base rate | 0.624 | 0.309 | 0.1626 |
| Baseline: logistic on event type + sentiment | 0.624 | 0.311 | 0.1626 |
| Direction given a large move, LightGBM (n = 5,945) | 0.554 | 0.543 | 0.2476 |
| Direction baseline: sentiment sign | 0.517 | 0.510 | 0.3042 |

- **The model now beats both baselines on all three metrics.** The previous build only won on AUC (0.620 vs 0.608) and lost on Brier and PR-AUC.
- **Why it improved:** sentiment is now model-scored across the whole history, so training and live scoring use the same scorer, and the stories are cleaner.
- **Direction model:** still weak (AUC 0.55).

**Alert confidence** = 0.5 × calibrated P(large move) + 0.3 × analog agreement + 0.2 × extraction confidence. The weights are hand-set; the reliability table is on the Model & data page.

## 5. Alerts (6a, 6b, D1)

- **Demo setup.** Demo watchlists (user `demo`) hold 14 large caps and two sectors (Power, Capital Goods). Alerts were replayed from history for stories first seen from 2026-09-01, so they have no latency figure and no webhook delivery.
- **Explanations.** The LLM writes the wording from structured fields with placeholders; code inserts every number. A rescore re-renders the text, so its numbers always match the analog evidence shown beside it.
- **Tone and direction are shown separately,** as commercial news analytics do (e.g. LSEG News Analytics publishes a per-company sentiment class and probabilities, not a price call). The direction comes from the first of these that applies:
  1. the direction model, when decisive (P(up) ≥ 0.58 or ≤ 0.45);
  2. for results, the earnings surprise (|SUE| > 0.5; 56.8% out-of-sample hit rate);
  3. a clear news tone (|score| > 0.15);
  4. otherwise **"no edge"**.
- **Why many alerts say "no edge".** Credit ratings and management changes have no consistent direction in history. By subtype (upgrade, reaffirm, CEO/MD/CFO appointment or resignation), the CAR[0,+1] intervals cross zero or flip sign between 2022–24 and 2025+. A direction there would be unsupported.
- **Latency.** Filing-to-alert latency is **pending live**: it needs market hours, and it is recorded for every live alert. The worker polls NSE every 5 minutes and BSE every minute.

**Demo alert feed:** 796 alerts.

| Direction | Alerts | Basis |
|---|---:|---|
| up | 275 | |
| down | 125 | |
| no edge | 396 (50%) | |
| | 159 | direction model decisive |
| | 32 | earnings surprise |
| | 209 | clear news tone |

The earlier build showed 361 of 687 "unclear" (53%). Results alerts with a SUE rose from 60 to 99 of 192 after the earnings backfill reached the remaining watchlist companies.

## 6. What didn't work

- GDELT DOC 2.0 still answers this IP with HTTP 429, so news history comes from Google News RSS.
- Sector tagging (precision 0.44) and sector-exposure relevance (1 of 13 affected) are weak.
- No management-change or rating subtype gives a reliable price direction (section 5).
- 60 of 227 LLM disambiguation batches returned a different id set from the one requested and were discarded.
- transformers 5 loads deberta-v3-small in fp16, which gave a NaN training loss; the notebooks force float32.

## 7. Audit of 2026-11-28: what was found and fixed

A full review of the pipeline and the dashboard found these problems. Each was fixed and re-measured above.

| Area | Problem | Fix |
|---|---|---|
| Earnings surprise | EPS was not restated for bonuses and splits, so 426 SUE values (84 companies) were wrong | EPS restated with the share-count factor known at each filing (no lookahead); regression test |
| Sentiment | 327k mentions were still scored by an uncalibrated lexicon (92% neutral), and the impact model was trained on lexicon scores but run on model scores | All mentions re-scored with the trained model on GPU; impact model retrained (v2) |
| Story fusion | Single-link chaining merged unrelated items (a rating filing with a quote page and a tax-demand story) | Event-type gate, similarity to the story's first item required, quote pages excluded; 20,887 stories split in place (ids kept) |
| Timing | 9,194 date-only news items were treated as exact times, and a 0-minute "lead" counted as "media first" | Marked date-only; media first needs ≥ 15 minutes (or an earlier day); date-only stories timed at day end |
| Entities | Four kinds of false link (see the next table) | Venue, arm and analyst rules; order counterparty demoted to a minor mention (291 customer links fixed) |
| Event types | Commercial-paper issues were typed as fundraises | Typed as routine (515 events) |
| Counting | Stock and sector pages listed one row per document | One row per story and company (non-negotiable 8) |
| Fields | Almost no deal or management fields (LLM quota) | Rule extraction for 40,819 events; counterparty listing from the security master |
| UI | Four display bugs (see the next table) | Fixed; SUE split precomputed; error responses carry CORS headers |
| Docker | The image lacked `libgomp`, which LightGBM needs, so the impact model could not load in the containers | Added to the image |

The four kinds of false entity link:

| False link | Example |
|---|---|
| The exchange named as a trading venue, linked to the listed company | BSE Ltd or MCX |
| A bank's broking, fund or merchant-banking arm, linked to the parent bank | |
| A broker quoted as the analyst, linked as the subject | |
| The customer in an order headline, given the order-win event | |

The four UI bugs:

- The media lead was shown with the wrong sign.
- The gold metrics table was blank and described the labels as "human".
- The SUE split was empty in Docker.
- 500 errors were shown as "cannot reach API".

### Operations audit: does it stay correct over time and on a fresh machine?

Each item below was a gap that today's snapshot hid. All are fixed and tested (`tests/test_operations.py`), and each was checked inside Docker on 2026-11-28.

| Gap | Effect | Fix |
|---|---|---|
| The evening price job needed the raw archive | Docker prices froze at the seed date | `update-prices` appends new sessions from the processed store (exact unadjust/re-adjust, verified on 3.3M rows; new splits checked against the price jump); calendar, indices and BSE-only closes extended |
| The live cycle fetched only today's filings, and fusion looked back only 96 h | Downtime meant filings were never ingested | Catch-up at worker start fetches every missed day and widens the fusion lookback; in Docker it found 70 new filings |
| The live job stopped at 21:55 IST | Evening results were alerted next morning | Every 5 min 06:00–24:00, hourly overnight |
| A seed install would recompute the study, retrain the model and redo the SUE split on its subset | Small-n results would replace the evaluated ones after the first evening | A seed marker keeps the shipped full-history artefacts |
| New documents were not indexed | Search could not find new filings | FTS every live cycle, embeddings every evening, keyword fallback if the embedder is unavailable, embedder warmed at API start |
| New events had no fields; new results had no SUE | Deal and management details and the earnings-surprise direction were missing live | Rule fields every cycle; earnings for companies that just reported, every evening, then an alert rescore |
| The worker cached the calendar and market data | After the price update, new stories used stale market data | Cache reset after each update and each retrain |
| `build-stories` / `fuse-stories` were full rebuilds by default | One command would invalidate every alert and gold link | `fuse-stories` is incremental; full rebuilds refuse on a populated database without `--force` |
| `sebi.gov.in` did not resolve | No SEBI releases at all | Google News `site:sebi.gov.in` fallback (55 documents) |
| Trained classifiers were not in git | A fresh clone silently used the lexicon | `package-models` / `fetch-models` with SHA-256 manifest |
| `.env` was required by compose | `docker compose up` failed without it | Optional; safe defaults apply |
| The seed held Nifty 500 prices only, no BSE prices, 9 of 12 indices | Prices missing in Docker for smaller and BSE-only companies | All NSE symbols since mid-2024, BSE-only closes, all tape indices |
| `data/backups/` (1.9 GB) was not git-ignored | It would have been committed | Ignored, along with `dist/` and review dumps |
