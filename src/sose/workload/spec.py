"""``WorkloadSpec``: the validated, versioned, domain-neutral workload contract (FR-1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from sose.forecast.contract import ForecastPolicy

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


_US = timedelta(microseconds=1)
# Only used to validate a declared policy before the job's ``start_at`` is known.
_PLACEHOLDER_ORIGIN = datetime(2000, 1, 1, tzinfo=UTC).isoformat()


class ForecastPolicySpec(BaseModel):
    """One forecast policy declared before the run (ADR-0016 §3, §5).

    The policy's grid origin is the job's ``start_at`` and its period is the
    forecast block's ``period``; both are fixed when the job is initialized.
    """

    model_config = _STRICT
    name: str
    target: str
    method: Literal["naive", "moving_average", "exponential_smoothing"]
    params: dict[str, int | float] = Field(default_factory=dict)
    horizon: int = Field(default=1, ge=1)
    # Opt-in (#756): a declared policy of the same target and horizon to be scored
    # against on common buckets; omitted from the canonical JSON when unset.
    baseline: str | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_baseline(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.baseline is None:
            data.pop("baseline", None)
        return data

    def policy(self, *, origin: str, period: timedelta, history_source: str) -> ForecastPolicy:
        return ForecastPolicy(name=self.name, target=self.target, kind="demand",
                              method=self.method, params=self.params, horizon=self.horizon,
                              origin=origin, period_us=period // _US,
                              history_source=history_source)


class WorkloadForecast(BaseModel):
    """Opt-in demand forecasts over the workload's own arrivals (#755, ADR-0016).

    Forecast buckets are ``[start_at + k*period, start_at + (k+1)*period)``. The
    series stops at ``horizon.until``: only the ``until // period`` full buckets
    are forecast and observed.
    """

    model_config = _STRICT
    period: timedelta = Field(gt=timedelta(0))
    policies: tuple[ForecastPolicySpec, ...] = Field(min_length=1)
    # Minimum eligible pairs of the MECHANISTIC bias claim, fixed before the run.
    min_pairs: int = Field(default=10, ge=1)

    @model_validator(mode="after")
    def _declared(self) -> WorkloadForecast:
        names = [policy.name for policy in self.policies]
        if len(set(names)) != len(names):
            raise ValueError("forecast policy names must be unique")
        for policy in self.policies:
            policy.policy(origin=_PLACEHOLDER_ORIGIN, period=self.period, history_source="declared")
        by_name = {policy.name: policy for policy in self.policies}
        for policy in self.policies:
            if policy.baseline is not None:
                _check_baseline(policy, by_name.get(policy.baseline))
        return self


def _check_baseline(policy: ForecastPolicySpec, baseline: ForecastPolicySpec | None) -> None:
    """A baseline is another declared policy forecasting the same buckets."""
    if baseline is None:
        raise ValueError(f"policy {policy.name!r} names an undeclared baseline {policy.baseline!r}")
    if baseline is policy:
        raise ValueError(f"policy {policy.name!r} cannot be its own baseline")
    if (baseline.target, baseline.horizon) != (policy.target, policy.horizon):
        raise ValueError(f"policy {policy.name!r} and its baseline {baseline.name!r} must share "
                         "target and horizon")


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
    # Opt-in demand forecasts (#755); omitted from the canonical JSON when unset.
    forecast: WorkloadForecast | None = None

    @model_validator(mode="after")
    def _finite(self) -> WorkloadSpec:
        if self.horizon is None and not isinstance(self.arrival, ScheduledArrivals):
            raise ValueError("poisson and deterministic arrivals require a horizon")
        if self.forecast is not None:
            _check_forecast_horizon(self.forecast, self.horizon)
        return self

    @model_serializer(mode="wrap")
    def _omit_unset_forecast(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.forecast is None:
            data.pop("forecast", None)
        return data

    def with_seed(self, seed: int) -> WorkloadSpec:
        return self if self.seed is not None else self.model_copy(update={"seed": seed})

    def canonical_json(self) -> str:
        return self.model_dump_json()


def _check_forecast_horizon(forecast: WorkloadForecast, horizon: WorkloadHorizon | None) -> None:
    """The demand series needs a time horizon and no case cap.

    A ``max_cases`` cap stops arrivals at a count, so the buckets after it would
    record the cap, not demand; ``until`` bounds the series instead.
    """
    if horizon is None or horizon.until is None:
        raise ValueError("forecast requires horizon.until: the demand series ends there")
    if horizon.max_cases is not None:
        raise ValueError("forecast does not allow horizon.max_cases: a case cap truncates demand")
    if horizon.until < forecast.period:
        raise ValueError("forecast period must not exceed horizon.until")
