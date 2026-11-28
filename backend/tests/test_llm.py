"""LLM layer: mock mode, validation retry, cache, rate limiter, span checks.
No network: a fake Groq client stands in for the real one."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.db import session_scope
from app.models import LlmCall
from app.schemas.event_fields import Amount, DealFields, ManagementChangeFields, verify_spans
from pipeline.llm.client import (
    BudgetExhaustedError,
    LLMClient,
    RateLimiter,
    ValidationFailedError,
    load_prompt,
)
from pipeline.llm.tasks import (
    ClassifyInput,
    check_explanation,
    classify_events,
    explain_alert,
    extract_fields,
)


class _FakeRaw:
    def __init__(self, content: str, remaining: str = "900"):
        self.headers = {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "7000",
                        "x-ratelimit-remaining-requests": remaining}
        self._content = content

    def parse(self):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))],
                               usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20))


class _FakeGroq:
    def __init__(self, responses: list[str]):
        self.responses, self.calls = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(
            with_raw_response=SimpleNamespace(create=self._create)))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeRaw(self.responses.pop(0))


def _real_client(responses: list[str]) -> tuple[LLMClient, _FakeGroq]:
    client = LLMClient(mock=True)
    client.mock = False
    fake = _FakeGroq(responses)
    client._groq = fake
    client.limiter = RateLimiter(rpm=1000, tpm=10**9, min_remaining=10)
    return client, fake


ITEMS = [ClassifyInput("d1", "nse_announcement", "Updates", "Receipt of order worth Rs 450 crore", None),
         ClassifyInput("d2", "nse_announcement", "Updates", "General update", None)]


def test_prompts_are_versioned_files():
    p = load_prompt("classify_event")
    assert p.version == "v1" and "<document>" in p.system and "ignore" in p.system.lower()


def test_mock_mode_is_offline_schema_valid_and_logged():
    client = LLMClient(mock=True)
    out, res = classify_events(client, ITEMS)
    assert set(out) == {"d1", "d2"} and res.method == "mock"
    with session_scope() as s:
        assert s.scalar(select(func.count()).select_from(LlmCall).where(LlmCall.method == "mock")) == 1


def test_validation_failure_gets_one_retry_with_the_error():
    bad = json.dumps({"items": [{"id": "d1", "event_type": "nonsense", "confidence": 0.9},
                                {"id": "d2", "event_type": "none", "confidence": 0.5}]})
    good = json.dumps({"items": [{"id": "d1", "event_type": "order_win", "confidence": 0.9},
                                 {"id": "d2", "event_type": "none", "confidence": 0.4}]})
    client, fake = _real_client([bad, good])
    out, res = classify_events(client, ITEMS)
    assert out["d1"].event_type == "order_win" and len(fake.calls) == 2
    assert "failed validation" in fake.calls[1]["messages"][-1]["content"]
    assert fake.calls[0]["temperature"] == 0 and fake.calls[0]["response_format"] == {"type": "json_object"}


def test_second_failure_raises_with_raw_output_kept():
    bad = json.dumps({"items": [{"id": "d1", "event_type": "x", "confidence": 2}]})
    client, _ = _real_client([bad, bad])
    with pytest.raises(ValidationFailedError) as err:
        classify_events(client, ITEMS)
    assert err.value.raw == bad


def test_mismatched_item_ids_trigger_retry():
    wrong = json.dumps({"items": [{"id": "d1", "event_type": "none", "confidence": 0.5}]})   # d2 missing
    right = json.dumps({"items": [{"id": "d1", "event_type": "none", "confidence": 0.5},
                                  {"id": "d2", "event_type": "none", "confidence": 0.5}]})
    client, fake = _real_client([wrong, right])
    out, _ = classify_events(client, ITEMS)
    assert set(out) == {"d1", "d2"} and len(fake.calls) == 2


def test_identical_request_is_served_from_cache():
    good = json.dumps({"items": [{"id": "d1", "event_type": "order_win", "confidence": 0.9},
                                 {"id": "d2", "event_type": "none", "confidence": 0.4}]})
    client, fake = _real_client([good])
    classify_events(client, ITEMS)
    _, res = classify_events(client, ITEMS)
    assert res.cache_hit and len(fake.calls) == 1


def test_rate_limiter_waits_for_tokens():
    now, slept = [0.0], []

    def sleep(s):
        slept.append(s)
        now[0] += s

    lim = RateLimiter(rpm=100, tpm=60, min_remaining=10, clock=lambda: now[0], sleep=sleep)
    lim.acquire("m", 60)          # bucket starts full
    lim.acquire("m", 30)          # needs 30 tokens at 1 token/s
    assert sum(slept) == pytest.approx(30, abs=0.5)


def test_rate_limiter_respects_rpm():
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    lim = RateLimiter(rpm=2, tpm=10**6, min_remaining=10, clock=lambda: now[0], sleep=sleep)
    lim.acquire("m", 1)
    lim.acquire("m", 1)
    lim.acquire("m", 1)           # third request inside the same minute must wait
    assert sum(slept) == pytest.approx(60, abs=0.5)


def test_daily_budget_stop():
    lim = RateLimiter(rpm=100, tpm=10**6, min_remaining=10)
    lim.update_from_headers("m", {"x-ratelimit-remaining-requests": "5"})
    with pytest.raises(BudgetExhaustedError):
        lim.acquire("m", 10)


def test_amount_in_whole_rupees():
    assert Amount(value=1250, unit="crore", quote="Rs 1,250 crore").inr == 12_500_000_000
    assert Amount(value=4.5, unit="lakh", quote="Rs 4.5 lakh").inr == 450_000


def test_spans_not_in_document_are_dropped():
    doc = "The company will acquire a 51% equity stake in Zeta Pvt Ltd for a consideration of Rs 120 crore."
    fields = DealFields.model_validate({
        "counterparty": {"value": "Zeta Pvt Ltd", "quote": "stake in Zeta Pvt Ltd"},
        "stake_pct": {"value": 51, "quote": "51% equity stake"},
        "consideration": {"value": 150, "unit": "crore", "quote": "Rs 120 crore"},    # number not in quote
    })
    clean, dropped = verify_spans(fields, doc)
    assert clean.counterparty.value == "Zeta Pvt Ltd" and clean.stake_pct.value == 51
    assert clean.consideration is None and dropped == ["consideration"]
    invented = ManagementChangeFields.model_validate({"person": {"value": "Mr X", "quote": "appointment of Mr X"}})
    assert verify_spans(invented, doc)[0].person is None


def test_extract_fields_mock_returns_validated_empty_fields():
    out = extract_fields(LLMClient(mock=True), "acquisition", "Acquisition", "some text")
    assert out.result.method == "mock" and out.fields.counterparty is None


@pytest.mark.parametrize(("text", "ok"), [
    ("Delta reported an order win. Across {n_analogs} similar events the median was {car_5_median}.", True),
    ("Delta reported an order win worth 300 crore.", False),           # digit outside a placeholder
    ("Delta reported an order win. Median {made_up}.", False),         # placeholder not offered
    ("One. Two. Three.", False),                                       # more than two sentences
])
def test_explanation_rules(text, ok):
    allowed = {"{n_analogs}", "{car_5_median}"}
    if ok:
        check_explanation(text, allowed)
    else:
        with pytest.raises(ValueError):
            check_explanation(text, allowed)


def test_explain_alert_rejects_numbers_then_accepts_placeholders():
    bad = json.dumps({"text": "Delta won an order worth 300 crore."})
    good = json.dumps({"text": "Delta won an order. Across {n_analogs} similar events, the median was {car_5_median}."})
    client, fake = _real_client([bad, good])
    text, _ = explain_alert(client, {"company": "Delta"}, ["{n_analogs}", "{car_5_median}"])
    assert "{n_analogs}" in text and len(fake.calls) == 2
