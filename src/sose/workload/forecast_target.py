"""``ForecastTarget``: a demand series a domain derives from its workload arrivals (#755)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sose.domain.entity import Entity

# (case, domain config) -> the case's contribution to its arrival bucket
CaseDemand = Callable[[Entity, object], float]


@dataclass(frozen=True, slots=True)
class ForecastTarget:
    """How one demand series is built from workload cases.

    A bucket's value is the sum of ``demand(case)`` over the cases whose stored
    ``arrived_at`` falls in the bucket. A bucket with no arrival is observed as
    0: the arrival process was running. ``poisson_counts`` declares that every
    case contributes exactly 1, so under Poisson arrivals the bucket values are
    independent Poisson counts (the only demand model of contract v1).
    """

    name: str
    unit: str
    history_source: str
    demand: CaseDemand
    poisson_counts: bool = False

    def __post_init__(self) -> None:
        if not self.name or not self.unit or not self.history_source.strip():
            raise ValueError("a forecast target needs a name, a unit and a history source")
