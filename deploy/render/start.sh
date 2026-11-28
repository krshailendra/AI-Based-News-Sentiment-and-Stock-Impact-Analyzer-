#!/bin/sh
# Lite container start-up: load the seed and migrate, then one process serves the API and the dashboard
# and runs the worker's schedule (WORKER_IN_API=1). Render sets PORT.
set -e
cd /app/backend
if [ -n "$GROQ_API_KEY" ]; then export LLM_MOCK=0; else export LLM_MOCK=1; fi
export WEBHOOK_MASTER_KEY="${WEBHOOK_MASTER_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"
python -m pipeline.bootstrap true          # copies the seed into an empty data folder, runs migrations
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}" --workers 1
