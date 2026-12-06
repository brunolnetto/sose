"""Forecast error, aggregation and ground-truth eligibility (ADR-0016 §5, §6).

Per bucket ``t`` with a forecast ``F_t`` and an actual ``A_t`` the error is
``e_t = F_t - A_t`` (positive = over-forecast). Over the ``n`` eligible pairs of
one comparable population (one owner, one pinned policy):

- ``bias = sum(e_t) / n``;
- ``mae = sum(|e_t|) / n``; ``rmse = sqrt(sum(e_t^2) / n)``;
- ``wape = sum(|e_t|) / sum(|A_t|)``, ineligible when ``sum(|A_t|) = 0``;
- ``accuracy = 1 - wape`` (the catalog's ``forecast_accuracy``), ineligible with it;
- ``mape = sum(|e_t| / |A_t|) / n``, ineligible when any ``A_t = 0`` (zero actuals
  are never dropped silently).

A pair is not eligible when the forecast had insufficient data or no actual was
observed for its bucket; it is counted in ``excluded`` with its reason. With no
eligible pair every metric is ineligible.

The only MECHANISTIC claim in v1 is the bias under a declared demand model of
independent Poisson counts per bucket with a constant rate: every method's
weights sum to 1, so ``E[e_t] = 0``, and ``Var(bias)`` is exact from the weights.
No other expectation (accuracy, WAPE, MAPE) is derived; their claims are
ineligible, as is the bias without a declared demand model.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sose.organizational.domain_reference_ground_truth import (
    GroundTruthClaim,
    GroundTruthComparisonKind,
    GroundTruthComparisonRule,
    GroundTruthKind,
    GroundTruthTargetKind,
)

from .contract import ForecastContractError, ForecastRecord, ForecastStatus, is_number
from .methods import weights


@dataclass(frozen=True)
class Actual:
    """The observed value of one bucket, known only once the bucket has ended."""

    target_index: int
    value: float
    observed_at: str

    def __post_init__(self) -> None:
        if not is_number(self.value):
            raise ForecastContractError("an actual must be a finite number")


@dataclass(frozen=True)
class ErrorSummary:
    policy_sha256: str
    n: int
    excluded: tuple[tuple[int, str], ...]
    metrics: Mapping[str, float]
    ineligible: Mapping[str, str]


def _check_actual(record: ForecastRecord, actual: Actual) -> None:
    if actual.target_index != record.target_index:
        raise ForecastContractError("actual and forecast are for different buckets")
    observed = datetime.fromisoformat(actual.observed_at)
    if observed.tzinfo is None or observed < datetime.fromisoformat(record.period_end):
        raise ForecastContractError(
            f"actual of bucket {record.target_index} observed before the bucket ended")


def pairs(records: Sequence[ForecastRecord], actuals: Mapping[int, Actual]):
    """Split one population into eligible ``(record, actual)`` pairs and exclusions."""
    if len({(r.owner_id, r.policy_sha256) for r in records}) > 1:
        raise ForecastContractError("errors aggregate one owner and one pinned policy only")
    eligible, excluded = [], []
    for record in sorted(records, key=lambda r: r.target_index):
        actual = actuals.get(record.target_index)
        if record.status is ForecastStatus.INSUFFICIENT_DATA:
            excluded.append((record.target_index, f"insufficient data: {record.reason}"))
        elif actual is None:
            excluded.append((record.target_index, "no actual observed for the bucket"))
        else:
            _check_actual(record, actual)
            eligible.append((record, actual))
    return eligible, excluded


def summarize(records: Sequence[ForecastRecord], actuals: Mapping[int, Actual]) -> ErrorSummary:
    eligible, excluded = pairs(records, actuals)
    sha = records[0].policy_sha256 if records else ""
    n = len(eligible)
    if n == 0:
        reason = "no eligible forecast/actual pair"
        return ErrorSummary(sha, 0, tuple(excluded), {},
                            dict.fromkeys(("bias", "mae", "rmse", "wape", "accuracy", "mape"),
                                          reason))
    errors = [record.value - actual.value for record, actual in eligible]
    absolute = [abs(actual.value) for _, actual in eligible]
    metrics = {"bias": math.fsum(errors) / n, "mae": math.fsum(map(abs, errors)) / n,
               "rmse": math.sqrt(math.fsum(e * e for e in errors) / n)}
    ineligible = {}
    total = math.fsum(absolute)
    if total == 0:
        ineligible["wape"] = ineligible["accuracy"] = "sum of |actual| is zero"
    else:
        metrics["wape"] = math.fsum(map(abs, errors)) / total
        metrics["accuracy"] = 1 - metrics["wape"]
    if 0 in absolute:
        ineligible["mape"] = "an actual is zero"
    else:
        metrics["mape"] = math.fsum(abs(e) / a for e, a in zip(errors, absolute, strict=True)) / n
    return ErrorSummary(sha, n, tuple(excluded), metrics, ineligible)


@dataclass(frozen=True)
class PoissonDemand:
    """Declared demand model: independent Poisson counts per bucket, one rate."""

    rate_per_period: float
    source: str

    def __post_init__(self) -> None:
        if not is_number(self.rate_per_period) or self.rate_per_period <= 0:
            raise ForecastContractError("rate_per_period must be finite and > 0")
        if not self.source.strip():
            raise ForecastContractError("a demand model names the configuration it comes from")


def bias_variance(records: Sequence[ForecastRecord], rate: float) -> float:
    """Exact ``Var(bias)`` when every bucket is an independent Poisson(rate) count."""
    n = len(records)
    coefficient: dict[int, float] = defaultdict(float)
    for record in records:
        for w, (index, _) in zip(weights(record.policy), record.inputs, strict=True):
            coefficient[index] += w / n
        coefficient[record.target_index] -= 1 / n
    return rate * math.fsum(c * c for c in coefficient.values())


def _claim(records, *, metric, expected, tolerance, assumptions, eligibility, reason):
    policy = records[0].policy if records else None
    name = policy.name if policy else "empty"
    target = f"{policy.target}.{metric}" if policy else metric
    return GroundTruthClaim(
        claim_id=f"forecast.mechanistic.{metric}.{name}", kind=GroundTruthKind.MECHANISTIC,
        target_kind=GroundTruthTargetKind.METRIC, target_name=target, expected=expected,
        comparison_rule=GroundTruthComparisonRule(
            kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=tolerance),
        assumptions=assumptions, eligibility_rule=eligibility, eligible=reason is None,
        ineligibility_reason=reason,
        provenance=(f"forecast policy sha256 {records[0].policy_sha256 if records else 'none'}",),
    )


def bias_claim(records: Sequence[ForecastRecord], actuals: Mapping[int, Actual],
               demand: PoissonDemand | None, *, z: float = 4.0, min_pairs: int = 10
               ) -> GroundTruthClaim:
    """The MECHANISTIC bias expectation, or an ineligible claim saying why there is none."""
    eligible, _ = pairs(records, actuals)
    issued = [record for record, _ in eligible]
    reason, tolerance = None, 1.0
    if demand is None:
        reason = "no declared demand model: the bias expectation is not derivable"
    elif len(issued) < min_pairs:
        reason = f"{len(issued)} eligible pairs is below the minimum {min_pairs}"
    else:
        tolerance = z * math.sqrt(bias_variance(issued, demand.rate_per_period))
    assumptions = ("bucket counts are independent Poisson with the declared constant rate",
                   "the method weights sum to 1, so E[forecast - actual] = 0",
                   f"tolerance is {z} standard deviations of the exact bias variance")
    if demand is not None:
        assumptions += (f"demand rate {demand.rate_per_period} per bucket from {demand.source}",)
    return _claim(records, metric="forecast_bias", expected=0.0, tolerance=tolerance,
                  assumptions=assumptions,
                  eligibility=f"declared Poisson demand model and >= {min_pairs} eligible pairs",
                  reason=reason)


def accuracy_claim(records: Sequence[ForecastRecord]) -> GroundTruthClaim:
    """Accuracy has no derived expectation in v1; its claim is always ineligible."""
    return _claim(records, metric="forecast_accuracy", expected=0.0, tolerance=1.0,
                  assumptions=("no closed-form expectation of WAPE is declared in contract v1",),
                  eligibility="a derived expectation of WAPE for the demand model",
                  reason="no derivable expectation of forecast accuracy")
