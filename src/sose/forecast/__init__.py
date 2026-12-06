"""Forecast contract v1 (ADR-0016).

A domain-neutral contract for forecasts issued by a simulated planning step:
pre-declared policies, three deterministic methods (naive, moving average,
exponential smoothing), a durable registry of immutable records, and error
metrics with explicit ground-truth eligibility. Domain adapters (#755-#757)
build histories and call ``registry.issue``; nothing here selects a demand
source.
"""

from .contract import (
    CONTRACT,
    CONTRACT_VERSION,
    DATA_ORIGIN,
    ForecastContractError,
    ForecastKind,
    ForecastLeakageError,
    ForecastMethod,
    ForecastPolicy,
    ForecastRecord,
    ForecastStatus,
    forecast_id,
    policy_id,
)
from .evaluation import (
    Actual,
    ErrorSummary,
    PoissonDemand,
    accuracy_claim,
    bias_claim,
    bias_variance,
    pairs,
    summarize,
)
from .methods import MethodOutcome, forecast, weights
from .registry import (
    FORECAST_TYPE,
    POLICY_TYPE,
    ForecastConflictError,
    build_record,
    get,
    issue,
    records,
    register_forecast_types,
)

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "DATA_ORIGIN",
    "FORECAST_TYPE",
    "POLICY_TYPE",
    "Actual",
    "ErrorSummary",
    "ForecastConflictError",
    "ForecastContractError",
    "ForecastKind",
    "ForecastLeakageError",
    "ForecastMethod",
    "ForecastPolicy",
    "ForecastRecord",
    "ForecastStatus",
    "MethodOutcome",
    "PoissonDemand",
    "accuracy_claim",
    "bias_claim",
    "bias_variance",
    "build_record",
    "forecast",
    "forecast_id",
    "get",
    "issue",
    "pairs",
    "policy_id",
    "records",
    "register_forecast_types",
    "summarize",
    "weights",
]
