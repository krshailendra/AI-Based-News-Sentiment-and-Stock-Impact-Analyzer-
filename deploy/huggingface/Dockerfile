# Hugging Face Space (Docker SDK): API + worker + dashboard in one container, on port 7860.
# The Space repo holds only this file, start.sh and README.md; the code is cloned from GitHub at build
# time, and the trained classifiers are downloaded from the GitHub release named in MODELS_URL.
ARG REPO=https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-.git
ARG REF=main

FROM node:22-alpine AS web
ARG REPO
ARG REF
RUN apk add --no-cache git && git clone --depth 1 --branch "$REF" "$REPO" /src
WORKDIR /src/frontend
# same-origin: the dashboard calls the API on the address it was loaded from.
# The key is a public demo key: anything built into a browser bundle is visible to its users.
RUN npm ci && VITE_API_URL=same-origin VITE_API_KEY=public-demo VITE_USER_ID=demo npm run build

FROM python:3.13-slim
ARG REPO
ARG REF
ARG MODELS_URL=https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-/releases/download/models-v1
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/models/.hf-cache \
    DATABASE_URL=sqlite:////app/data/arihant.sqlite \
    SEED_DIR=/app/data/seed \
    STATIC_DIR=/app/web \
    API_KEY=public-demo \
    FRONTEND_ORIGIN=https://huggingface.co

RUN apt-get update && apt-get install -y --no-install-recommends git libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 1000 app
RUN git clone --depth 1 --branch "$REF" "$REPO" /app && chown -R app /app
USER app
WORKDIR /app
RUN pip install --user -r requirements.txt
ENV PATH=/home/app/.local/bin:$PATH

WORKDIR /app/backend
# trained classifiers (checksums verified against models/manifest.json) and the search embedder
RUN python -c "from pipeline.model_dist import fetch_models; print(fetch_models('$MODELS_URL'))" \
 && python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5')"
COPY --from=web --chown=app /src/frontend/dist /app/web
COPY --chown=app start.sh /app/start.sh

EXPOSE 7860
CMD ["sh", "/app/start.sh"]
