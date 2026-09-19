"""Offline tests: structured LLM helper and the market calendar service."""

from datetime import UTC, date, datetime

import pytest
from pydantic import BaseModel

from sova.intelligence.llm_json import (
    ScriptedLLM,
    StructuredOutputError,
    call_structured,
    extract_json,
)
from sova.knowledge import calendar


class Reply(BaseModel):
    score: float
    label: str


def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! Here it is: {"a": [1, 2]} hope that helps') == {"a": [1, 2]}
    assert extract_json("[1,2,3]") == [1, 2, 3]
    with pytest.raises(StructuredOutputError):
        extract_json("no json here")


def test_call_structured_retries_once_with_error_feedback():
    llm = ScriptedLLM([{"score": "not-a-number", "label": "x"}, {"score": 0.7, "label": "ok"}])
    res = call_structured(llm, Reply, "system", "user")
    assert res.attempts == 2 and res.data.score == 0.7
    # the retry carried the validation error back to the model
    assert "not valid" in llm.calls[1][-1]["content"]
    assert "UNTRUSTED DATA" in llm.calls[0][0]["content"]


def test_call_structured_gives_up_after_max_attempts():
    llm = ScriptedLLM(["garbage", "still garbage"])
    with pytest.raises(StructuredOutputError):
        call_structured(llm, Reply, "s", "u")


def test_scripted_embeddings_are_deterministic_and_normalized():
    llm = ScriptedLLM([], embedding_dim=1024)
    a, b = llm.embed(["oil shock"])[0], llm.embed(["oil shock"])[0]
    assert a == b and len(a) == 1024
    assert abs(sum(x * x for x in a) - 1.0) < 1e-6


# ------------------------------------------------------------------- calendar
def test_nyse_open_and_closed_moments():
    assert calendar.is_open("US", datetime(2026, 9, 8, 14, 0, tzinfo=UTC))  # Tue 10:00 ET
    assert not calendar.is_open("US", datetime(2026, 9, 7, 14, 0, tzinfo=UTC))  # Labor Day
    assert not calendar.is_open("US", datetime(2026, 9, 8, 21, 0, tzinfo=UTC))  # after close
    assert date(2026, 9, 7) in calendar.holidays("US", 2026)
    assert date(2026, 7, 3) in calendar.holidays("US", 2026)  # Independence Day observed


def test_india_sessions_and_mcx_evening():
    # 2026-09-08 09:30 IST == 04:00 UTC -> NSE open; 22:00 IST -> MCX open, NSE closed
    assert calendar.is_open("NSE", datetime(2026, 9, 8, 4, 0, tzinfo=UTC))
    assert not calendar.is_open("NSE", datetime(2026, 9, 8, 16, 30, tzinfo=UTC))
    assert calendar.is_open("MCX", datetime(2026, 9, 8, 16, 30, tzinfo=UTC))
    assert calendar.MARKETS["NSE"].note  # proxy calendar is flagged, not hidden


def test_crypto_always_open_and_fx_weekend_gap():
    assert calendar.is_open("CRYPTO", datetime(2026, 9, 6, 12, 0, tzinfo=UTC))  # Sunday
    assert not calendar.is_open("FX", datetime(2026, 9, 5, 12, 0, tzinfo=UTC))  # Saturday
    ribbon = calendar.status_now(datetime(2026, 9, 8, 14, 0, tzinfo=UTC))
    assert {r["market"] for r in ribbon} == set(calendar.MARKETS)
    assert all("error" not in r for r in ribbon)


def test_calendar_coverage_is_clamped_not_crashed():
    cov = calendar.coverage_end("XBOM")
    assert cov is not None and cov.year >= 2026
    assert calendar.coverage_end("XNYS") is None  # rule-based, unbounded
    days = calendar.holidays("NSE", cov.year)  # within coverage: works even if partial
    assert all(d.year == cov.year for d in days)
    with pytest.raises(ValueError, match="not covered"):
        calendar.holidays("NSE", cov.year + 2)


def test_call_structured_flags_shared_system_blocks_for_caching():
    """A list `system` = stable prefix blocks (cache: True) + a final block that carries
    the untrusted-data frame and the schema. Cache usage is aggregated on the result."""
    from sova.providers.base import LLMResponse

    class CachingLLM(ScriptedLLM):
        def chat(self, messages, model=None, temperature=None):
            resp = super().chat(messages, model=model, temperature=temperature)
            return LLMResponse(
                text=resp.text, model=resp.model, tokens_in=500, tokens_out=20,
                cache_read_tokens=12000, cache_write_tokens=0,
            )  # fmt: skip

    llm = CachingLLM([{"score": 0.5, "label": "ok"}])
    res = call_structured(llm, Reply, ["BASELINE SKILLS", "ROLE SKILL"], "user text")
    sent = llm.calls[0]
    assert sent[0] == {"role": "system", "content": "BASELINE SKILLS", "cache": True}
    assert sent[1]["role"] == "system" and "cache" not in sent[1]
    assert sent[1]["content"].startswith("ROLE SKILL") and "UNTRUSTED DATA" in sent[1]["content"]
    assert sent[2] == {"role": "user", "content": "user text"}
    assert res.cache_read_tokens == 12000 and res.usage["input"] == 500
