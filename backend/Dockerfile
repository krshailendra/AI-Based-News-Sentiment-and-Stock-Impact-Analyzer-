# API and worker image (same code, different command). CPU-only torch.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/models/.hf-cache

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt
# libgomp1: OpenMP runtime that LightGBM (impact model) needs; the slim image lacks it
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

COPY backend /app/backend
COPY data/seed /app/seed
ENV SEED_DIR=/app/seed
WORKDIR /app/backend
RUN useradd --create-home --uid 1000 app && mkdir -p /app/data /app/models && chown -R app /app
USER app

EXPOSE 8000
# entrypoint: migrate, load the seed snapshot into an empty data volume, then run the command
ENTRYPOINT ["python", "-m", "pipeline.bootstrap"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
