"""Paired comparison of a forecast policy with its declared baseline (#756).

A workload policy may name, before the run, another declared policy of the same
target and horizon as its ``baseline`` (typically ``naive``). Both are scored on
the same buckets: the eligible pairs (ADR-0016 §6) they have in common. With
``e_t`` and ``b_t`` the errors of the policy and of the baseline over those
``n`` buckets:

- ``mae = Σ|e_t| / n`` and ``baseline_mae = Σ|b_t| / n``;
- ``relative_mae = mae / baseline_mae``, ineligible when ``n = 0`` or
  ``baseline_mae = 0`` (a perfect baseline leaves no ratio to report);
- ``mae_skill = 1 − relative_mae``: positive when the policy beats the baseline.

The comparison is descriptive simulated output. No expectation of it is
derived, so it is never a ground-truth claim.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sose.forecast import Actual, ForecastRecord, pairs


@dataclass(frozen=True, slots=True)
class BaselineComparison:
    baseline: str
    baseline_sha256: str
    # Buckets both policies have an eligible pair for, in order.
    buckets: tuple[int, ...]
    metrics: Mapping[str, float]
    ineligible: Mapping[str, str]

    @property
    def n(self) -> int:
        return len(self.buckets)

    @property
    def beats_baseline(self) -> bool | None:
        """``relative_mae < 1``; ``None`` when the ratio is ineligible."""
        ratio = self.metrics.get("relative_mae")
        return None if ratio is None else ratio < 1


def _errors(records: Sequence[ForecastRecord], actuals: Mapping[int, Actual]) -> dict[int, float]:
    eligible, _ = pairs(records, actuals)
    return {record.target_index: record.value - actual.value for record, actual in eligible}


def compare(records: Sequence[ForecastRecord], baseline_records: Sequence[ForecastRecord],
            actuals: Mapping[int, Actual], *, baseline: str, baseline_sha256: str
            ) -> BaselineComparison:
    """Score ``records`` against ``baseline_records`` on their common eligible buckets."""
    own, base = _errors(records, actuals), _errors(baseline_records, actuals)
    buckets = tuple(sorted(own.keys() & base.keys()))
    if not buckets:
        reason = "no bucket has an eligible pair for both the policy and its baseline"
        return BaselineComparison(baseline, baseline_sha256, (), {},
                                  dict.fromkeys(("mae", "baseline_mae", "relative_mae", "mae_skill"),
                                                reason))
    n = len(buckets)
    metrics = {"mae": math.fsum(abs(own[t]) for t in buckets) / n,
               "baseline_mae": math.fsum(abs(base[t]) for t in buckets) / n}
    ineligible = {}
    if metrics["baseline_mae"] == 0:
        ineligible["relative_mae"] = ineligible["mae_skill"] = "baseline MAE is zero"
    else:
        metrics["relative_mae"] = metrics["mae"] / metrics["baseline_mae"]
        metrics["mae_skill"] = 1 - metrics["relative_mae"]
    return BaselineComparison(baseline, baseline_sha256, buckets, metrics, ineligible)
