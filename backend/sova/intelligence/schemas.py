"""Pydantic output schemas for the research swarm (targets for `call_structured`).

Structural validity lives here (types, enums, list shapes) so a malformed reply
triggers call_structured's retry. Domain validity of *final* predictions
(confidence range, horizon in the future, known instrument) is deliberately left
to `predictions.register_prediction`, so a bad prediction is recorded as
`rejected` on the swarm instead of failing the whole run.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, Field

from sova.models.knowledge import EDGE_RELATIONS

Provenance = Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"]
Direction = Literal["up", "down", "neutral", "volatile"]
EdgeRelation = Literal[
    "causes",
    "precedes",
    "correlates",
    "amplifies",
    "contradicts",
    "part_of",
    "affects",
    "derived_from",
    "links_to",
]
assert set(get_args(EdgeRelation)) == set(EDGE_RELATIONS), "EdgeRelation drifted from model"


# ----------------------------------------------------------------- analysts
class AnalystClaim(BaseModel):
    text: str = Field(min_length=10, max_length=2000)
    confidence: float = Field(ge=0.0, le=1.0)
    provenance: Provenance


class AnalystEdge(BaseModel):
    src: str = Field(min_length=1, description='"event" for the trigger, or an entity name')
    dst: str = Field(min_length=1)
    relation: EdgeRelation
    rationale: str = Field(min_length=1, max_length=2000)
    provenance: Provenance
    weight: float = Field(default=0.5, ge=0.0, le=1.0)


class AnalystOutput(BaseModel):
    claims: list[AnalystClaim] = Field(default_factory=list)
    affected_entities: list[str] = Field(default_factory=list)
    affected_instruments: list[str] = Field(default_factory=list)
    edges: list[AnalystEdge] = Field(default_factory=list)
    injection_suspected: bool = False
    notes: str | None = None


# ------------------------------------------------------------ chain-of-events
class CandidatePrediction(BaseModel):
    instrument_symbol: str | None = None
    entity_name: str | None = None
    market: str | None = None
    direction: Direction
    # Absolute percentages (direction carries the sign); a signed band is normalised
    # by the swarm before registration.
    magnitude_min_pct: float | None = None
    magnitude_max_pct: float | None = None
    horizon_hours: int = Field(gt=0)
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    falsifier: str
    base_rate_note: str
    claim: str | None = None
    priced_in_check: str | None = None
    link_index: int | None = None


class ChainOutput(BaseModel):
    candidate_predictions: list[CandidatePrediction] = Field(default_factory=list)
    weakest_link: str | None = None
    counter_chain: str | None = None


# ------------------------------------------------------------ devil's advocate
class DevilVerdict(BaseModel):
    index: int = Field(ge=0, description="0-based index into the candidate list")
    objections: list[str] = Field(default_factory=list)
    priced_in: bool
    confidence_haircut: float = Field(ge=0.0, le=0.5)
    keep: bool


class DevilOutput(BaseModel):
    verdicts: list[DevilVerdict] = Field(default_factory=list)


# ---------------------------------------------------------------- synthesizer
class FinalPrediction(BaseModel):
    """Candidate shape + evidence_event_ids + final_confidence. Ranges are NOT
    enforced here on purpose (see module docstring)."""

    instrument_symbol: str | None = None
    entity_name: str | None = None
    market: str | None = None
    direction: Direction
    # Absolute percentages (direction carries the sign); a signed band is normalised
    # by the swarm before registration.
    magnitude_min_pct: float | None = None
    magnitude_max_pct: float | None = None
    horizon_hours: int
    confidence: float
    rationale: str
    falsifier: str
    base_rate_note: str
    claim: str | None = None
    priced_in_check: str | None = None
    candidate_index: int | None = None
    evidence_event_ids: list[str] = Field(default_factory=list)
    final_confidence: float


class SynthOutput(BaseModel):
    final_predictions: list[FinalPrediction] = Field(default_factory=list)
    abstain_reason: str | None = None
