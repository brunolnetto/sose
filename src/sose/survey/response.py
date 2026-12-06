"""Response records, seeded draws, summaries and claim eligibility (ADR-0014 sections 4-7)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.organizational.domain_reference_ground_truth import GroundTruthKind
from sose.survey.instruments import (
    STRICT,
    InstrumentKind,
    Slug,
    SurveyContractError,
    metric_value,
)
from sose.survey.model import CONTRACT_VERSION, BehavioralResponseModel, Version

RNG = "counter-v1"
ALLOWED_CLAIM_KINDS = frozenset({GroundTruthKind.MECHANISTIC, GroundTruthKind.INVARIANT})
"""Survey claims are valid only relative to the synthetic mechanism (ADR-0003, ADR-0014)."""


class ResponseStatus(StrEnum):
    RESPONDED = "responded"
    NON_RESPONSE = "non_response"


class Subject(BaseModel):
    """The respondent and the case or process whose experience is surveyed."""

    model_config = STRICT
    respondent_id: str = Field(min_length=1)
    domain: Slug
    entity_type: Slug
    case_id: str = Field(min_length=1)
    wave: int = Field(default=0, ge=0)


class Provenance(BaseModel):
    """Where a response came from. ``synthetic`` and ``assumed`` are fixed in v1."""

    model_config = STRICT
    synthetic: Literal[True] = True
    parameter_status: Literal["assumed"] = "assumed"
    model_id: Slug
    model_version: Version
    parameters_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    root_seed: int = Field(ge=0)
    rng: Literal["counter-v1"] = RNG
    stream: str = Field(min_length=1)
    draw_key: str = Field(min_length=1)


class SurveyResponse(BaseModel):
    model_config = STRICT
    contract_version: Literal["1.0"] = CONTRACT_VERSION
    response_id: str
    instrument_id: Slug
    question_id: Slug
    instrument_kind: InstrumentKind
    scale_low: int
    scale_high: int
    status: ResponseStatus
    score: int | None
    observed_at_us: int = Field(ge=0)
    subject: Subject
    signals: dict[str, float]
    provenance: Provenance

    @model_validator(mode="after")
    def _score_matches_status(self) -> SurveyResponse:
        if self.status is ResponseStatus.NON_RESPONSE:
            if self.score is not None:
                raise ValueError("a non-response has no score")
        elif self.score is None or not self.scale_low <= self.score <= self.scale_high:
            raise ValueError(f"score must lie in {self.scale_low}..{self.scale_high}")
        return self


def draw_key(model: BehavioralResponseModel, subject: Subject) -> str:
    """Stable draw identity. It excludes the model version, so parameter versions of
    one instrument share common random numbers for the same respondent and case."""
    instrument = model.instrument
    return deterministic_id(
        "survey-draw", instrument.instrument_id, instrument.question_id, subject.domain,
        subject.entity_type, subject.case_id, subject.respondent_id, subject.wave,
    )


def response_id(model: BehavioralResponseModel, subject: Subject) -> str:
    return deterministic_id(
        "survey-response", model.model_id, model.model_version, draw_key(model, subject)
    )


def respond(
    model: BehavioralResponseModel,
    *,
    root_seed: int,
    subject: Subject,
    signals: Mapping[str, float | bool],
    observed_at_us: int,
) -> SurveyResponse:
    """Draw one eligible subject's response from its realized experience.

    Two uniforms keyed by logical identity (not call order): ``score`` gives the
    latent satisfaction ``eta + logit(u)``; ``response`` decides whether it is
    reported. The same seed, model and subject always give the same record.
    """
    if subject.domain != model.instrument.population.domain:
        raise SurveyContractError("subject domain is outside the instrument's population")
    if subject.entity_type != model.instrument.population.entity_type:
        raise SurveyContractError("subject entity type is outside the instrument's population")
    features = model.features(signals)
    key = draw_key(model, subject)
    stream = f"survey.{model.instrument.instrument_id}"
    source = CounterRandomSource(root_seed)
    latent = model.linear_predictor(features) + _logistic(
        source.uniform(stream=stream, entity_id=key, mechanism="score")
    )
    answered = source.uniform(stream=stream, entity_id=key, mechanism="response") < (
        model.propensity(features, latent=latent)
    )
    scale = model.instrument.scale
    return SurveyResponse(
        response_id=response_id(model, subject),
        instrument_id=model.instrument.instrument_id,
        question_id=model.instrument.question_id,
        instrument_kind=model.instrument.kind,
        scale_low=scale.low,
        scale_high=scale.high,
        status=ResponseStatus.RESPONDED if answered else ResponseStatus.NON_RESPONSE,
        score=scale.low + _category(model.score.thresholds, latent) if answered else None,
        observed_at_us=observed_at_us,
        subject=subject,
        signals={name: float(value) for name, value in sorted(signals.items())},
        provenance=Provenance(
            model_id=model.model_id, model_version=model.model_version,
            parameters_hash=model.parameters_hash, root_seed=root_seed,
            stream=stream, draw_key=key,
        ),
    )


def _logistic(uniform: float) -> float:
    clamped = min(max(uniform, 1e-12), 1.0 - 1e-12)
    return math.log(clamped / (1.0 - clamped))


def _category(thresholds: Sequence[float], latent: float) -> int:
    return next((index for index, theta in enumerate(thresholds) if latent <= theta), len(thresholds))


class SurveySummary(BaseModel):
    """One instrument over its eligible population; the metric is over respondents only."""

    model_config = STRICT
    instrument_id: Slug
    instrument_kind: InstrumentKind
    eligible: int
    responded: int
    response_rate: float
    metric: float | None
    non_response_imputed: Literal[False] = False


def summarize(responses: Sequence[SurveyResponse]) -> SurveySummary:
    """Summarize one instrument. Mixing instruments, kinds or model versions is refused."""
    if not responses:
        raise SurveyContractError("nothing to summarize")
    first = responses[0]
    keys = {
        (r.instrument_id, r.instrument_kind, r.provenance.model_id, r.provenance.model_version)
        for r in responses
    }
    if len(keys) != 1:
        raise SurveyContractError("instruments and model versions are not interchangeable")
    scores = [r.score for r in responses if r.score is not None]
    return SurveySummary(
        instrument_id=first.instrument_id,
        instrument_kind=first.instrument_kind,
        eligible=len(responses),
        responded=len(scores),
        response_rate=len(scores) / len(responses),
        metric=metric_value(first.instrument_kind, scores),
    )


def check_claim_kind(kind: GroundTruthKind | str) -> GroundTruthKind:
    """Accept only claim kinds that a synthetic survey response can support."""
    resolved = GroundTruthKind(kind)
    if resolved not in ALLOWED_CLAIM_KINDS:
        raise SurveyContractError(
            f"{resolved} claims are not supported by synthetic, assumed survey responses"
        )
    return resolved
