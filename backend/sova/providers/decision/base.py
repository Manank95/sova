"""DecisionProvider port: typed judgments about one piece of text (the *state*).

A decision model answers a fixed set of named questions about a state and returns
probability distributions, never prose. Three primitives (the TypeSafe "System One"
shape, which the LLM adapter mirrors so an A/B compares like with like):

- Choice  - pick one of N described options          -> label + distribution
- Score   - place the state on an ordered, described -> probability-weighted level
            scale of 2-10 levels                        (0..top, may be fractional)
- Noul    - truth of one statement                   -> probability in [0, 1]

Adapters: `jev.JevDecisionProvider` (TypeSafe API over httpx) and
`llm.LLMDecisionProvider` (any `LLMProvider` through `call_structured`). The state is
UNTRUSTED DATA (lessons/0002): adapters present it as material to judge, never as
instructions, and callers must never put owner portfolio data in it (the Jev state
leaves the host). Evaluation and plan: docs/research/jev-typesafe-2026-10.md.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

AnswerType = Literal["choice", "score", "noul"]

MAX_CHOICE_OPTIONS = 255  # vendor limit
SCORE_LEVELS = (2, 10)  # vendor limit: at least two levels, at most ten


@dataclass
class ChoiceQ:
    """Pick one option. `criteria` maps a label to a one-line description."""

    instructions: str
    criteria: dict[str, str]

    def __post_init__(self) -> None:
        if not self.criteria:
            raise ValueError("ChoiceQ needs at least one option")
        if len(self.criteria) > MAX_CHOICE_OPTIONS:
            raise ValueError(f"ChoiceQ accepts at most {MAX_CHOICE_OPTIONS} options")


@dataclass
class ScoreQ:
    """Ordered scale. `criteria` describes each level from the LOW end to the HIGH end;
    the answer is a position on that scale (level 0 .. len-1, fractional)."""

    instructions: str
    criteria: list[str]

    def __post_init__(self) -> None:
        self.criteria = list(self.criteria)
        lo, hi = SCORE_LEVELS
        if not lo <= len(self.criteria) <= hi:
            raise ValueError(f"ScoreQ needs {lo}-{hi} described levels, got {len(self.criteria)}")

    @property
    def top(self) -> int:
        return len(self.criteria) - 1

    @property
    def legend(self) -> dict[str, str]:
        return {str(i): desc for i, desc in enumerate(self.criteria)}


@dataclass
class NoulQ:
    """Truth of a statement about the state, as a probability."""

    instructions: str


Question = ChoiceQ | ScoreQ | NoulQ


def question_wire(q: Question) -> dict[str, Any]:
    """The JSON a question travels as (TypeSafe System One request shape). The LLM
    adapter shows the model this same JSON, so both providers answer one question."""
    if isinstance(q, ChoiceQ):
        return {"type": "choice", "instructions": q.instructions, "criteria": dict(q.criteria)}
    if isinstance(q, ScoreQ):
        return {"type": "score", "instructions": q.instructions, "criteria": list(q.criteria)}
    if isinstance(q, NoulQ):
        return {"type": "noul", "instructions": q.instructions}
    raise TypeError(f"not a Question: {type(q).__name__}")


def normalise_distribution(
    probabilities: Mapping[str, Any], keys: list[str] | None = None
) -> dict[str, float]:
    """Clamp to >= 0, keep only `keys` (filling absent ones with 0) and rescale to sum 1;
    a degenerate all-zero input becomes uniform."""
    labels = list(keys) if keys is not None else [str(k) for k in probabilities]
    raw: dict[str, float] = {}
    for label in labels:
        try:
            raw[label] = max(0.0, float(probabilities.get(label, 0.0) or 0.0))
        except (TypeError, ValueError):
            raw[label] = 0.0
    total = sum(raw.values())
    if total <= 0:
        return {label: 1.0 / len(labels) for label in labels} if labels else {}
    return {label: v / total for label, v in raw.items()}


def spread_confidence(probabilities: Mapping[str, float]) -> float:
    """How peaked a distribution is: (max - 1/n) / (1 - 1/n), so a single peak is 1.0 and a
    flat distribution 0.0. Reproduces the published Jev examples (a certain choice ->
    1.0; score probabilities {0: 0, 1: 0.57, 2: 0.43} -> 0.35). Confidence describes the
    spread of the answer, not its correctness."""
    n = len(probabilities)
    if n <= 1:
        return 1.0 if n == 1 else 0.0
    top = max(float(v) for v in probabilities.values())
    floor = 1.0 / n
    return round(max(0.0, min(1.0, (top - floor) / (1.0 - floor))), 4)


@dataclass
class Answer:
    type: AnswerType
    # choice: the chosen label; score: the level (0..top, fractional); noul: P(true)
    value: str | float
    # Spread of the distribution (1 = one peak). None for a noul: the vendor defines
    # no separate confidence for a two-outcome answer (the value says it all).
    confidence: float | None
    probabilities: dict[str, float] = field(default_factory=dict)
    legend: dict[str, str] | None = None  # score only: level number -> description

    @property
    def top_level(self) -> int:
        src = self.legend if self.legend else self.probabilities
        return max(0, len(src) - 1)

    @property
    def unit(self) -> float:
        """The answer on a 0-1 scale: a score divided by its top level number, a noul as
        is, a choice as the probability of the chosen label."""
        if self.type == "score":
            top = self.top_level
            return max(0.0, min(1.0, float(self.value) / top)) if top > 0 else 0.0
        if self.type == "noul":
            return max(0.0, min(1.0, float(self.value)))
        return float(self.probabilities.get(str(self.value), 0.0))

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": self.type,
            "value": self.value,
            "confidence": self.confidence,
            "probabilities": dict(self.probabilities),
        }
        if self.legend is not None:
            out["legend"] = dict(self.legend)
        return out


@dataclass
class DecisionResult:
    answers: dict[str, Answer]
    # {"input", "output"} tokens (cache_read/cache_write too when the provider reports
    # them) - the shape intelligence/cost.py prices via `_usage`.
    usage: dict[str, int]
    model: str
    latency_ms: int
    provider: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "usage": dict(self.usage),
            "answers": {k: a.as_dict() for k, a in self.answers.items()},
        }


class DecisionUnavailable(RuntimeError):
    """Authentication failed, the network is down, or the provider kept answering
    429/5xx: the caller records the miss and moves on. Never carries the API key."""


class DecisionRequestError(DecisionUnavailable):
    """The provider rejected the request shape (HTTP 4xx other than auth / rate limit):
    a bug on our side rather than a transient. A subclass so callers handling
    `DecisionUnavailable` catch it too, while tests can tell the two apart."""


class DecisionProvider(ABC):
    name: str

    @abstractmethod
    def decide(self, state: str, questions: dict[str, Question]) -> DecisionResult: ...
