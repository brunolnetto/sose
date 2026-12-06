"""The v1 behavioral response model: experience signals, ordered-logit score, non-response.

Every parameter is ASSUMED (ADR-0014). The module is pure: no persistence, no I/O.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from sose.survey.instruments import STRICT, Instrument, InstrumentKind, Slug, SurveyContractError

CONTRACT = "sose.behavioral-response"
CONTRACT_VERSION = "1.0"
RESERVED_SOURCE_PREFIX = "survey."
"""Responses live under ``survey.``; a signal may never read them back (no leakage)."""
RESERVED_SIGNAL_NAMES = frozenset(
    {"score", "response", "responded", "status", *(kind.value for kind in InstrumentKind)}
)
Version = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]*\.(0|[1-9][0-9]*)$")]
Finite = Annotated[float, Field(allow_inf_nan=False)]


class SignalKind(StrEnum):
    DURATION = "duration"
    COUNT = "count"
    FLAG = "flag"
    RATIO = "ratio"


class Effect(StrEnum):
    """The assumed direction of a signal's effect on the score."""

    POSITIVE = "positive"
    NEGATIVE = "negative"


class NonResponseMechanism(StrEnum):
    MCAR = "mcar"
    """Missing completely at random: a constant response probability."""
    MAR = "mar"
    """Missing at random given observed experience signals."""
    MNAR = "mnar"
    """Selective on the respondent's latent satisfaction (not ignorable)."""


class Signal(BaseModel):
    """One observed experience attribute and its normalization.

    ``source`` names the persisted field the domain adapter reads. The model sees
    ``clip((value - center) / spread, -cap, cap)``.
    """

    model_config = STRICT
    name: Slug
    source: Annotated[str, StringConstraints(min_length=1)]
    kind: SignalKind
    unit: Annotated[str, StringConstraints(min_length=1)]
    center: Finite = 0.0
    spread: Finite = Field(default=1.0, gt=0)
    cap: Finite = Field(default=3.0, gt=0)

    @model_validator(mode="after")
    def _no_leakage(self) -> Signal:
        if self.name in RESERVED_SIGNAL_NAMES or self.source.startswith(RESERVED_SOURCE_PREFIX):
            raise ValueError(f"signal {self.name!r} would read a survey response (leakage)")
        return self

    def normalize(self, value: float | bool) -> float:
        raw = _check_value(self, value)
        return max(-self.cap, min(self.cap, (raw - self.center) / self.spread))


def _check_value(signal: Signal, value: float | bool) -> float:
    raw = float(value)
    if not math.isfinite(raw):
        raise SurveyContractError(f"signal {signal.name!r} is not finite")
    if signal.kind is SignalKind.FLAG and raw not in (0.0, 1.0):
        raise SurveyContractError(f"flag signal {signal.name!r} must be 0 or 1")
    if signal.kind is not SignalKind.RATIO and raw < 0:
        raise SurveyContractError(f"{signal.kind} signal {signal.name!r} must be >= 0")
    return raw


class ScoreTerm(BaseModel):
    """``coefficient`` on the logit scale; its sign must agree with ``effect``."""

    model_config = STRICT
    coefficient: Finite
    effect: Effect

    @model_validator(mode="after")
    def _signed(self) -> ScoreTerm:
        if self.coefficient == 0:
            raise ValueError("a score term needs a non-zero coefficient; omit the signal instead")
        if (self.coefficient > 0) != (self.effect is Effect.POSITIVE):
            raise ValueError(f"coefficient sign disagrees with the declared {self.effect} effect")
        return self


class ScoreModel(BaseModel):
    """Ordered logit: ``P(Y <= low + j) = sigmoid(thresholds[j] - eta)``."""

    model_config = STRICT
    thresholds: tuple[Finite, ...] = Field(min_length=1)
    terms: dict[Slug, ScoreTerm] = Field(min_length=1)

    @model_validator(mode="after")
    def _increasing(self) -> ScoreModel:
        pairs = zip(self.thresholds, self.thresholds[1:], strict=False)
        if any(later <= earlier for earlier, later in pairs):
            raise ValueError("thresholds must be strictly increasing")
        return self


class ResponseModel(BaseModel):
    """Who answers: ``logit(p) = logit(base_rate) + sum(gamma * x) + latent_weight * latent``."""

    model_config = STRICT
    mechanism: NonResponseMechanism
    base_rate: Finite = Field(gt=0, le=1)
    terms: dict[Slug, Finite] = Field(default_factory=dict)
    latent_weight: Finite = 0.0

    @model_validator(mode="after")
    def _consistent(self) -> ResponseModel:
        selective = any(gamma != 0 for gamma in self.terms.values())
        expected = _mechanism(selective=selective, latent=self.latent_weight != 0)
        if self.mechanism is not expected:
            raise ValueError(f"parameters imply {expected} non-response, not {self.mechanism}")
        if self.base_rate == 1 and self.mechanism is not NonResponseMechanism.MCAR:
            raise ValueError("base_rate 1 is only valid for complete (mcar) response")
        return self


def _mechanism(*, selective: bool, latent: bool) -> NonResponseMechanism:
    if latent:
        return NonResponseMechanism.MNAR
    return NonResponseMechanism.MAR if selective else NonResponseMechanism.MCAR


class BehavioralResponseModel(BaseModel):
    """One versioned, explicitly ASSUMED response model for one instrument."""

    model_config = STRICT
    contract: Literal["sose.behavioral-response"] = CONTRACT
    contract_version: Literal["1.0"] = CONTRACT_VERSION
    model_id: Slug
    model_version: Version
    parameter_status: Literal["assumed"] = "assumed"
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    instrument: Instrument
    signals: tuple[Signal, ...] = Field(min_length=1)
    score: ScoreModel
    response: ResponseModel

    @model_validator(mode="after")
    def _coherent(self) -> BehavioralResponseModel:
        names = [signal.name for signal in self.signals]
        if len(set(names)) != len(names):
            raise ValueError("duplicate signal name")
        unknown = (self.score.terms.keys() | self.response.terms.keys()) - set(names)
        if unknown:
            raise ValueError(f"terms reference undeclared signals: {sorted(unknown)}")
        if len(self.score.thresholds) != self.instrument.scale.points - 1:
            raise ValueError("an ordered logit needs one threshold fewer than scale points")
        return self

    def canonical_json(self) -> str:
        return self.model_dump_json()

    @property
    def parameters_hash(self) -> str:
        """``sha256:`` of the canonical JSON; recorded in every response's provenance."""
        return "sha256:" + hashlib.sha256(self.canonical_json().encode()).hexdigest()

    def features(self, values: Mapping[str, float | bool]) -> dict[str, float]:
        """Normalize exactly the declared signals; a missing signal is never imputed."""
        declared = {signal.name for signal in self.signals}
        if set(values) != declared:
            missing, extra = sorted(declared - set(values)), sorted(set(values) - declared)
            raise SurveyContractError(f"signals unavailable {missing} or undeclared {extra}")
        return {signal.name: signal.normalize(values[signal.name]) for signal in self.signals}

    def linear_predictor(self, features: Mapping[str, float]) -> float:
        return sum(term.coefficient * features[name] for name, term in self.score.terms.items())

    def category_probabilities(self, values: Mapping[str, float | bool]) -> tuple[float, ...]:
        """Expected score distribution given realized experience (a MECHANISTIC reference)."""
        eta = self.linear_predictor(self.features(values))
        cumulative = [_sigmoid(theta - eta) for theta in self.score.thresholds] + [1.0]
        return tuple(high - low for low, high in zip([0.0, *cumulative], cumulative, strict=False))

    def response_probability(self, values: Mapping[str, float | bool]) -> float:
        """Closed-form response probability; MNAR depends on the latent and has none in v1."""
        if self.response.mechanism is NonResponseMechanism.MNAR:
            raise SurveyContractError("mnar response probability depends on the latent score")
        return self.propensity(self.features(values), latent=0.0)

    def propensity(self, features: Mapping[str, float], *, latent: float) -> float:
        if self.response.base_rate == 1:
            return 1.0
        logit = math.log(self.response.base_rate / (1 - self.response.base_rate))
        logit += sum(gamma * features[name] for name, gamma in self.response.terms.items())
        return _sigmoid(logit + self.response.latent_weight * latent)


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp = math.exp(value)
    return exp / (1.0 + exp)


def parse_model(data: str | bytes | Mapping) -> BehavioralResponseModel:
    """Validate a model document; every violation becomes :class:`SurveyContractError`."""
    try:
        if isinstance(data, Mapping):
            return BehavioralResponseModel.model_validate(data)
        return BehavioralResponseModel.model_validate_json(data)
    except ValueError as error:
        raise SurveyContractError(str(error)) from error
