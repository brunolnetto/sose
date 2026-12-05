"""Declared service mechanics for the offered-load claim (#700, TRD-0007 §14.4).

A domain may declare, through ``WorkloadSupport.service_model``, how much
first-round service each case offers: a numeric case attribute drawn from the
workload spec, in a declared time unit. The factory returns the first two
moments of that attribute's distribution, read from the spec alone, or ``None``
when they cannot be derived. It never looks at a run's output.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from sose.workload.spec import ConstantAttribute, UniformAttribute, WorkloadSpec


@dataclass(frozen=True, slots=True)
class ServiceModel:
    """Per-case offered service ``S``, in multiples of ``unit``.

    ``mean`` is E[S] and ``second_moment`` is E[S^2]; ``default`` is the value a
    case without the attribute is served with.
    """

    attribute: str
    unit: timedelta
    mean: float
    second_moment: float
    default: float | None = None

    def __post_init__(self) -> None:
        if self.unit <= timedelta(0):
            raise ValueError("service unit must be positive")
        if not (math.isfinite(self.mean) and self.mean >= 0):
            raise ValueError("mean service must be finite and >= 0")
        # Var(S) = E[S^2] - E[S]^2 >= 0, up to float rounding.
        if not (math.isfinite(self.second_moment)
                and self.second_moment >= self.mean ** 2 * (1 - 1e-12)):
            raise ValueError("second moment must be finite and >= mean**2")

    @property
    def variance(self) -> float:
        return max(self.second_moment - self.mean ** 2, 0.0)

    def case_service(self, attributes) -> float | None:
        """The service one case offers, from its persisted attributes."""
        value = attributes.get(self.attribute, self.default)
        return None if value is None else float(value)


ServiceModelFactory = Callable[[WorkloadSpec], ServiceModel | None]


def _numeric(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


def attribute_service_model(attribute: str, *, unit: timedelta,
                            default: float | None = None) -> ServiceModelFactory:
    """Moments of a ``uniform`` or ``constant`` attribute, or of its default when absent.

    ``None`` when the attribute is absent without a default, has another
    distribution kind, or can be negative or non-numeric.
    """

    def model(spec: WorkloadSpec) -> ServiceModel | None:
        distribution = spec.attributes.get(attribute)
        if distribution is None:
            value = None if default is None else _numeric(default)
            return None if value is None else ServiceModel(attribute, unit, value, value ** 2, default)
        if isinstance(distribution, UniformAttribute):
            low, high = distribution.low, distribution.high
            if low < 0:
                return None
            return ServiceModel(attribute, unit, (low + high) / 2,
                                (low * low + low * high + high * high) / 3, default)
        if isinstance(distribution, ConstantAttribute):
            value = _numeric(distribution.value)
            return None if value is None else ServiceModel(attribute, unit, value, value ** 2, default)
        return None

    return model
