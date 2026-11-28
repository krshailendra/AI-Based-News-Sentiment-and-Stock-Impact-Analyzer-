# Event study (phase6): fused stories, filings and media

Generated 2026-11-28 07:00 UTC. Unit: story-company pair (one row per story and company, however many documents the story has). Direct mentions with relevance >= 0.5; sector-exposed stocks are reported separately. Only stories whose 48 h coverage window has closed. Market model vs Nifty 500 over [-250, -30]; confounded pairs excluded (`n incl.` in the Phase 3 report shows counts with them). 95% bootstrap CIs (2,000 resamples).

**Coverage is an ex-post label**: it is known only after the 48 h window closes, so these tables describe history; the live system cannot know a story's coverage when an alert fires.

Stories by coverage (all, before the Nifty 500 / relevance filters): both_filing_first 921, both_media_first 152, filing_only 130,301, media_only 7,998.

Pairs studied: 51,613; excluded: short_history 1,681.

## Filings vs media: CAR[0,+1] by event type and coverage

| Event type | filing_only | both_filing_first | both_media_first | media_only |
|---|---|---|---|---|
| management_change | -0.04% [-0.12, +0.05] (n=5,296) | -0.21% [-1.42, +1.13] (n=36) | +0.69% [-1.52, +2.48] (n=5) | -1.40% [-5.23, +1.67] (n=3) |
| results | -0.31% [-0.51, -0.11] (n=3,115) | +0.04% [-1.16, +1.32] (n=107) | +1.99% [-1.44, +4.77] (n=20) | -0.07% [-0.54, +0.40] (n=192) |
| untyped | n/a (0) | n/a (0) | n/a (0) | -0.06% [-0.16, +0.04] (n=3,370) |
| credit_rating | +0.19% [+0.06, +0.32] (n=2,076) | -0.31% [-1.31, +0.63] (n=33) | -0.79% [-2.03, +0.48] (n=12) | +0.54% [-0.67, +2.05] (n=10) |
| acquisition | +0.31% [+0.18, +0.44] (n=2,024) | +0.92% [-0.39, +2.45] (n=47) | -0.78% [-2.67, +1.05] (n=5) | +0.06% [-1.41, +1.36] (n=19) |
| regulatory_action | -0.01% [-0.14, +0.14] (n=1,298) | +0.45% [-1.00, +1.85] (n=17) | +2.48% [-0.69, +6.67] (n=4) | +0.14% [-0.77, +1.08] (n=13) |
| fundraise | -0.02% [-0.26, +0.21] (n=857) | +1.09% [-0.05, +2.47] (n=22) | -1.87% [-3.65, -0.35] (n=7) | -0.30% [-1.21, +0.64] (n=53) |
| order_win | +0.90% [+0.66, +1.16] (n=890) | +0.81% [-0.41, +2.10] (n=27) | +1.31% [-0.02, +2.64] (n=2) | -0.04% [-1.40, +1.35] (n=7) |
| litigation | +0.08% [-0.19, +0.37] (n=619) | +0.11% [-1.49, +2.18] (n=4) | n/a (0) | -0.85% [-2.50, +0.59] (n=8) |
| dividend | +0.05% [-0.28, +0.38] (n=442) | +0.45% [-1.01, +2.12] (n=5) | n/a (0) | +0.29% [-0.16, +0.77] (n=125) |
| merger | +0.18% [-0.15, +0.50] (n=511) | +2.66% [-1.26, +7.00] (n=10) | +1.01% [-0.42, +2.44] (n=2) | +3.97% [-0.96, +13.01] (n=3) |
| guidance_update | +0.04% [-0.31, +0.41] (n=457) | -1.09% [-3.27, +1.10] (n=11) | -5.95% n/a (n=1) | -0.27% [-1.44, +0.90] (n=17) |
| capex_expansion | +0.30% [-0.00, +0.59] (n=368) | -2.60% [-5.24, -0.24] (n=6) | +1.90% n/a (n=1) | +0.91% [-0.93, +2.70] (n=5) |
| divestment | +0.30% [-0.11, +0.75] (n=185) | +2.36% [+0.07, +4.65] (n=2) | n/a (0) | -2.96% [-6.24, +0.45] (n=3) |
| insider_trade | +0.11% [-0.44, +0.73] (n=179) | n/a (0) | n/a (0) | +0.14% [-2.21, +2.50] (n=2) |
| buyback | +0.15% [-0.33, +0.62] (n=146) | +1.08% [-0.81, +3.06] (n=3) | +0.47% [-0.39, +1.33] (n=2) | +1.14% [+1.04, +1.24] (n=2) |
| operational_disruption | -0.10% [-0.71, +0.48] (n=144) | -0.57% [-2.96, +1.39] (n=3) | n/a (0) | -0.38% n/a (n=1) |
| board_meeting_notice | -0.47% [-0.90, -0.01] (n=105) | n/a (0) | n/a (0) | n/a (0) |
| bonus_split | -0.42% [-1.48, +0.62] (n=63) | -0.95% n/a (n=1) | n/a (0) | -4.44% n/a (n=1) |
| pledge | +0.32% [-0.47, +1.15] (n=43) | n/a (0) | n/a (0) | +2.75% [+0.41, +6.74] (n=4) |
| auditor_resignation | -0.12% [-1.36, +0.91] (n=17) | n/a (0) | n/a (0) | n/a (0) |
| macro_policy | n/a (0) | n/a (0) | n/a (0) | -2.25% [-3.95, -0.93] (n=7) |
| **pooled** | +0.05% [-0.00, +0.10] (n=18,835) | +0.27% [-0.24, +0.84] (n=334) | +0.46% [-0.91, +1.58] (n=61) | -0.05% [-0.14, +0.04] (n=3,845) |

## Did the market move before the disclosure? (both_media_first)

For stories where media came first, the reaction is measured from the story's day 0 (first article) and from the filing's own day 0. A pre-filing drift that is clearly non-zero, next to a small filing-day CAR, means prices moved on the news before the official disclosure.

Median media lead: 1,641 minutes.

| Measured from | Pre-drift [-5,-1] | CAR[0,+1] |
|---|---|---|
| story day 0 (first article) | -1.25% [-2.14, -0.36] (n=61) | +0.46% [-0.91, +1.58] (n=61) |
| filing day 0 | -0.31% [-1.32, +0.76] (n=61) | -0.08% [-1.49, +1.12] (n=60) |

## CAR[0,+1] by event type and day-0 sentiment

Day-0 sentiment uses only documents seen before the reaction starts (see stories.py). Until the trained sentiment model is installed this is the uncalibrated lexicon fallback.

| Event type | positive | neutral | negative |
|---|---|---|---|
| management_change | +0.23% [-0.43, +0.92] (n=94) | -0.02% [-0.10, +0.08] (n=4,795) | -0.29% [-0.57, -0.01] (n=437) |
| results | +0.78% [-0.00, +1.63] (n=96) | -0.32% [-0.51, -0.13] (n=3,308) | -0.19% [-2.58, +1.96] (n=8) |
| untyped | -0.16% [-0.39, +0.07] (n=630) | -0.04% [-0.16, +0.07] (n=2,433) | -0.06% [-0.35, +0.25] (n=280) |
| credit_rating | +0.04% [-0.64, +0.72] (n=25) | +0.17% [+0.04, +0.30] (n=2,057) | +0.74% [-0.71, +2.68] (n=13) |
| acquisition | +0.38% [+0.24, +0.52] (n=1,484) | +0.18% [-0.07, +0.44] (n=573) | -0.19% [-1.76, +1.23] (n=18) |
| regulatory_action | +0.02% [-0.35, +0.38] (n=175) | -0.11% [-0.31, +0.08] (n=615) | +0.14% [-0.12, +0.39] (n=538) |
| fundraise | +0.11% [-0.42, +0.63] (n=167) | -0.05% [-0.31, +0.20] (n=746) | -0.65% [-1.67, +0.44] (n=19) |
| order_win | +1.00% [+0.75, +1.27] (n=830) | +0.18% [-0.60, +0.98] (n=77) | -1.64% [-2.90, -0.46] (n=13) |
| litigation | +0.88% [-0.29, +2.23] (n=18) | -0.28% [-0.79, +0.27] (n=167) | +0.18% [-0.15, +0.52] (n=443) |
| dividend | +0.16% [-0.12, +0.46] (n=531) | -0.44% [-1.07, +0.19] (n=35) | +0.15% [-2.94, +3.64] (n=4) |
| merger | +1.62% [+0.26, +3.20] (n=36) | +0.03% [-0.31, +0.37] (n=462) | +1.37% [+0.12, +2.80] (n=23) |
| guidance_update | +0.61% [-0.73, +1.92] (n=21) | +0.01% [-0.35, +0.37] (n=459) | -4.24% [-5.72, -2.76] (n=4) |
| capex_expansion | +0.26% [-0.06, +0.56] (n=345) | +0.28% [-0.47, +1.07] (n=31) | +0.95% [+0.60, +1.31] (n=4) |
| divestment | +0.82% [-0.14, +1.82] (n=28) | +0.24% [-0.22, +0.76] (n=156) | -1.51% [-2.35, -0.65] (n=6) |
| insider_trade | -4.50% n/a (n=1) | +0.15% [-0.39, +0.74] (n=178) | -1.17% [-3.55, +1.21] (n=2) |
| buyback | +0.17% [-0.30, +0.66] (n=147) | +0.51% [-0.43, +1.66] (n=6) | n/a (0) |
| operational_disruption | -0.92% [-3.63, +1.76] (n=12) | +1.03% [-0.53, +3.24] (n=12) | -0.14% [-0.75, +0.52] (n=124) |
| board_meeting_notice | +0.06% [-0.89, +1.01] (n=23) | -0.60% [-1.12, -0.10] (n=79) | -0.36% n/a (n=1) |
| bonus_split | -1.26% [-2.30, -0.27] (n=19) | -0.16% [-1.61, +1.19] (n=46) | n/a (0) |
| pledge | +0.65% [-0.63, +2.11] (n=7) | +0.98% [-0.07, +2.09] (n=26) | -0.38% [-1.91, +1.57] (n=14) |
| auditor_resignation | n/a (0) | n/a (0) | -0.12% [-1.36, +0.91] (n=17) |
| macro_policy | -3.79% [-7.13, -1.33] (n=3) | -0.77% [-1.60, -0.18] (n=3) | n/a (0) |

## Direct mentions vs sector exposure

| Link | CAR[0,+1] | CAR[0,+5] |
|---|---|---|
| direct | +0.04% [-0.01, +0.08] (n=23,075) | -0.03% [-0.10, +0.04] (n=22,944) |
| sector_exposed | +0.14% [-0.24, +0.52] (n=238) | +0.54% [-0.15, +1.22] (n=238) |

## media_only stories by timestamp precision

GDELT `seendate` is an upper bound on publish time, so approximate-time stories are reported apart.

| Time precision | CAR[0,+1] | Pre-drift |
|---|---|---|
| exact (RSS pubDate) | -0.06% [-0.23, +0.10] (n=1,308) | -0.52% [-0.76, -0.29] (n=1,309) |
| approximate | -0.04% [-0.16, +0.06] (n=2,537) | +0.42% [+0.21, +0.62] (n=2,537) |

## Sector scope: macro and regulatory stories (sectoral index minus Nifty 500)

Macro events hit several sectors on the same day; read these as a cross-section of that day, not as independent observations.

| Event type | All | positive | negative |
|---|---|---|---|
| acquisition | -0.45% [-0.77, -0.07] (n=8) | n/a (0) | n/a (0) |
| bonus_split | +0.59% [+0.42, +0.77] (n=2) | n/a (0) | n/a (0) |
| credit_rating | -0.03% n/a (n=1) | n/a (0) | n/a (0) |
| dividend | +1.19% [+0.79, +1.59] (n=2) | n/a (0) | n/a (0) |
| fundraise | +0.42% [-0.26, +0.99] (n=9) | -0.38% [-1.21, +0.46] (n=2) | n/a (0) |
| litigation | -0.25% n/a (n=1) | n/a (0) | n/a (0) |
| macro_policy | +0.36% n/a (n=1) | n/a (0) | n/a (0) |
| merger | -0.36% [-1.05, +0.47] (n=7) | n/a (0) | n/a (0) |
| operational_disruption | +0.65% n/a (n=1) | n/a (0) | n/a (0) |
| order_win | -0.57% [-1.10, -0.05] (n=4) | n/a (0) | n/a (0) |
| regulatory_action | -0.22% [-0.33, -0.11] (n=2) | n/a (0) | n/a (0) |
| results | +0.07% [-0.38, +0.53] (n=29) | n/a (0) | -0.78% [-1.51, -0.05] (n=2) |
| untyped | -0.15% [-0.32, +0.00] (n=153) | -0.72% [-2.19, +0.55] (n=4) | -0.46% [-1.49, +0.49] (n=3) |

## Phase 3 (filing = story) vs Phase 6 (fused stories): CAR[0,+1]

| Event type | Phase 3 | Phase 6 |
|---|---|---|
| management_change | +0.05% [-0.01, +0.11] (n=17,307) | -0.04% [-0.12, +0.05] (n=5,340) |
| results | -1.02% [-1.11, -0.94] (n=20,332) | -0.27% [-0.46, -0.08] (n=3,434) |
| untyped | n/a (0) | -0.06% [-0.16, +0.04] (n=3,370) |
| credit_rating | +0.11% [+0.02, +0.20] (n=6,447) | +0.18% [+0.04, +0.31] (n=2,131) |
| acquisition | +0.51% [+0.40, +0.62] (n=4,421) | +0.32% [+0.19, +0.46] (n=2,095) |
| regulatory_action | +0.03% [-0.09, +0.15] (n=3,422) | +0.01% [-0.14, +0.15] (n=1,332) |
| fundraise | +0.35% [+0.18, +0.51] (n=2,974) | -0.03% [-0.25, +0.20] (n=939) |
| order_win | +1.63% [+1.45, +1.80] (n=2,884) | +0.89% [+0.65, +1.14] (n=926) |
| litigation | -0.04% [-0.21, +0.15] (n=2,470) | +0.07% [-0.20, +0.34] (n=631) |
| dividend | +0.49% [+0.24, +0.75] (n=1,213) | +0.10% [-0.18, +0.38] (n=572) |
| merger | +0.26% [+0.04, +0.49] (n=1,791) | +0.25% [-0.09, +0.60] (n=526) |
| guidance_update | +0.74% [+0.47, +1.02] (n=1,274) | -0.01% [-0.36, +0.35] (n=486) |
| capex_expansion | +1.03% [+0.79, +1.27] (n=1,096) | +0.27% [-0.01, +0.54] (n=380) |
| divestment | +0.28% [-0.14, +0.72] (n=476) | +0.27% [-0.15, +0.70] (n=190) |
| insider_trade | +0.43% [+0.17, +0.69] (n=971) | +0.11% [-0.47, +0.67] (n=181) |
| buyback | +0.18% [-0.09, +0.43] (n=504) | +0.19% [-0.30, +0.65] (n=153) |
| operational_disruption | -0.57% [-0.90, -0.24] (n=503) | -0.11% [-0.67, +0.47] (n=148) |
| board_meeting_notice | +0.01% [-0.33, +0.37] (n=579) | -0.47% [-0.90, -0.01] (n=105) |
| bonus_split | -0.59% [-1.30, +0.13] (n=255) | -0.49% [-1.55, +0.48] (n=65) |
| pledge | -0.46% [-1.06, +0.15] (n=180) | +0.53% [-0.27, +1.41] (n=47) |
| auditor_resignation | +0.56% [-0.47, +1.69] (n=70) | -0.12% [-1.36, +0.91] (n=17) |
| macro_policy | n/a (0) | -2.25% [-3.95, -0.93] (n=7) |

Groupings tested: 22 event types x 4 coverage groups x 3 sentiment labels, plus link kind, timestamp precision and sector scope. With this many comparisons some intervals will exclude zero by chance; they are descriptive evidence, not significance tests.
