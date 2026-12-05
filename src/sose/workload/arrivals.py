"""Pure, order-independent arrival times (FR-4, TRD-0007 §6)."""

from __future__ import annotations

import math
from datetime import timedelta

from sose.core.randomness import CounterRandomSource
from sose.workload.spec import (
    DeterministicArrivals,
    PoissonArrivals,
    ScheduledArrivals,
    WorkloadSpec,
)

_US = timedelta(microseconds=1)


def _us(value: timedelta) -> int:
    return value // _US


def draw(spec: WorkloadSpec, *, domain: str, index: int, mechanism: str) -> float:
    """One U[0, 1) draw keyed by seed, domain, stream, case index and mechanism."""
    if spec.seed is None:
        raise ValueError("workload seed is not resolved")
    return CounterRandomSource(root_seed=spec.seed).uniform(
        stream=f"workload/{spec.stream}",
        entity_id=(domain, index),
        mechanism=mechanism,
    )


def _raw_offset_us(spec: WorkloadSpec, *, domain: str, index: int, previous_us: int) -> int | None:
    arrival = spec.arrival
    if isinstance(arrival, DeterministicArrivals):
        return _us(arrival.offset) + index * _us(arrival.interval)
    if isinstance(arrival, ScheduledArrivals):
        return _us(arrival.at[index]) if index < len(arrival.at) else None
    poisson: PoissonArrivals = arrival
    u = draw(spec, domain=domain, index=index, mechanism="interarrival")
    return previous_us + round(-math.log1p(-u) / poisson.rate * _us(poisson.per))


def arrival_offset_us(
    spec: WorkloadSpec,
    *,
    domain: str,
    index: int,
    previous_us: int,
) -> int | None:
    """Offset from ``start_at`` of arrival ``index`` in integer microseconds.

    ``previous_us`` is the offset of arrival ``index - 1`` (0 for the first); only
    the Poisson process uses it. ``None`` means the horizon is reached.
    """
    if index < 0:
        raise ValueError("arrival index must be >= 0")
    horizon = spec.horizon
    if horizon is not None and horizon.max_cases is not None and index >= horizon.max_cases:
        return None
    offset = _raw_offset_us(spec, domain=domain, index=index, previous_us=previous_us)
    if offset is None:
        return None
    if horizon is not None and horizon.until is not None and offset > _us(horizon.until):
        return None
    return offset
