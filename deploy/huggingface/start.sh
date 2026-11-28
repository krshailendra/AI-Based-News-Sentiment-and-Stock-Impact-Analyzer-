#!/bin/sh
# Start-up for the single-container deployment: load the seed and migrate, start the live worker in
# the background, then serve the API and the dashboard on port 7860.
set -e
cd /app/backend

# Real LLM calls when the GROQ_API_KEY secret is set; offline mock mode otherwise.
if [ -n "$GROQ_API_KEY" ]; then export LLM_MOCK=0; else export LLM_MOCK=1; fi
# Webhook signing secrets derive from this key; set WEBHOOK_MASTER_KEY as a Space secret.
export WEBHOOK_MASTER_KEY="${WEBHOOK_MASTER_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"

python -m pipeline.bootstrap true          # copies the seed into an empty data folder, runs migrations
python -m worker &                         # live polling every 5 min, prices every evening, catch-up at start
exec uvicorn app.main:app --host 0.0.0.0 --port 7860
