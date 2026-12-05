"""Seeded workload mode for domain references (ADR-0012, PRD-0007, TRD-0007).

Provisional public API under ADR-0011 until it is re-exported by ``sose.api``.
"""

from sose.workload.arrivals import arrival_offset_us
from sose.workload.decisions import DecisionPoint
from sose.workload.spec import (
    CategoricalAttribute,
    ConstantAttribute,
    DeterministicArrivals,
    PoissonArrivals,
    ScheduledArrivals,
    UniformAttribute,
    WorkloadHorizon,
    WorkloadSpec,
)
from sose.workload.support import WorkloadRun, WorkloadSupport

__all__ = [
    "CategoricalAttribute",
    "ConstantAttribute",
    "DecisionPoint",
    "DeterministicArrivals",
    "PoissonArrivals",
    "ScheduledArrivals",
    "UniformAttribute",
    "WorkloadHorizon",
    "WorkloadRun",
    "WorkloadSpec",
    "WorkloadSupport",
    "arrival_offset_us",
]
