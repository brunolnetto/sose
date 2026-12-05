"""``WorkloadSpec``: the validated, versioned, domain-neutral workload contract (FR-1)."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

_STRICT = ConfigDict(extra="forbid", frozen=True)


class PoissonArrivals(BaseModel):
    """Exponential inter-arrival times: ``rate`` arrivals per ``per`` on average."""

    model_config = _STRICT
    kind: Literal["poisson"]
    rate: float = Field(gt=0, allow_inf_nan=False)
    per: timedelta = Field(default=timedelta(hours=1), gt=timedelta(0))


class DeterministicArrivals(BaseModel):
    """One arrival every ``interval``, the first ``offset`` after ``start_at``."""

    model_config = _STRICT
    kind: Literal["deterministic"]
    interval: timedelta = Field(gt=timedelta(0))
    offset: timedelta = Field(default=timedelta(0), ge=timedelta(0))


class ScheduledArrivals(BaseModel):
    """Arrivals at explicit, strictly increasing offsets from ``start_at``."""

    model_config = _STRICT
    kind: Literal["schedule"]
    at: tuple[timedelta, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _increasing(self) -> ScheduledArrivals:
        if self.at[0] < timedelta(0):
            raise ValueError("scheduled arrival offsets must be >= 0")
        if any(later <= earlier for earlier, later in zip(self.at, self.at[1:], strict=False)):
            raise ValueError("scheduled arrival offsets must be strictly increasing")
        return self


Arrival = Annotated[
    PoissonArrivals | DeterministicArrivals | ScheduledArrivals,
    Field(discriminator="kind"),
]


class WorkloadHorizon(BaseModel):
    """Where arrivals stop: a case count, a logical offset from ``start_at``, or both."""

    model_config = _STRICT
    max_cases: int | None = Field(default=None, ge=1)
    until: timedelta | None = Field(default=None, gt=timedelta(0))

    @model_validator(mode="after")
    def _bounded(self) -> WorkloadHorizon:
        if self.max_cases is None and self.until is None:
            raise ValueError("a workload horizon needs max_cases, until, or both")
        return self


class CategoricalAttribute(BaseModel):
    model_config = _STRICT
    kind: Literal["categorical"]
    weights: dict[str, float] = Field(min_length=1)

    @model_validator(mode="after")
    def _weights(self) -> CategoricalAttribute:
        values = self.weights.values()
        if any(not weight >= 0 or weight == float("inf") for weight in values):
            raise ValueError("categorical weights must be finite and >= 0")
        if not any(weight > 0 for weight in values):
            raise ValueError("at least one categorical weight must be > 0")
        return self


class UniformAttribute(BaseModel):
    model_config = _STRICT
    kind: Literal["uniform"]
    low: float = Field(allow_inf_nan=False)
    high: float = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> UniformAttribute:
        if not self.low < self.high:
            raise ValueError("uniform attribute requires low < high")
        return self


class ConstantAttribute(BaseModel):
    model_config = _STRICT
    kind: Literal["constant"]
    value: bool | int | float | str


Attribute = Annotated[
    CategoricalAttribute | UniformAttribute | ConstantAttribute,
    Field(discriminator="kind"),
]


class WorkloadSpec(BaseModel):
    """An arrival process, a horizon and per-case attribute distributions.

    ``seed`` is resolved from the domain's ``random_seed`` when the job is
    initialized and stored with the spec, so a later runtime change of
    ``random_seed`` does not change the workload's draws (TRD-0007 §6).
    """

    model_config = _STRICT
    version: Literal[1] = 1
    stream: str = Field(default="arrivals", pattern=r"^[a-z0-9][a-z0-9_.-]*$", max_length=64)
    seed: int | None = None
    arrival: Arrival
    horizon: WorkloadHorizon | None = None
    attributes: dict[str, Attribute] = Field(default_factory=dict)
    # Weight overrides per decision point and event (#698); the domain's
    # WorkloadSupport declares the points, candidates and bounds.
    decisions: dict[str, dict[str, float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _finite(self) -> WorkloadSpec:
        if self.horizon is None and not isinstance(self.arrival, ScheduledArrivals):
            raise ValueError("poisson and deterministic arrivals require a horizon")
        return self

    def with_seed(self, seed: int) -> WorkloadSpec:
        return self if self.seed is not None else self.model_copy(update={"seed": seed})

    def canonical_json(self) -> str:
        return self.model_dump_json()
