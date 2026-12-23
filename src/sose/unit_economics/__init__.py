"""Unit economics across domains: CAC, LTV, payback, LTV/CAC, revenue per employee (#741).

A read-only projector over facts adapted from ``marketing_funnel`` (#733),
``sales_pipeline`` (#732), ``workforce_recruiting`` (#734) and the #740 financial
report. See ``docs/architecture/unit-economics.md``.
"""

from __future__ import annotations

from datetime import datetime

from .acquisition import AcquisitionInputs, cohort, measure_acquisition
from .catalog import BY_ID, METRICS, Derivability, UnitEconomicsMetric
from .facts import (
    Account,
    AcquisitionCost,
    Contract,
    CustomerFacts,
    EmployeeSpan,
    FteTerm,
    RevenueFigure,
    SourceRef,
    Window,
    WorkforceFacts,
)
from .postings import AcquisitionAccounts, posted_acquisition_costs
from .productivity import ProductivityInputs, mean_fte, mean_headcount, measure_productivity
from .results import Status, UnitEconomicsResult


def measure_unit_economics(
    window: Window,
    *,
    costs: tuple[AcquisitionCost, ...] = (),
    customers: CustomerFacts | None = None,
    revenue: RevenueFigure | None = None,
    workforce: WorkforceFacts | None = None,
    horizon_end: datetime | None = None,
) -> dict[str, UnitEconomicsResult]:
    """Every unit-economics metric over ``window``; a missing source is never a 0."""
    acquisition = measure_acquisition(AcquisitionInputs(costs, customers, horizon_end), window)
    productivity = measure_productivity(ProductivityInputs(revenue, workforce), window)
    return dict(sorted({**acquisition, **productivity}.items()))


__all__ = [
    "BY_ID", "METRICS", "Account", "AcquisitionAccounts", "AcquisitionCost", "AcquisitionInputs",
    "Contract", "CustomerFacts", "Derivability", "EmployeeSpan", "FteTerm", "ProductivityInputs",
    "RevenueFigure", "SourceRef", "Status", "UnitEconomicsMetric", "UnitEconomicsResult", "Window",
    "WorkforceFacts", "cohort", "mean_fte", "mean_headcount", "measure_acquisition",
    "measure_productivity", "measure_unit_economics", "posted_acquisition_costs",
]
