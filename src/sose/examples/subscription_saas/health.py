"""Subscription lifecycle health: a derived composite with assumed weights (#747).

Health is **not** a survey instrument and **not** an observation. It is a
deterministic weighted sum, on 0..100, of a few lifecycle facts that the domain
persists (``experience``), with weights declared ASSUMED in a versioned document
under ``health_models/``. No draw, no seed.

- **Components** come from a fixed table (``COMPONENTS``); a document cannot add
  one. No component reads a survey response (CSAT, NPS) or any other score, so
  health never explains itself with the metric it would be compared with.
- **Shared features.** ``provisioning`` is also a survey signal. A correlation
  between health and CSAT or NPS is therefore partly by construction and is no
  independent evidence about either.
- **Population.** Every observed subscription whose term started and that has
  not ended by the window end (customer identity is not needed: health describes
  a subscription, not a respondent). Ended subscriptions have no health.
- **Not covered.** Product usage, billing, payment failures, renewals and support
  are not persisted by the domain; health v1 is lifecycle health only and must
  not be read as product engagement.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import files
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field, StringConstraints, model_validator

from sose.examples.subscription_saas.experience import ACTIVE, ENDED, SubscriptionExperience
from sose.survey import SurveyContractError
from sose.survey.instruments import STRICT
from sose.survey.model import Version

HEALTH_MODEL = "saas-lifecycle-health-v1.json"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _worst_wait_hours(experience: SubscriptionExperience) -> float:
    """Longest wait for an entitlement switch: committed, or still open at the window end."""
    waits = [((change.provisioned_at or experience.observed_until) - change.applied_at).total_seconds() / 3600
             for change in experience.plan_changes if change.applied_at is not None]
    return max(waits, default=0.0)


# Component name -> (value in 0..1 from the persisted experience, 1 is healthy; uses ``cap``).
COMPONENTS: dict[str, tuple[Callable[[SubscriptionExperience, float | None], float], bool]] = {
    "retained": (lambda e, _cap: float(e.state == ACTIVE), False),
    "no_cancellation_request": (lambda e, _cap: float(e.cancellation_requests == 0), False),
    "provisioning": (lambda e, cap: 1.0 - min(_worst_wait_hours(e) / cast(float, cap), 1.0), True),
}


class HealthComponent(BaseModel):
    model_config = STRICT
    name: str
    source: Text
    weight: float = Field(gt=0, le=1)
    cap: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _known(self) -> HealthComponent:
        if self.name not in COMPONENTS:
            raise ValueError(f"unknown health component {self.name!r}; components are {sorted(COMPONENTS)}")
        if COMPONENTS[self.name][1] != (self.cap is not None):
            raise ValueError(f"component {self.name!r} {'needs' if COMPONENTS[self.name][1] else 'takes no'} cap")
        return self


class HealthModel(BaseModel):
    """One versioned, ASSUMED health derivation. The weights are not estimated from data."""

    model_config = STRICT
    contract: Literal["sose.saas-lifecycle-health"]
    contract_version: Literal["1.0"]
    model_id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]*$", max_length=64)]
    model_version: Version
    kind: Literal["derived_composite"]
    parameter_status: Literal["assumed"]
    rationale: Text
    scale_low: Literal[0] = 0
    scale_high: Literal[100] = 100
    components: tuple[HealthComponent, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _weights(self) -> HealthModel:
        names = [component.name for component in self.components]
        if len(set(names)) != len(names):
            raise ValueError("duplicate health component")
        if abs(sum(component.weight for component in self.components) - 1.0) > 1e-9:
            raise ValueError("health weights must sum to 1")
        return self

    @property
    def parameters_hash(self) -> str:
        return "sha256:" + hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def components_of(self, experience: SubscriptionExperience) -> dict[str, float]:
        return {c.name: COMPONENTS[c.name][0](experience, c.cap) for c in self.components}

    def score(self, components: dict[str, float]) -> float:
        return 100.0 * sum(c.weight * components[c.name] for c in self.components)


def parse_health_model(data: str | bytes) -> HealthModel:
    try:
        return HealthModel.model_validate_json(data)
    except ValueError as error:
        raise SurveyContractError(str(error)) from error


def load_health_model(name: str = HEALTH_MODEL) -> HealthModel:
    return parse_health_model(files(__package__).joinpath("health_models", name).read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class SubscriptionHealth:
    subscription_id: str
    customer_id: str | None
    components: dict[str, float]
    score: float


@dataclass(frozen=True, slots=True)
class HealthResult:
    """Health of every live subscription. Labels are fixed: derived, assumed, not observed."""

    model_id: str
    model_version: str
    parameters_hash: str
    scores: tuple[SubscriptionHealth, ...]
    subscriptions: int
    ended: int
    kind: str = "derived_composite"
    parameter_status: str = "assumed"
    observed: bool = False

    @property
    def mean(self) -> float | None:
        return sum(s.score for s in self.scores) / len(self.scores) if self.scores else None


def health(model: HealthModel, experiences) -> HealthResult:
    scores = []
    for experience in experiences:
        if experience.state == ENDED:
            continue
        components = model.components_of(experience)
        scores.append(SubscriptionHealth(subscription_id=experience.subscription_id,
                                         customer_id=experience.customer_id,
                                         components=components, score=model.score(components)))
    return HealthResult(model_id=model.model_id, model_version=model.model_version,
                        parameters_hash=model.parameters_hash, scores=tuple(scores),
                        subscriptions=len(experiences), ended=len(experiences) - len(scores))
