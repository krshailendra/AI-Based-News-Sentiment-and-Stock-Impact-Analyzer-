"""Model registry (guideline 11): trained models load once per process, lazily,
from models/<name>/ (exported by the Kaggle/Colab notebooks). When a model is
missing the cascade falls back to rules + LLM, and /api/health says so."""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from app.config import REPO_ROOT

log = logging.getLogger("nlp.models")
MODELS_DIR = REPO_ROOT / "models"


@dataclass
class LoadedModel:
    name: str
    version: str
    tokenizer: object
    model: object
    id2label: dict[int, str]
    temperature: float
    special_tokens: bool


class ModelRegistry:
    _instance: ModelRegistry | None = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._models: dict[str, LoadedModel | None] = {}
        self._errors: dict[str, str] = {}

    @classmethod
    def get(cls) -> ModelRegistry:
        with cls._lock:
            if cls._instance is None:
                cls._instance = ModelRegistry()
            return cls._instance

    def load(self, name: str) -> LoadedModel | None:
        if name in self._models:
            return self._models[name]
        path = MODELS_DIR / name
        from app.config import get_settings

        if get_settings().lite_mode:
            log.warning("model %s not loaded: lite deployment, using rules + LLM fallback", name)
            self._models[name] = None
            self._errors[name] = "lite deployment (no transformer models on this server)"
            return None
        if not (path / "model" / "config.json").exists():
            log.warning("model %s not found at %s: using rules + LLM fallback", name, path)
            self._models[name] = None
            self._errors[name] = "not installed"
            return None
        try:
            import torch  # heavy imports only when a model is actually present
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            tok = AutoTokenizer.from_pretrained(path / "model")
            mdl = AutoModelForSequenceClassification.from_pretrained(path / "model", dtype=torch.float32)
            mdl.eval()
            torch.set_num_threads(max(1, torch.get_num_threads()))
            labels = json.loads((path / "label_map.json").read_text(encoding="utf-8"))
            temp = json.loads((path / "temperature.json").read_text(encoding="utf-8"))["temperature"]
            metrics = json.loads((path / "metrics.json").read_text(encoding="utf-8"))
            loaded = LoadedModel(name, metrics.get("model_version", name), tok, mdl,
                                 {int(k): v for k, v in labels["id2label"].items()}, float(temp),
                                 "<t>" in tok.get_vocab())
            self._models[name] = loaded
            log.info("model %s loaded (version %s, temperature %.3f)", name, loaded.version, loaded.temperature)
            return loaded
        except (ImportError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            log.error("model %s failed to load: %s; using fallback", name, exc)
            self._models[name] = None
            self._errors[name] = str(exc)
            return None

    def status(self) -> dict[str, dict]:
        out = {}
        for name in ("event_classifier", "entity_sentiment"):
            m = self.load(name)
            out[name] = ({"loaded": True, "version": m.version} if m else
                         {"loaded": False, "fallback": "rules + LLM", "reason": self._errors.get(name)})
        return out


def predict_proba(m: LoadedModel, texts: list[str], max_len: int = 384) -> list[dict[str, float]]:
    """Temperature-scaled class probabilities. Runs in length-sorted mini-batches so memory
    stays bounded whatever the number of texts (one unbatched call on ~3k mentions needed 6.8 GB)."""
    import torch

    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out: list[dict[str, float] | None] = [None] * len(texts)
    with torch.no_grad():
        for start in range(0, len(order), PREDICT_BATCH):
            idx = order[start:start + PREDICT_BATCH]
            enc = m.tokenizer([texts[i] for i in idx], truncation=True, max_length=max_len, padding=True,
                              return_tensors="pt")
            probs = torch.softmax(m.model(**enc).logits / m.temperature, dim=-1).tolist()
            for i, row in zip(idx, probs, strict=True):
                out[i] = {m.id2label[k]: p for k, p in enumerate(row)}
    return out  # type: ignore[return-value]


PREDICT_BATCH = 32


def model_path(name: str) -> Path:
    return MODELS_DIR / name
