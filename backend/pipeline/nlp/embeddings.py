"""Document embeddings with BAAI/bge-small-en-v1.5 (spec 5) for story fusion and
semantic search. Input: title + first 500 characters (spec 6.3). Vectors are
L2-normalised float16, stored per document id in Parquet shards, keyed by the
input text hash so a changed text is re-embedded."""
from __future__ import annotations

import hashlib
import logging
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from app.config import PROCESSED_DIR

log = logging.getLogger("nlp.embeddings")

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIM = 384
FUSION_CHARS = 500
STORE = PROCESSED_DIR / "embeddings"
_model = None
_lock = threading.Lock()


def available() -> bool:
    """False on lite deployments or when sentence-transformers is not installed: new documents then get
    no vector (story fusion uses only its exact same-company/same-event rule) and search is keyword-only."""
    from importlib.util import find_spec

    from app.config import get_settings

    return not get_settings().lite_mode and find_spec("sentence_transformers") is not None


def _get_model():
    global _model
    with _lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer  # heavy import, loaded on first use

            _model = SentenceTransformer(MODEL_NAME, device="cpu")
            log.info("embedding model %s loaded", MODEL_NAME)
        return _model


def fusion_text(title: str, body: str | None) -> str:
    return f"{title}\n{(body or '')[:FUSION_CHARS]}".strip()


def text_key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def embed(texts: list[str], batch_size: int = 64) -> np.ndarray:
    if not texts:
        return np.zeros((0, DIM), dtype=np.float16)
    vecs = _get_model().encode(texts, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False)
    return np.asarray(vecs, dtype=np.float16)


class EmbeddingStore:
    """doc_id -> vector, persisted as Parquet shards (one per ingest batch)."""

    def __init__(self, root: Path = STORE) -> None:
        self.root = root
        self._ids: dict[int, int] = {}
        self._keys: dict[int, str] = {}
        self._vecs = np.zeros((0, DIM), dtype=np.float16)
        self._load()

    def _load(self) -> None:
        shards = sorted(self.root.glob("shard_*.parquet")) if self.root.exists() else []
        if not shards:
            return
        df = pd.concat([pd.read_parquet(s) for s in shards], ignore_index=True).drop_duplicates("doc_id", keep="last")
        self._vecs = np.vstack(df["vec"].map(lambda b: np.frombuffer(b, dtype=np.float16)).to_numpy())
        self._ids = {int(d): i for i, d in enumerate(df["doc_id"])}
        self._keys = dict(zip(df["doc_id"].astype(int), df["text_key"], strict=True))

    def missing(self, items: dict[int, str]) -> dict[int, str]:
        return {d: t for d, t in items.items() if self._keys.get(d) != text_key(t)}

    def add(self, items: dict[int, str]) -> int:
        todo = self.missing(items)
        if not todo or not available():
            return 0
        ids, texts = list(todo), list(todo.values())
        vecs = embed(texts)
        self.root.mkdir(parents=True, exist_ok=True)
        n = len(list(self.root.glob("shard_*.parquet")))
        pd.DataFrame({"doc_id": ids, "text_key": [text_key(t) for t in texts],
                      "vec": [v.tobytes() for v in vecs]}).to_parquet(self.root / f"shard_{n:05d}.parquet", index=False)
        start = len(self._vecs)
        self._vecs = np.vstack([self._vecs, vecs]) if len(self._vecs) else vecs
        for i, (d, t) in enumerate(zip(ids, texts, strict=True)):
            self._ids[d] = start + i
            self._keys[d] = text_key(t)
        return len(ids)

    def get(self, doc_ids: list[int]) -> np.ndarray:
        idx = [self._ids[d] for d in doc_ids]
        return self._vecs[idx].astype(np.float32)

    def has(self, doc_id: int) -> bool:
        return doc_id in self._ids

    def has_any(self) -> bool:
        return bool(self._ids)

    def similarity(self, qv: np.ndarray, chunk: int = 50_000) -> tuple[list[int], np.ndarray]:
        """Cosine similarity of every stored vector with qv, computed in float32 chunks
        so the store stays float16 in memory."""
        ids = sorted(self._ids, key=self._ids.get)
        q = qv.astype(np.float32)
        out = np.empty(len(ids), dtype=np.float32)
        for i in range(0, len(ids), chunk):
            out[i:i + chunk] = self._vecs[i:i + chunk].astype(np.float32) @ q
        return ids, out

    def matrix(self) -> tuple[list[int], np.ndarray]:
        ids = sorted(self._ids, key=self._ids.get)
        return ids, self._vecs.astype(np.float32)
