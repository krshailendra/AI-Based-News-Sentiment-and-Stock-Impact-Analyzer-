---
title: News Impact Analyzer
emoji: 📈
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
short_description: NSE/BSE news sentiment and stock impact engine
---

# News Impact Analyzer (live deployment)

Reads NSE/BSE company filings, Indian business news and RBI/SEBI releases, measures how stocks moved after
similar past news, and raises stock-wise alerts with relevance and confidence scores.

- Dashboard: this Space's address. API docs: `/docs` (send `X-API-Key: public-demo`).
- Source code and local setup: https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-

Space secrets (Settings → Variables and secrets):

| Secret | Purpose |
|---|---|
| `GROQ_API_KEY` | Real LLM calls; without it the LLM runs in offline mock mode |
| `WEBHOOK_MASTER_KEY` | Signing key for webhook secrets (a random one is generated per start otherwise) |

Not investment advice.
