"""The only module that talks to Groq (guideline 13).

complete_json(): mock mode -> cache -> rate-limited real call -> JSON -> Pydantic
validation (one retry with the validation error) -> cache + llm_calls log.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.models import LlmCache, LlmCall

log = logging.getLogger("llm.client")

PROMPT_DIR = Path(__file__).parent / "prompts"
MOCK_DIR = Path(__file__).parent / "mock"
CHARS_PER_TOKEN = 4          # rough estimate for English text (guideline 13)
MAX_TRIES = 3


class LLMError(RuntimeError):
    pass


class BudgetExhaustedError(LLMError):
    """The model's request budget is spent (or 429 persisted): park the item."""


class ValidationFailedError(LLMError):
    """The model's output failed schema validation twice. `raw` keeps it for review."""

    def __init__(self, message: str, raw: str) -> None:
        super().__init__(message)
        self.raw = raw


# -- prompts -----------------------------------------------------------------------
@dataclass(frozen=True)
class Prompt:
    task: str
    version: str
    system: str


def load_prompt(task: str) -> Prompt:
    """Highest version of llm/prompts/<task>.v<N>.md."""
    files = sorted(PROMPT_DIR.glob(f"{task}.v*.md"), key=lambda p: int(p.stem.rsplit(".v", 1)[1]))
    if not files:
        raise FileNotFoundError(f"no prompt file for task {task!r}")
    path = files[-1]
    return Prompt(task, f"v{path.stem.rsplit('.v', 1)[1]}", path.read_text(encoding="utf-8").strip())


# -- rate limiting --------------------------------------------------------------------
@dataclass
class _ModelBudget:
    tpm: float
    tokens: float
    updated: float
    requests: deque = field(default_factory=deque)
    remaining_requests: int | None = None


class RateLimiter:
    """Token bucket per model for TPM, a sliding 60 s window for RPM, and the
    daily request budget as reported by Groq's x-ratelimit-* headers."""

    def __init__(self, rpm: int, tpm: int, min_remaining: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.rpm, self.tpm, self.min_remaining = rpm, tpm, min_remaining
        self._clock, self._sleep = clock, sleep
        self._models: dict[str, _ModelBudget] = {}
        self._lock = threading.Lock()

    def _budget(self, model: str) -> _ModelBudget:
        if model not in self._models:
            self._models[model] = _ModelBudget(tpm=self.tpm, tokens=self.tpm, updated=self._clock())
        return self._models[model]

    def acquire(self, model: str, est_tokens: int) -> None:
        with self._lock:
            b = self._budget(model)
            if b.remaining_requests is not None and b.remaining_requests <= self.min_remaining:
                raise BudgetExhaustedError(f"{model}: {b.remaining_requests} daily requests left")
            need = min(est_tokens, b.tpm)
            while True:
                now = self._clock()
                b.tokens = min(b.tpm, b.tokens + (now - b.updated) * b.tpm / 60.0)
                b.updated = now
                while b.requests and now - b.requests[0] >= 60.0:
                    b.requests.popleft()
                wait_tokens = 0.0 if b.tokens >= need else (need - b.tokens) * 60.0 / b.tpm
                wait_rpm = 0.0 if len(b.requests) < self.rpm else 60.0 - (now - b.requests[0])
                wait = max(wait_tokens, wait_rpm)
                if wait <= 0:
                    b.tokens -= need
                    b.requests.append(now)
                    return
                self._sleep(min(wait, 30.0))

    def exhaust(self, model: str) -> None:
        """Groq reported a daily limit: refuse further calls to this model in this process."""
        with self._lock:
            self._budget(model).remaining_requests = 0

    def update_from_headers(self, model: str, headers: dict[str, str]) -> None:
        with self._lock:
            b = self._budget(model)
            h = {k.lower(): v for k, v in headers.items()}
            try:
                if "x-ratelimit-limit-tokens" in h:
                    b.tpm = float(h["x-ratelimit-limit-tokens"])
                if "x-ratelimit-remaining-tokens" in h:
                    b.tokens = min(b.tokens, float(h["x-ratelimit-remaining-tokens"]))
                if "x-ratelimit-remaining-requests" in h:
                    b.remaining_requests = int(h["x-ratelimit-remaining-requests"])
            except ValueError:
                log.warning("unparseable rate-limit headers for %s", model)


# -- client -------------------------------------------------------------------------------
@dataclass
class LLMResult:
    data: BaseModel
    raw: str
    model: str
    prompt_version: str
    method: str          # llm | mock
    cache_hit: bool


def cache_key(task: str, version: str, model: str, system: str, user: str) -> str:
    h = hashlib.sha256()
    for part in (task, version, model, system, user):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def _parse_retry_after(value: str | None) -> float:
    try:
        return max(1.0, float(value)) if value else 5.0
    except ValueError:
        return 5.0


class LLMClient:
    def __init__(self, mock: bool | None = None, limiter: RateLimiter | None = None) -> None:
        s = get_settings()
        self.mock = s.llm_mock if mock is None else mock
        self.settings = s
        self.limiter = limiter or RateLimiter(s.groq_rpm, s.groq_tpm, s.groq_min_remaining_requests)
        self._groq = None
        if not self.mock:
            if not s.groq_api_key:
                raise LLMError("GROQ_API_KEY is not set and LLM_MOCK is off")
            from groq import Groq  # official SDK; imported lazily so mock mode needs no network

            self._groq = Groq(api_key=s.groq_api_key, timeout=s.llm_timeout_seconds, max_retries=0)

    # -- public ----------------------------------------------------------------------------
    def complete_json(self, task: str, prompt: Prompt, model: str, user: str, schema: type[BaseModel], *,
                      max_tokens: int = 600, mock_payload: dict | None = None,
                      validate: Callable[[BaseModel], None] | None = None) -> LLMResult:
        """Return a schema-validated result. `validate` may raise ValueError for
        task-specific checks (e.g. ids must match the batch); that also triggers
        the single retry."""
        if self.mock:
            return self._mock(task, prompt, model, schema, mock_payload)
        key = cache_key(task, prompt.version, model, prompt.system, user)
        cached = self._cache_get(key)
        if cached is not None:
            try:
                data = self._validate(schema, cached, validate)
                self._log(task, prompt.version, model, "llm", 0, 0, 0, cache_hit=True, ok=True)
                return LLMResult(data, cached, model, prompt.version, "llm", cache_hit=True)
            except (ValidationError, ValueError):
                log.warning("cached response no longer validates for task=%s; refetching", task)

        messages = [{"role": "system", "content": prompt.system}, {"role": "user", "content": user}]
        raw = self._call(task, prompt.version, model, messages, max_tokens)
        try:
            data = self._validate(schema, raw, validate)
        except (ValidationError, ValueError) as exc:
            messages += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": "Your JSON failed validation:\n"
                          f"{str(exc)[:1500]}\nReturn corrected JSON only, same schema."}]
            raw = self._call(task, prompt.version, model, messages, max_tokens)
            try:
                data = self._validate(schema, raw, validate)
            except (ValidationError, ValueError) as exc2:
                raise ValidationFailedError(f"{task}: invalid output after retry: {exc2}", raw) from exc2
        self._cache_put(key, task, prompt.version, model, raw)
        return LLMResult(data, raw, model, prompt.version, "llm", cache_hit=False)

    # -- internals ---------------------------------------------------------------------------
    @staticmethod
    def _validate(schema: type[BaseModel], raw: str, validate: Callable[[BaseModel], None] | None) -> BaseModel:
        data = schema.model_validate_json(raw)
        if validate is not None:
            validate(data)
        return data

    def _call(self, task: str, version: str, model: str, messages: list[dict], max_tokens: int) -> str:
        from groq import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError

        est = sum(len(m["content"]) for m in messages) // CHARS_PER_TOKEN + max_tokens
        extra = {"reasoning_effort": self.settings.groq_reasoning_effort} if model.startswith("openai/gpt-oss") else {}
        if extra:
            max_tokens += 512        # reasoning tokens count against max_tokens on gpt-oss
        last_error = "no attempt"
        for attempt in range(MAX_TRIES):
            self.limiter.acquire(model, est)
            t0 = time.monotonic()
            try:
                resp = self._groq.chat.completions.with_raw_response.create(
                    model=model, messages=messages, temperature=0, max_tokens=max_tokens,
                    response_format={"type": "json_object"}, **extra)
                comp = resp.parse()
                self.limiter.update_from_headers(model, dict(resp.headers))
                ms = int((time.monotonic() - t0) * 1000)
                usage = comp.usage
                self._log(task, version, model, "llm", ms, usage.prompt_tokens if usage else 0,
                          usage.completion_tokens if usage else 0, cache_hit=False, ok=True)
                content = comp.choices[0].message.content or ""
                if not content.strip():
                    raise LLMError("empty completion")
                return content
            except RateLimitError as exc:
                last_error = f"429: {exc}"
                self._log(task, version, model, "llm", int((time.monotonic() - t0) * 1000), 0, 0,
                          cache_hit=False, ok=False, error=last_error[:500])
                headers = dict(exc.response.headers) if exc.response is not None else {}
                self.limiter.update_from_headers(model, headers)
                if "per day" in str(exc):
                    # daily quota (TPD/RPD): waiting minutes per item won't help; park this model
                    self.limiter.exhaust(model)
                    raise BudgetExhaustedError(f"{model}: daily limit reached") from exc
                if attempt == MAX_TRIES - 1:
                    break
                time.sleep(_parse_retry_after(headers.get("retry-after")) * (attempt + 1))
            except (APITimeoutError, APIConnectionError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                self._log(task, version, model, "llm", int((time.monotonic() - t0) * 1000), 0, 0,
                          cache_hit=False, ok=False, error=last_error[:500])
                time.sleep(2 ** attempt)
            except APIStatusError as exc:
                last_error = f"HTTP {exc.status_code}: {exc}"
                self._log(task, version, model, "llm", int((time.monotonic() - t0) * 1000), 0, 0,
                          cache_hit=False, ok=False, error=last_error[:500])
                if exc.status_code < 500:
                    raise LLMError(last_error) from exc
                time.sleep(2 ** attempt)
        raise BudgetExhaustedError(f"{task}/{model}: giving up after {MAX_TRIES} tries ({last_error})")

    def _mock(self, task: str, prompt: Prompt, model: str, schema: type[BaseModel],
              payload: dict | None) -> LLMResult:
        if payload is None:
            path = MOCK_DIR / f"{task}.json"
            if not path.exists():
                raise LLMError(f"no mock output for task {task!r} ({path})")
            payload = json.loads(path.read_text(encoding="utf-8"))
        raw = json.dumps(payload)
        data = schema.model_validate_json(raw)
        self._log(task, prompt.version, model, "mock", 0, 0, 0, cache_hit=False, ok=True)
        return LLMResult(data, raw, model, prompt.version, "mock", cache_hit=False)

    @staticmethod
    def _cache_get(key: str) -> str | None:
        with session_scope() as s:
            return s.scalar(select(LlmCache.response).where(LlmCache.key == key))

    @staticmethod
    def _cache_put(key: str, task: str, version: str, model: str, raw: str) -> None:
        with session_scope() as s:
            if s.scalar(select(LlmCache.id).where(LlmCache.key == key)) is None:
                s.add(LlmCache(key=key, task=task, prompt_version=version, model=model, response=raw))

    @staticmethod
    def _log(task: str, version: str, model: str, method: str, ms: int, pt: int, ct: int, *,
             cache_hit: bool, ok: bool, error: str | None = None) -> None:
        with session_scope() as s:
            s.add(LlmCall(task=task, prompt_version=version, model=model, method=method, latency_ms=ms,
                          prompt_tokens=pt, completion_tokens=ct, cache_hit=cache_hit, ok=ok, error=error))
