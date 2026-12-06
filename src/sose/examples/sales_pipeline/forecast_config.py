"""The opt-in pipeline forecast block of a Sales Pipeline configuration (#757).

Declared before the run and read only by workload mode: a canonical run never
issues a forecast. Every policy shares one bucket grid (origin ``start_at``,
``period``) and one ``horizon``, so the pipeline forecasts and the declared
baseline are compared on the same buckets and in the same unit. Retuning a
policy after the run started is refused by the registry pin (ADR-0016 §5).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.forecast.contract import ForecastPolicy

from .forecast_contract import (
    HISTORICAL_WIN_RATE,
    TARGET,
    PipelinePolicy,
)

_NAME = r"^[a-z0-9][a-z0-9_.:-]*$"
_US = timedelta(microseconds=1)
# Only used to validate the declared policies before ``start_at`` is bound.
_PLACEHOLDER_ORIGIN = datetime(2000, 1, 1, tzinfo=UTC).isoformat()
PIPELINE_SOURCE = ("sales_workload_deal state transitions and amount_minor strictly before "
                   "the cutoff: open stage, amount and expected close of each deal")
BASELINE_SOURCE = ("sum of amount_minor of sales_workload_deal win transitions per bucket, "
                   "buckets that ended before the cutoff")


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PipelinePolicySpec(_Frozen):
    """One pipeline forecast policy: a method and its fixed parameters."""

    name: str = Field(pattern=_NAME)
    method: Literal["stage_weighted", "historical_win_rate"]
    params: dict[str, int | float] = Field(default_factory=dict)


class BaselineSpec(_Frozen):
    """The declared baseline: a contract v1 time-series forecast of the won amount."""

    name: str = Field(pattern=_NAME)
    method: Literal["naive", "moving_average", "exponential_smoothing"] = "naive"
    params: dict[str, int | float] = Field(default_factory=dict)


class SalesForecastConfig(_Frozen):
    """Pipeline forecasts of the won amount per bucket, with a declared baseline."""

    period: timedelta = Field(gt=timedelta(0))
    # Buckets of the series: ``[start_at + k*period, start_at + (k+1)*period)``, k < buckets.
    buckets: int = Field(ge=1)
    horizon: int = Field(default=1, ge=1)
    policies: tuple[PipelinePolicySpec, ...] = Field(min_length=1)
    baseline: BaselineSpec
    # The historical_win_rate policy whose accuracy is ``sales.forecast_accuracy``.
    metric_policy: str

    @model_validator(mode="after")
    def _declared(self) -> SalesForecastConfig:
        names = [spec.name for spec in self.policies] + [self.baseline.name]
        if len(set(names)) != len(names):
            raise ValueError("forecast policy and baseline names must be unique")
        metric = {spec.name: spec for spec in self.policies}.get(self.metric_policy)
        if metric is None or metric.method != HISTORICAL_WIN_RATE:
            raise ValueError("metric_policy must name a historical_win_rate policy: an "
                             "assumed-probability forecast is never sales.forecast_accuracy")
        for spec in self.policies:
            self.pipeline_policy(spec, _PLACEHOLDER_ORIGIN)
        self.baseline_policy(_PLACEHOLDER_ORIGIN)
        return self

    def pipeline_policy(self, spec: PipelinePolicySpec, origin: str) -> PipelinePolicy:
        return PipelinePolicy(name=spec.name, target=TARGET, method=spec.method,
                              params=spec.params, horizon=self.horizon, origin=origin,
                              period_us=self.period // _US, history_source=PIPELINE_SOURCE)

    def baseline_policy(self, origin: str) -> ForecastPolicy:
        return ForecastPolicy(name=self.baseline.name, target=TARGET, kind="demand",
                              method=self.baseline.method, params=self.baseline.params,
                              horizon=self.horizon, origin=origin,
                              period_us=self.period // _US, history_source=BASELINE_SOURCE)
