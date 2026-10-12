"""TypeSafe Jev adapter: `POST https://api.typesafe.ai/v1/systemone` over plain httpx.

Verified against docs.typesafe.ai (api, models, primitives/*; 2026-10-12):
- request  {"state": str, "model": "jev-latest", "questions": {id: question}}
- response {"model": "jev-1.13.0", "answers": {id: answer}, "usage": {"input_tokens",
           "output_tokens"}}; score answers carry `score` (0..top, fractional),
           `probabilities` keyed by level number as a string, `legend`, `confidence`;
           choice answers `choice`, `probabilities` by label, `confidence`; noul answers
           only `noul` in [0, 1].
- errors   401 bad key, 422 validation, 429 rate limit (100K tokens/s, 80 req/s on
           Jev 1.13), 529 overloaded; the vendor SDK retries 408/429/5xx.
- limits   64k-token context per request; 32k for the state plus the longest question.
- price    $0.042 per million INPUT tokens, output free (docs.typesafe.ai/models) -
           see intelligence/cost.py PRICE_TABLE and SOVA_TYPESAFE_PRICE_IN_PER_M.

The vendor's `typesafe-sdk` exists; plain httpx keeps the dependency surface small and
the request shape visible. Neither the key nor the state is ever logged or put in an
exception message."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from sova.providers.decision.base import (
    Answer,
    ChoiceQ,
    DecisionProvider,
    DecisionRequestError,
    DecisionResult,
    DecisionUnavailable,
    NoulQ,
    Question,
    ScoreQ,
    normalise_distribution,
    question_wire,
    spread_confidence,
)

log = logging.getLogger(__name__)

JEV_URL = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-latest"
# 429 "back off and retry", 529 "temporarily overloaded" (vendor API page); 408 and the
# 5xx range are what the vendor SDK retries by default.
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504, 529})
AUTH_STATUSES = frozenset({401, 403})

_sleep = time.sleep  # patched in tests


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    """Honour `retry-after-ms` / `Retry-After` (seconds) when the server sends one."""
    ms = resp.headers.get("retry-after-ms")
    if ms:
        try:
            return max(0.0, float(ms) / 1000.0)
        except ValueError:
            pass
    sec = resp.headers.get("retry-after")
    if sec:
        try:
            return max(0.0, float(sec))
        except ValueError:
            return None
    return None


def parse_answer(name: str, raw: Any, question: Question) -> Answer:
    """One vendor answer -> `Answer`. Raises DecisionUnavailable on a malformed body."""
    if not isinstance(raw, dict):
        raise DecisionUnavailable(f"jev: malformed answer for {name!r}")
    try:
        if isinstance(question, ScoreQ):
            probs = normalise_distribution(
                raw.get("probabilities") or {}, [str(i) for i in range(len(question.criteria))]
            )
            legend_raw = raw.get("legend")
            legend = (
                {str(k): str(v) for k, v in legend_raw.items()}
                if isinstance(legend_raw, dict) and legend_raw
                else question.legend
            )
            conf = raw.get("confidence")
            return Answer(
                type="score",
                value=float(raw["score"]),
                confidence=float(conf) if conf is not None else spread_confidence(probs),
                probabilities=probs,
                legend=legend,
            )
        if isinstance(question, ChoiceQ):
            probs = normalise_distribution(raw.get("probabilities") or {}, list(question.criteria))
            conf = raw.get("confidence")
            return Answer(
                type="choice",
                value=str(raw["choice"]),
                confidence=float(conf) if conf is not None else spread_confidence(probs),
                probabilities=probs,
            )
        if isinstance(question, NoulQ):
            p = max(0.0, min(1.0, float(raw["noul"])))
            return Answer(
                type="noul",
                value=p,
                confidence=None,
                probabilities={"true": round(p, 6), "false": round(1.0 - p, 6)},
            )
    except (KeyError, TypeError, ValueError) as exc:
        raise DecisionUnavailable(
            f"jev: malformed answer for {name!r} ({type(exc).__name__})"
        ) from exc
    raise TypeError(f"not a Question: {type(question).__name__}")


class JevDecisionProvider(DecisionProvider):
    name = "jev"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
        url: str = JEV_URL,
        attempts: int = 4,
        base_delay: float = 1.0,
        sleep=None,
    ):
        if not api_key:
            raise ValueError("JevDecisionProvider needs an API key (SOVA_TYPESAFE_API_KEY)")
        self._key = api_key
        self._model = model or DEFAULT_MODEL
        self._client = client or httpx.Client(timeout=timeout)
        self._url = url
        self._attempts = max(1, int(attempts))
        self._base_delay = base_delay
        self._sleep = sleep or _sleep

    @property
    def model(self) -> str:
        return self._model

    def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult:
        if not questions:
            raise ValueError("decide() needs at least one question")
        body = {
            "state": state,
            "model": self._model,
            "questions": {k: question_wire(q) for k, q in questions.items()},
        }
        t0 = time.perf_counter()
        resp = self._post(body)
        try:
            payload = resp.json()
        except ValueError as exc:
            raise DecisionUnavailable("jev: response was not JSON") from exc
        answers_raw = payload.get("answers") if isinstance(payload, dict) else None
        if not isinstance(answers_raw, dict):
            raise DecisionUnavailable("jev: response has no answers")
        answers = {}
        for name, q in questions.items():
            if name not in answers_raw:
                raise DecisionUnavailable(f"jev: no answer for {name!r}")
            answers[name] = parse_answer(name, answers_raw[name], q)
        usage_raw = payload.get("usage") or {}
        usage = {
            "input": int(usage_raw.get("input_tokens") or 0),
            "output": int(usage_raw.get("output_tokens") or 0),
        }
        return DecisionResult(
            answers=answers,
            usage=usage,
            model=str(payload.get("model") or self._model),
            latency_ms=int((time.perf_counter() - t0) * 1000),
            provider=self.name,
        )

    # ----------------------------------------------------------------- transport
    def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        for n in range(self._attempts):
            last_attempt = n == self._attempts - 1
            try:
                resp = self._client.post(self._url, json=body, headers=headers)
            except httpx.HTTPError as exc:  # connect/read errors, timeouts
                if last_attempt:
                    raise DecisionUnavailable(
                        f"jev: network error after {self._attempts} attempts ({type(exc).__name__})"
                    ) from exc
                delay = self._base_delay * (2**n)
                log.warning(
                    "jev %s (attempt %d/%d); retrying in %.1fs",
                    type(exc).__name__,
                    n + 1,
                    self._attempts,
                    delay,
                )
                self._sleep(delay)
                continue
            status = resp.status_code
            if 200 <= status < 300:
                return resp
            if status in AUTH_STATUSES:
                raise DecisionUnavailable(
                    f"jev: authentication failed (HTTP {status}); check SOVA_TYPESAFE_API_KEY"
                )
            if status in RETRY_STATUSES:
                if last_attempt:
                    raise DecisionUnavailable(f"jev: HTTP {status} after {self._attempts} attempts")
                delay = _retry_after_seconds(resp)
                if delay is None:
                    delay = self._base_delay * (2**n)
                log.warning(
                    "jev HTTP %d (attempt %d/%d); retrying in %.1fs",
                    status,
                    n + 1,
                    self._attempts,
                    delay,
                )
                self._sleep(delay)
                continue
            # Any other 4xx: our request shape is wrong. The body is the vendor's
            # validation message (field paths), truncated; never the key.
            raise DecisionRequestError(f"jev: request rejected (HTTP {status}): {resp.text[:300]}")
        raise RuntimeError("unreachable")
