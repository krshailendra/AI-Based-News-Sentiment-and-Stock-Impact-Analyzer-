# Online-snapshot image for free 512 MB hosts (Render free tier): the API and the dashboard in one process,
# serving the real seed data. No live worker and no PyTorch/transformer models (LITE_MODE=1); see README
# "Live demo". The full live app is docker-compose.yml at the repository root.
# Build from the repository root:  docker build -f deploy/render/Dockerfile .

FROM node:22-alpine AS web
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# same-origin: the dashboard calls the API on the address it was served from. The key is a public demo
# key: anything built into a browser bundle is visible to its users.
RUN VITE_API_URL=same-origin VITE_API_KEY=public-demo VITE_USER_ID=demo npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    LITE_MODE=1 \
    DATABASE_URL=sqlite:////app/data/arihant.sqlite \
    SEED_DIR=/app/data/seed \
    STATIC_DIR=/app/web \
    API_KEY=public-demo \
    MALLOC_ARENA_MAX=2
# libgomp1: OpenMP runtime for LightGBM (impact model)
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
# everything except PyTorch and the transformer libraries (about 1.5 GB, and too big for 512 MB of RAM)
RUN grep -v -E '^(--extra-index-url|torch|transformers|sentencepiece|sentence-transformers|pytest|ruff)' \
        requirements.txt > requirements-lite.txt \
 && pip install -r requirements-lite.txt
COPY backend/ /app/backend/
COPY data/seed/ /app/data/seed/
COPY --from=web /src/dist /app/web
COPY deploy/render/start.sh /app/start.sh
RUN useradd --create-home --uid 1000 app && chown -R app /app
USER app
WORKDIR /app/backend
EXPOSE 10000
CMD ["sh", "/app/start.sh"]
