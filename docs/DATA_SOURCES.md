# Data sources — verified endpoints

Confirmed by real requests on **2026-11-27** from the build machine (Windows, Indian IP).
Sample responses are saved under `backend/tests/fixtures/phase0/`. Every status below is
what the endpoint actually returned that day, not a guess. URLs that the spec listed as
"to verify" are marked where what we found differs from the spec.

**Fetching contract (applies to every NSE source):** one `httpx` session, browser
`User-Agent`, `GET https://www.nseindia.com/` first to collect cookies, a `Referer`
matching the page that would normally issue the request, 1–2 s between requests,
exponential backoff on 401/403/429/503 (refresh cookies once on 401/403). Cache every raw
file under `data/raw/`; parsing never re-downloads.

> **Encoding note (important):** NSE's JSON APIs serve **brotli** when the client advertises
> `Accept-Encoding: ...br`. `httpx`/`requests` do not decode brotli unless the `brotli`
> package is installed, so a brotli response looks like binary garbage. Either install
> `brotli` (recommended — matches the browser) **or** send `Accept-Encoding: gzip, deflate`.
> The archive CSV/zip files (bhavcopy, indices) are not affected.

Legend: **works** = fetched real data today · **blocked** = refused politely, alternative
noted · **rate-limited** = reachable but strict throttle.

---

## Summary

| # | Source | Status | Endpoint host |
|---|---|---|---|
| 1 | CM bhavcopy (UDiFF) | works | nsearchives.nseindia.com |
| 2 | CM bhavcopy (legacy) | works | nsearchives.nseindia.com |
| 3 | Full bhavcopy + delivery | works | nsearchives.nseindia.com |
| 4 | Security master (EQUITY_L) | works | nsearchives.nseindia.com |
| 5 | Nifty 500 constituents + industry | works | niftyindices.com |
| 6 | Index levels (all indices, daily) | works | nsearchives.nseindia.com |
| 7 | NSE announcements API | works | www.nseindia.com/api |
| 8 | NSE financial results API | works | www.nseindia.com/api |
| 9 | NSE corporate actions API | works | www.nseindia.com/api |
| 10 | BSE announcements API | **blocked** (Akamai 403 for scripted clients; see §10) | api.bseindia.com |
| 10b | BSE equity bhavcopy (UDiFF) | works: scrip codes + ISIN for 5,126 BSE stocks | www.bseindia.com/download |
| 10c | BSE corporate announcements RSS (official feed) | **works**: latest ~50 announcements, live stream (no history) | www.bseindia.com/data/xml |
| 11 | GDELT DOC 2.0 | works (rate-limited 1/5s) | api.gdeltproject.org |
| 12 | RSS: ET, Moneycontrol, Livemint, BS, BusinessLine | works | various |
| 13 | Google News RSS (per-stock) | works | news.google.com |
| 14 | RBI press releases + notifications (RSS) | works | rbi.org.in |
| 15 | SEBI press releases (AJAX listing) | DNS-blocked from this network; Google News `site:sebi.gov.in` fallback | sebi.gov.in |
| 16 | PIB releases (RSS) | works | pib.gov.in |
| — | NSE index-history API (`/api/historical/indicesHistory`) | **blocked** (503) — superseded by #6 | www.nseindia.com/api |
| — | Board meetings / event calendar | not yet verified — deferred to Phase 2 | www.nseindia.com/api |

---

## 1. CM bhavcopy — UDiFF format

- **URL:** `https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip`
- **Method:** GET, `Accept: */*`, `Referer: https://www.nseindia.com/`
- **Format:** ZIP containing one CSV, e.g. `BhavCopy_NSE_CM_0_0_0_20261126_F_0000.csv`.
- **Columns (verified):** `TradDt, BizDt, Sgmt, Src, FinInstrmTp, FinInstrmId, ISIN, TckrSymb, SctySrs, XpryDt, FininstrmActlXpryDt, StrkPric, OptnTp, FinInstrmNm, OpnPric, HghPric, LwPric, ClsPric, LastPric, PrvsClsgPric, UndrlygPric, SttlmPric, Op…` (full OHLC + more). This file covers all segments; **filter `SctySrs` to EQ/BE/BZ** and `FinInstrmTp` to the cash-equity type.
- **Coverage:** present for 2026-11-26 (latest trading day) and back through 2024. Overlaps the legacy format before July 2024 (see cutover below).
- **Sample:** `udiff_cm_20261126.csv.zip`
- **Status:** **works.**

## 2. CM bhavcopy — legacy format (pre-UDiFF)

- **URL:** `https://nsearchives.nseindia.com/content/historical/EQUITIES/{YYYY}/{MON}/cm{DD}{MON}{YYYY}bhav.csv.zip`
  — e.g. `.../2023/JUN/cm15JUN2023bhav.csv.zip` (`MON` = 3-letter upper, e.g. `JUN`).
- **Format:** ZIP → CSV `cm15JUN2023bhav.csv`.
- **Columns (verified):** `SYMBOL, SERIES, OPEN, HIGH, LOW, CLOSE, LAST, PREVCLOSE, TOTTRDQTY, TOTTRDVAL, TIMESTAMP, TOTALTRADES, ISIN`.
- **Sample:** `legacy_cm_20230615.csv.zip`
- **Status:** **works.**

### UDiFF cutover (bracketed today)

Probed both formats on three 2024 dates:

| Date | UDiFF present | Legacy present |
|---|---|---|
| 2024-06-20 | yes | yes |
| 2024-07-08 | yes | no |
| 2024-07-15 | yes | no |

**Conclusion:** legacy CM bhavcopy was discontinued in the first week of **July 2024**; both
formats coexist for dates on/before ~2024-06-20. **Rule for the parser:** use UDiFF where it
exists, fall back to legacy for older dates. The exact last legacy day can be pinned during
the Phase 1 backfill if needed; it does not affect correctness because UDiFF covers the
overlap too.

## 3. Full bhavcopy with delivery

- **URL:** `https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv`
- **Format:** plain CSV (not zipped). **Note the column names have leading spaces.**
- **Columns (verified):** `SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER`.
- **Use:** `DELIV_QTY`, `DELIV_PER`; cross-check `CLOSE_PRICE` against the CM bhavcopy (log mismatches). Join on (SYMBOL, SERIES, date).
- **Sample:** `sec_bhavdata_full_26112026.csv`
- **Status:** **works.**

## 4. Security master — EQUITY_L.csv

- **URL:** `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv`
- **Format:** CSV, ~2,637 rows (current EQ-listed symbols).
- **Columns (verified):** `SYMBOL, NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE`.
- **Note:** this file has **no industry/sector column** — industry comes from the Nifty index
  constituent files (#5). ISIN here is the stable key for symbol-change mapping.
- **Sample:** `EQUITY_L.csv`
- **Status:** **works.**

## 5. Nifty 500 constituents (with industry)

- **URL:** `https://niftyindices.com/IndexConstituent/ind_nifty500list.csv`
  (also at `https://www.niftyindices.com/...`)
- **Format:** CSV, ~502 rows.
- **Columns (verified):** `Company Name, Industry, Symbol, Series, ISIN Code`.
- **Use:** the Nifty 500 universe **and** the `Industry` label per stock (the security master
  lacks it). Other index constituent CSVs follow the same `ind_<name>list.csv` pattern.
- **Note:** current constituents only → survivorship bias (disclose in LIMITATIONS.md).
- **Sample:** `ind_nifty500list.csv`
- **Status:** **works.**

## 6. Index levels — daily all-indices close (preferred over the spec's API)

- **URL:** `https://nsearchives.nseindia.com/content/indices/ind_close_all_{DDMMYYYY}.csv`
- **Method:** GET, `Referer: https://www.nseindia.com/`.
- **Format:** plain CSV, **one file per trading day**, ~170 index rows (all NSE indices).
- **Columns (verified):** `Index Name, Index Date, Open Index Value, High Index Value, Low Index Value, Closing Index Value, Points Change, Change(%), Volume, Turnover (Rs. Cr.), P/E, P/B, Div Yield`.
- **Contains:** `Nifty 50`, `Nifty 500` (market proxy) and every sectoral index
  (Nifty Bank, IT, Pharma, Auto, FMCG, Metal, Realty, Energy, Financial Services, Media, PSU Bank, …) in one file.
- **Coverage:** verified for 2026-11-26, 2021-06-15 and **2020-01-15** (Nifty 500 present in all;
  fewer indices existed in 2020, ~80 rows). Backfillable per-day like bhavcopy.
- **Sample:** `ind_close_all_26112026.csv`
- **Status:** **works.** This replaces the spec's suggested `/api/historical/indicesHistory`
  and the niftyindices POST endpoint, both of which failed today (see bottom). Same reliable
  archive host as bhavcopy, no throttle, daily granularity — a strict improvement. **Not a
  spec change** (spec 6.1 said "NSE / niftyindices.com, verify"); recorded here as the
  confirmed endpoint.

## 7. NSE corporate announcements (API)

- **URL:** `https://www.nseindia.com/api/corporate-announcements?index=equities&from_date={DD-MM-YYYY}&to_date={DD-MM-YYYY}`
- **Method:** GET, `Accept: application/json`, `Referer: https://www.nseindia.com/companies-listing/corporate-filings-announcements`. Needs the cookie warm-up and gzip/deflate (not brotli) per the encoding note.
- **Format:** JSON array. Returned **1,563 items** for a 5-day window.
- **Fields (verified):** `an_dt` (e.g. `27-Nov-2026 16:47:01`), `symbol`, `sm_name`, `sm_isin`, `smIndustry`, `desc` (category), `attchmntText` (subject), `attchmntFile` (PDF URL on `nsearchives.nseindia.in`), `attFileSize`, `hasXbrl`, `exchdisstime`, `seq_id`, `sort_date`, `orgid`, `fileSize`.
- **Note:** attachment PDFs are on `nsearchives.nseindia.in` (`.in`, not `.com`). Download only for event types that need fields (spec 6.3).
- **Sample:** `announcements.json`
- **Status:** **works.** Primary event stream.

## 8. NSE financial results (API)

- **URL:** `https://www.nseindia.com/api/corporates-financial-results?index=equities&period=Quarterly`
- **Method:** GET, JSON, `Referer: .../corporate-filings-financial-results`.
- **Format:** JSON array, **3,816 items**.
- **Fields (verified):** `symbol, companyName, isin, industry, consolidated, audited, period, fromDate, toDate, financialYear, relatingTo, filingDate, broadCastDate, exchdisstime, xbrl, resultDetailedDataLink, params, format, indAs, reInd`.
- **Use for SUE:** `xbrl` and `resultDetailedDataLink` give the structured figures; prefer
  XBRL, then parsed tables, then LLM (spec 6.5 / guideline 16).
- **Sample:** `fin_results.json` (truncated to a few rows for the fixture).
- **Status:** **works.**

## 9. NSE corporate actions (API)

- **URL:** `https://www.nseindia.com/api/corporates-corporateActions?index=equities`
- **Method:** GET, JSON, `Referer: .../corporate-filings-actions`.
- **Fields (verified):** `symbol, comp, series, isin, faceVal, subject, exDate, recDate, bcStartDate, bcEndDate, ndStartDate, ndEndDate, caBroadcastDate, ind`.
- **Use:** split/bonus/dividend adjustment. Parse ratios from `subject` text (guideline 16).
  A `&symbol=XXX&from_date=&to_date=` variant narrows by stock/date for backfill.
- **Sample:** `corp_actions.json`
- **Status:** **works.**

## 10. BSE announcements (API) — BLOCKED (Akamai Bot Manager)

- **URLs tried:** `https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?...`
  and `.../AnnGetData/w?...`
- **Result:** HTTP **403 "Access Denied"**. `www.bseindia.com` itself returns 200 and sets
  Akamai cookies `bm_s`, `bm_so`, so this is **not** an IP block. The API host requires the
  Akamai Bot-Manager `_abck` sensor cookie, which is granted only **after a real browser runs
  Akamai's JavaScript sensor and posts telemetry**. A plain HTTP client never obtains it.
- **Two ways through, and why we didn't take them here:**
  1. **Forge the `_abck` sensor payload** — this is defeating an access control; **guideline 16
     forbids it** ("never bypass access controls").
  2. **Browser automation** (Playwright + real Chromium, which runs Akamai's JS the normal way
     and legitimately receives `_abck`). Playwright and Chromium **are installed on this
     machine**, so this route is technically viable — but the build environment's safety
     classifier blocks launching a browser against BSE as "unauthorized access", so it needs
     the user's explicit authorization (a permission rule or a go-ahead) before we can run it.
- **Impact of not having BSE (quantified 2026-11-27):** of 501 Nifty 500 constituents, 498 are
  in NSE's EQ list and the other 3 (EMBASSY, BIRET, BAGMANE) are NSE-listed REITs/InvITs in a
  non-EQ series. So **the event-study universe (Nifty 500) is ~100% NSE-covered — nothing is
  lost there.** BSE adds value only for: (a) BSE-only listed stocks a user might watchlist,
  (b) entity linking by BSE scrip code in news text, (c) redundancy/cross-check. BSE-only
  watchlist stocks still get **media** coverage via Google News RSS (#13).
- **Decision (Phase 0, user-authorized 2026-11-27):** NSE stays the primary stream; **BSE is
  obtained via a Playwright + real-Chromium fetcher** (polite, low-frequency, runs Akamai's JS
  the normal way — no cookie forging). Full fetcher is built in Phase 6.
- **Diagnosis, second pass (2026-11-27 evening, at the user's request).** With a fresh,
  polite client (homepage visited first for the Akamai `bm_s`/`bm_so` cookies, 2 s spacing):
  `www.bseindia.com` → 200; the static BSE bhavcopy (§10b) → 200; one announcements call → 200
  with an empty `{}` body; the next three calls, same cookies, 2.5 s apart → 403. So BSE is
  not banning this network. The API edge accepts or refuses scripted requests by bot-manager
  scoring, and our test bursts earlier in the day made it worse. We stopped there: searching
  for the header combination that scores as "human" is bot-detection evasion (guideline 16).
  We also have no real announcement response body, so a parser would have to guess the field
  names, which the project rules forbid.
- **What we use from BSE instead (legitimate, verified):** the BSE equity bhavcopy (§10b),
  which gives every BSE scrip code with its ISIN. 2,451 NSE securities get their `bse_code`,
  and the 2,675 BSE-only companies enter the security master with BSE codes and names as
  aliases, so entity linking recognises them and they can be watchlisted (media alerts via
  Google News RSS).
- **Ways to obtain BSE announcements that stay within the rules (user's choice):** (a) BSE's
  licensed data products; (b) run `backend/tests/fixtures/phase0/diagnose_bse_params.py` from
  another network or time and send us a real JSON response, so a parser can be written
  against real field names; (c) dual-listed companies file the same disclosure on NSE, which
  we ingest.
- **Verification result (2026-11-27, user-authorized run):** a clean headless Chromium
  (`backend/tests/fixtures/phase0/verify_bse.py`) loaded the announcements page but received
  **no cookies at all** (`_abck` absent) and the API still returned **403**. Akamai detects the
  automated browser and withholds the sensor cookie. Getting past it would require anti-bot
  **evasion** (spoofing `navigator.webdriver`, a stealth plugin, fingerprint patching) — which
  guideline 16 forbids and the environment's classifier blocks. We will not do that.
- **Conclusion:** BSE's announcement API is **not obtainable by polite means** (plain HTTP or a
  plain browser). It stays a documented limitation. Revisit in Phase 6 only via a *legitimate*
  route if one appears — e.g. BSE's official/licensed data feed, or data the user supplies.
  NSE covers the Nifty 500 universe (498/501 EQ-listed; rest are NSE REITs/InvITs), so the core
  deliverable is unaffected; BSE-only watchlist stocks still get media via Google News RSS.
- **Status:** **not obtainable politely — NSE is the stream; BSE is a known limitation
  (LIMITATIONS.md).**

## 10b. BSE equity bhavcopy

- **URL:** `https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{YYYYMMDD}_F_0000.CSV`
- **Method:** GET after loading `https://www.bseindia.com/` (cookies), `Referer: https://www.bseindia.com/`.
- **Format:** plain CSV in the same UDiFF layout as NSE's (`TradDt, BizDt, Sgmt, Src, FinInstrmTp,
  FinInstrmId, ISIN, TckrSymb, SctySrs, …`). `FinInstrmId` is the BSE scrip code (RELIANCE =
  500325), `SctySrs` the BSE group (A, B, T, X, …). 5,126 stock rows on 2026-11-26.
- **Coverage vs NSE:** 2,448 ISINs also on NSE's EQ list, 2,678 BSE-only; 498 of 501 Nifty 500
  members have a BSE code.
- **Use:** BSE side of the security master (weekly refresh in `backfill-securities`). Prices for the
  study stay NSE-only.
- **Sample:** `bse_bhavcopy_20261126.csv` (trimmed to 201 real rows for the test fixture).

## Quirks found during the full backfill (2020-10-08 → 2026-11-27)

- **Delivery file served as Excel:** `sec_bhavdata_full_08082022.csv` is an `.xlsx` workbook
  (ZIP magic bytes) despite its name. The content validator refuses to cache it as CSV, so that
  day has no delivery %. It is one of 2 days without delivery data in 1,523; it's recorded here
  rather than adding an Excel parser.
- **Same-day split + bonus:** e.g. BAJFINANCE 2025-06-16 (Bonus 4:1 + split Rs 2 → Re 1,
  combined ×10). The adjuster matches the product of same-day factors to the observed jump;
  covered by a real-data test (`tests/test_known_split.py`).
- **Attachments as ZIP:** some announcement attachments are ZIP archives of PDFs; the text
  extractor reads the PDFs inside.
- **U+FFFD in announcement text:** NSE's JSON has replacement characters where a non-breaking
  space was mis-encoded upstream; they are normalised to spaces at parse time (raw files untouched).

## 10c. BSE corporate announcements — official RSS feed (works, 2026-11-28)

- **URL:** `https://www.bseindia.com/data/xml/announcements.aspx`, listed on BSE's own RSS page
  (`https://www.bseindia.com/rss-feed`, "Corporate Announcements RSS"), published by BSE for feed readers.
  Sibling feeds on the same page: `FinancialResultsFeed.aspx`, `BoardMeetingsFeed.aspx`,
  `CorpActionFeed.aspx`, `InsiderTradingFeed.aspx` (all `/data/XML/`).
- **Method:** one plain GET (after loading the BSE home page, as for the bhavcopy). No bot-manager cookie
  is involved; this is the channel BSE publishes for automated readers, so it stays within guideline 16.
- **Format:** RSS 2.0. Each `<item>`: `<title>` "Company Name Ltd (544367)", `<scripcode>`, `<description>`
  (the subject line), `<link>` (attachment PDF under `xml-data/corpfiling/AttachLive/`), `<pubDate>`
  "28-Nov-2026 00:43:08" (IST, no offset). Real capture: `tests/fixtures/phase0/bse_announcements_rss_20261128.xml`.
- **Coverage:** the latest ~50 items only, so the worker reads it every minute from 07:00 to 23:59 IST.
  Debt and non-equity scrip codes (97xxxx, 95xxxx, …) do not map to an equity in the security master and are
  skipped (39 of 49 in the first capture). History is not available from this feed; dual-listed companies
  file the same disclosure on NSE, which the backfill covers, and story fusion merges the two copies
  (same company, same event type, same event day).
- **Typing:** the subject goes through the same rules as NSE filings: 48 of 49 subjects in the capture
  were typed by a rule.
- **Status:** **works** (live). The JSON API (§10) stays blocked; this feed replaces it for live use.

## 11. GDELT DOC 2.0

- **URL:** `https://api.gdeltproject.org/api/v2/doc/doc?query=%22<phrase>%22%20sourcecountry:IN&mode=ArtList&format=json&maxrecords=10&timespan=3d`
- **Query syntax:** parentheses allowed **only** around OR'd terms; quote multi-word phrases.
- **Rate limit:** **one request per 5 seconds**, strictly enforced (429 with a plain-text
  message otherwise, and repeated violations extend the cooldown). The endpoint and query
  were confirmed reachable today; the worker must space calls ≥5 s with backoff.
- **Historical range:** to confirm in Phase 6 (GDELT DOC typically ~last 3 months; older
  backfill needs the GKG/Events raw files — spec 6.1 notes this fallback).
- **Status:** **works, rate-limited.** No sample captured cleanly today (our test burst
  tripped the limiter); re-capture in Phase 6 with proper spacing.

## 12. Media RSS feeds (live)

All returned HTTP 200 with valid RSS/items today:

| Feed | URL | Items |
|---|---|---|
| ET Markets | `https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms` | ~50 |
| Moneycontrol business | `https://www.moneycontrol.com/rss/business.xml` | ~15 |
| Livemint markets | `https://www.livemint.com/rss/markets` | ~35 |
| Business Standard markets | `https://www.business-standard.com/rss/markets-106.rss` | ~35 |
| BusinessLine markets | `https://www.thehindubusinessline.com/markets/feeder/default.rss` | ~60 |

- Store only derived fields + link + snippet ≤ 300 chars (non-negotiable 7). Prefer RSS
  `pubDate` for timing.
- **Samples:** `et_markets.xml`, `moneycontrol_business.xml`, `livemint_markets.xml`, `business_standard_markets.xml`, `businessline_markets.xml`.
- **Status:** **works.**

## 13. Google News RSS (per watchlist stock)

- **URL:** `https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en`
- Returned ~100 items for `Reliance Industries NSE`. **Unofficial endpoint** — one query per
  watchlist stock, ≤ every 30 min, deduped against stories already seen (spec 6.10). May
  change or stop (LIMITATIONS.md).
- **Sample:** `google_news_rss_reliance.xml`
- **Status:** **works (unofficial).**

## 14. RBI (RSS)

- Press releases: `https://www.rbi.org.in/pressreleases_rss.xml` (10 items).
- Notifications: `https://www.rbi.org.in/notifications_rss.xml` (10 items).
- **Samples:** `rbi_press_releases.xml`, `rbi_notifications.xml`
- **Status:** **works.**

## 15. SEBI press releases (AJAX listing)

- **URL:** `POST https://www.sebi.gov.in/sebiweb/ajax/home/getnewslistinfo.jsp`
  with form fields `nextValue=1, next=n, sid=1, ssid=6, smid=0, sText=Press Releases, …`,
  `X-Requested-With: XMLHttpRequest`, `Referer: .../HomeAction.do?doListing=yes&sid=1&ssid=6&smid=0`.
- Returns an HTML fragment listing (26 `<tr>` rows, pagination via `nextValue`, document
  links to `/legal/...` and `/media/...`). The plain landing-page URL in the spec is **not**
  machine-readable; this AJAX endpoint is.
- **Sample:** `sebi_pressreleases.html`
- **Status:** worked in Phase 0. During the 2026-11-27/28 build, `www.sebi.gov.in` did not resolve from this network: DNS timed out, also through 8.8.8.8.
- **Fallback (live and backfill), Google News RSS with `site:sebi.gov.in`:**
  - Queries: `circular`, `press release`, `order`, and the bare site query.
  - What it returns: SEBI's own titles and dates, each linking to the original on sebi.gov.in.
  - What is kept: items are stored as source `sebi`, group regulator. Static site pages (login, "About Us", tenders and the like) are dropped by a title filter.
  - When it runs: `backfill-sebi` switches to it when page 1 of the listing fails. The worker's 30-minute news cycle uses it while the direct listing is failing, so the two never double-store a release.
  - Yield: 55 SEBI documents from 2025-12 to 2026-11, including enforcement and settlement orders, circulars, board-meeting decisions and investor cautions.

## 16. PIB (RSS)

- **URL:** `https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3` (20 items).
- **Sample:** `pib.xml`
- **Status:** **works.** `Regid`/`ModId` select ministry/region; map relevant ones in Phase 6.

---

## Endpoints that did NOT work today (kept for the record)

- **NSE `/api/historical/indicesHistory`** — consistent HTTP **503** block-page today for
  both `NIFTY 500` and `NIFTY 50`, even with a warmed session. **Superseded by #6**
  (`ind_close_all_*`), which is more robust (static archive, daily files, no throttle).
- **niftyindices.com `Backpage.aspx/getHistoricaldatatabletoString`** (POST) — returned the
  HTML page, not JSON; needs an ASP.NET viewstate/session we did not establish. Also
  superseded by #6.
- **GDELT** when called faster than 1/5 s — 429 (expected; see #11).

## Groq models — confirmed via `client.models.list()` on 2026-11-27

11 models are available to the provided key. Names below are from the live API, not memory
(guideline 01 §5). The app resolves the model at runtime and must not assume any `llama-3.x`
model — **those are not on this key.**

| Model id | Context | Role in this project |
|---|---|---|
| `openai/gpt-oss-20b` | 131072 | **Default cascade model** — event typing fallback, field extraction, sector tagging, teacher labelling, alert explanation text. Fast/cheap. |
| `openai/gpt-oss-120b` | 131072 | **Escalation** for low-confidence / hard cases (entity disambiguation, ambiguous extraction). |
| `qwen/qwen3.8-27b` | 131072 | Alternate/robustness check. |
| `meta-llama/llama-prompt-guard-2-86m` / `-22m` | 512 | Screen untrusted filing/news text for prompt-injection before it reaches a prompt (guideline 01 §9). |
| `openai/gpt-oss-safeguard-20b` | 131072 | Available safety classifier (optional). |
| `allam-2-7b` | 4096 | Not relevant (Arabic). |
| `canopylabs/orpheus-*` (2) | 4000 | TTS — not used. |
| `whisper-large-v3` / `-turbo` | 448 | Speech-to-text — not used (announcements carry a `voiceUrl`, out of scope). |

### Limits on this key (read from response headers, 2026-11-27)

Identical for `openai/gpt-oss-20b` and `openai/gpt-oss-120b` (limits are per model):

| Header | Value | Meaning |
|---|---|---|
| `x-ratelimit-limit-requests` | 1000 | requests per day (RPD) |
| `x-ratelimit-limit-tokens` | 8000 | tokens per minute (TPM) |
| `x-ratelimit-reset-requests` | e.g. `1m26.4s` | time until the request budget refills |
| `x-ratelimit-reset-tokens` | e.g. `2.467s` | time until the token budget refills |

The client reads these headers on every response and adjusts its limiter; the numbers above
are not hard-coded as truths.

### Model choice (guideline 13)

| Config | Model | Why |
|---|---|---|
| `GROQ_MODEL_FAST` | `qwen/qwen3.8-27b` | Classification, disambiguation, teacher labels. Returned a valid JSON label in **7 completion tokens** (gpt-oss-20b: 58, or 24 with `reasoning_effort="low"`), so the 8k TPM budget goes much further. |
| `GROQ_MODEL_STRONG` | `openai/gpt-oss-120b`, `reasoning_effort="low"` | Field extraction and sector tagging, where reasoning over the filing text matters. |

Both accept `response_format={"type": "json_object"}` (verified). `reasoning_effort` is
accepted by the gpt-oss models (verified on gpt-oss-20b).

Free-tier rate limits apply per guideline 13; the cascade keeps most items on rules + the
trained model and sends only hard cases to Groq. `LLM_MOCK=1` makes everything run offline.
