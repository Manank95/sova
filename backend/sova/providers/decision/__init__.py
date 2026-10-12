"""Decision-model port and adapters (docs/research/jev-typesafe-2026-10.md).

`get_decision_provider(settings)` returns Jev when `SOVA_TYPESAFE_API_KEY` is set and
the LLM adapter otherwise; the shadow job only runs against Jev (shadowing Haiku with
Haiku measures nothing), the CLI probe runs both."""

from sova.config import Settings
from sova.providers.base import LLMProvider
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
    question_wire,
    spread_confidence,
)
from sova.providers.decision.jev import JevDecisionProvider
from sova.providers.decision.llm import LLMDecisionProvider


def get_decision_provider(settings: Settings, llm: LLMProvider | None = None) -> DecisionProvider:
    if settings.typesafe_api_key:
        return JevDecisionProvider(settings.typesafe_api_key, model=settings.typesafe_model)
    if llm is None:
        from sova.providers.llm import get_llm_provider

        llm = get_llm_provider(settings)
    return LLMDecisionProvider(llm)


__all__ = [
    "Answer",
    "ChoiceQ",
    "DecisionProvider",
    "DecisionRequestError",
    "DecisionResult",
    "DecisionUnavailable",
    "JevDecisionProvider",
    "LLMDecisionProvider",
    "NoulQ",
    "Question",
    "ScoreQ",
    "get_decision_provider",
    "question_wire",
    "spread_confidence",
]
