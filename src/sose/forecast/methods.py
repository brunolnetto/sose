"""The three v1 forecast methods and their insufficient-data rules (ADR-0016 §3).

Every method is a fixed linear combination of the last ``window`` observed
buckets before the cutoff: ``F = sum(w_j * y_j)`` with weights that depend only
on the policy. This makes each forecast:

- pure: no state carried between forecasts, so a restart recomputes it exactly;
- auditable: the record keeps the inputs, and ``recompute`` checks the value;
- analysable: the weights give the error variance used by mechanistic claims.

The weights, for the window ``y_{c-n} .. y_{c-1}`` before cutoff ``c``:

- naive (n = 1): ``w = 1`` on ``y_{c-1}``;
- moving average (n = window): ``w = 1/n`` on each;
- exponential smoothing (n = window, smoothing ``a``): the recursion
  ``l = y_{c-n}``, then ``l = a*y + (1-a)*l`` for each later bucket, gives
  ``w_0 = (1-a)^(n-1)`` and ``w_j = a*(1-a)^(n-1-j)`` for ``j >= 1``.

The forecast value is ``math.fsum`` of ``w_j * y_j`` in index order. A window
that is not fully observed (it starts before bucket 0, or a bucket in it has no
observation) gives no value: the forecast is recorded as insufficient data.
Nothing is imputed, and the window is never shrunk.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from .contract import (
    ForecastContractError,
    ForecastLeakageError,
    ForecastMethod,
    ForecastPolicy,
    is_number,
)


@dataclass(frozen=True)
class MethodOutcome:
    inputs: tuple[tuple[int, float], ...]
    value: float | None
    reason: str | None


def window(policy: ForecastPolicy) -> int:
    return 1 if policy.method is ForecastMethod.NAIVE else int(policy.params["window"])


def weights(policy: ForecastPolicy) -> tuple[float, ...]:
    """Weights on the window, oldest first. They sum to 1."""
    n = window(policy)
    if policy.method is ForecastMethod.MOVING_AVERAGE:
        return (1.0 / n,) * n
    if policy.method is ForecastMethod.EXPONENTIAL_SMOOTHING:
        alpha = float(policy.params["alpha"])
        return ((1 - alpha) ** (n - 1),) + tuple(
            alpha * (1 - alpha) ** (n - 1 - j) for j in range(1, n))
    return (1.0,)


def check_history(history: Mapping[int, float], cutoff: int) -> None:
    """Refuse leakage and malformed observations before any method runs."""
    for index, value in history.items():
        if not isinstance(index, int) or isinstance(index, bool) or index < 0:
            raise ForecastContractError(f"history index {index!r} must be an integer >= 0")
        if index >= cutoff:
            raise ForecastLeakageError(
                f"history bucket {index} is at or after the cutoff bucket {cutoff}")
        if not is_number(value):
            raise ForecastContractError(f"history bucket {index}: value must be a finite number")


def forecast(policy: ForecastPolicy, history: Mapping[int, float], target_index: int) -> MethodOutcome:
    """Forecast bucket ``target_index`` from buckets strictly before its cutoff."""
    cutoff = policy.cutoff_index(target_index)
    if cutoff < 0:
        raise ForecastContractError("target_index is before the first forecastable bucket")
    check_history(history, cutoff)
    n = window(policy)
    first = cutoff - n
    if first < 0:
        return MethodOutcome((), None, f"window of {n} needs {n} buckets before the cutoff; "
                                       f"only {cutoff} exist")
    indexes = range(first, cutoff)
    missing = [index for index in indexes if index not in history]
    if missing:
        return MethodOutcome((), None, f"window buckets without observation: {missing}")
    inputs = tuple((index, history[index]) for index in indexes)
    return MethodOutcome(inputs, combine(policy, inputs), None)


def combine(policy: ForecastPolicy, inputs: tuple[tuple[int, float], ...]) -> float:
    return math.fsum(w * value for w, (_, value) in zip(weights(policy), inputs, strict=True))
