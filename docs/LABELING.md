# Labelling the gold sets

The gold sets are the only data the evaluation numbers are computed on. They must be **your** judgement, not the LLM's. The tool shows a suggestion on some tasks; accept it only if you agree.

## How the current gold sets were produced (2026-11-28)

At the project owner's request, all seven queues (1,483 items) were labelled by an AI annotator (a large language model) instead of a person. Every decision is stored with `labeler: "llm-annotator (AI annotator)"`, and every evaluation report repeats that in `annotators` and `gold_note`. The annotator worked from views that hid the system's pre-labels, rule labels, predicted entities, fusion similarity and relevance scores, so it was not anchored on the outputs being measured. It followed the conventions written below, plus these, applied consistently:

- **Events:** a filing that approves financial results is `results` even if it also declares a dividend; monthly/quarterly business updates are `none` (the taxonomy has no such type); SAST and PIT disclosures are `insider_trade`; annual "no encumbrance" declarations (SAST 31(4)) are `routine`; ESG ratings are `none`, not `credit_rating`; schemes of arrangement and demergers are `merger`. Items whose excerpt was unreadable were skipped (5).
- **Fields:** `counterparty` is the target (acquisition), the buyer (divestment) or the other merging company (merger); foreign-currency considerations are left empty (the schema stores rupees).
- **Sentiment:** from the target company's shareholders' point of view; new bonus/split/buyback approvals are positive, procedural steps of them (allotment, record date, extinguishment) neutral; the company's own statutory auditor resigning is negative, a subsidiary's is neutral.
- **Sector:** single-company news is `not_affected` for the sector even when the company belongs to it.
- **Relevance:** a company's own filing is `strongly_affected` whatever the event size; a link created by a name or ticker mix-up is `not_affected`.

Treat these labels as an independent second opinion, not human ground truth. Before the numbers are used for a decision, a person should re-label a random sample (for example 50 items per task, using this tool: delete the AI decisions for those item ids from `data/gold/<task>.jsonl` first) and report the agreement.

## Start the tool

From the repo root:

```
.venv\Scripts\python labeling\server.py        # Windows
.venv/bin/python labeling/server.py            # macOS / Linux
```

Then open <http://127.0.0.1:8650>. (Port 8650 avoids the ranges Windows reserves once WSL/Docker is installed; set `LABELING_PORT` to change it.)

Every decision is saved straight away to `data/gold/<task>.jsonl`. You can stop at any time and continue later; the tool resumes at the first unlabelled item.

## Keys

| Key | Action |
|---|---|
| `1`–`9`, `a`… | pick an option (the key is shown on each button) |
| `Enter` | save and go to the next item (also works while typing in a field) |
| `S` | skip (use for broken or unreadable items; skipped items are left out of the metrics) |
| `U` | undo the last decision |

## The seven tasks

Do them in this order: the first two feed the trained models' evaluation and need the most items.

| Task | Items | What you decide |
|---|---:|---|
| **events** | 450 (300 filings + 150 media/regulator) | The financial event type of the document. "Rules said …" shows what the keyword rules chose; *suggested* is the LLM's guess. Pick `routine` for procedural filings (trading window, newspaper ads, duplicate share certificates), `none` if no event type fits. For acquisitions, mergers, divestments and management changes, check the **fields** below the options too: fix wrong values, clear values the text doesn't state. |
| **sentiment** | 300 (190 filings + 110 media/regulator) | Is the news good, bad or neutral **for the highlighted company** (yellow `<t>` mark), from a shareholder's point of view? Routine disclosures are neutral. A good result for a competitor is not positive for the target. |
| **entities** | 200 | Edit the list so it holds exactly the NSE symbols of the listed Indian companies the text mentions, comma-separated. Remove wrong links, add missed ones, leave it empty if none. Then Enter. (Search a symbol on nseindia.com if unsure.) |
| **sector** | 100 | Would listed companies in the shown sector be affected by this macro / regulatory / sector news, and which way? `not_affected` if the text gives no concrete reason. Type sectors the system missed in the field, if any. |
| **fusion** | 200 pairs | Are documents A and B about the **same underlying event** (e.g. a filing and the news article about it)? Two different events of the same company are `different_story`. No suggestion is shown on purpose. |
| **relevance** | 100 | How affected is the shown stock by the story? `strongly` = the story is mainly about it or directly changes its business; `somewhat` = indirect (peer, supplier, sector move); `not_affected`. The system's score is hidden on purpose. |
| **search** | 133 | Would someone who typed the shown query want this document? `relevant` / `not_relevant`. |

Rough time: 5–10 seconds an item once you're in the rhythm, so about 3–4 hours in total. If you're short on time, the minimum useful amount is **events and sentiment, test split first**. The meta line above each document shows `split: test` or `split: dev`. Test items are what EVALUATION.md reports; dev items are used by the notebooks and to tune the story-fusion threshold.

## Rules that keep the numbers honest

- Judge from the text shown, not from what you know happened to the stock afterwards.
- Don't look at the dashboard's predictions for the same item while labelling.
- When unsure, pick your best reading and move on. Use skip only for items that are broken.
- One person, one pass. If you change your mind, use undo, or just relabel later: the latest decision per item wins.

## After labelling

From `backend/`:

```
python -m pipeline.cli export-training-data     # removes gold items from training data, writes gold dev files
python -m pipeline.cli evaluate --task all       # writes data/reports/eval_<task>.json
```

Then send me the output (or ask me to update `docs/EVALUATION.md` from `data/reports/`). Re-run the notebooks after the export if you want their gold-dev cell to report numbers too.
