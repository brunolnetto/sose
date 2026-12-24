"""Unit economics across domains: CAC, LTV, payback, LTV/CAC, revenue per employee (#741).

A read-only projector over facts adapted from ``marketing_funnel`` (#733),
``sales_pipeline`` (#732), ``workforce_recruiting`` (#734) and the #740 financial
report, plus a subscription lifecycle source contract (#963). See
``docs/architecture/unit-economics.md``.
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
from .lifetime import LifetimeInputs, cohort_margin, measure_lifetime
from .ownership import OrganizationBinding, OwnershipFacts
from .postings import AcquisitionAccounts, posted_acquisition_costs
from .productivity import ProductivityInputs, mean_fte, mean_headcount, measure_productivity
from .results import Status, UnitEconomicsResult
from .subscriptions import CostOfRevenue, SubscriptionEvent, SubscriptionFacts


def measure_unit_economics(
    window: Window,
    *,
    costs: tuple[AcquisitionCost, ...] = (),
    customers: CustomerFacts | None = None,
    revenue: RevenueFigure | None = None,
    workforce: WorkforceFacts | None = None,
    horizon_end: datetime | None = None,
    subscriptions: SubscriptionFacts | None = None,
    cost_of_revenue: tuple[CostOfRevenue, ...] = (),
    ownership: OwnershipFacts | None = None,
) -> dict[str, UnitEconomicsResult]:
    """Every unit-economics metric over ``window``; a missing source is never a 0.

    With a subscription lifecycle source, LTV, payback and LTV/CAC are computed from
    observed recurring margin (``lifetime.py``) instead of the bookings proxies.
    With ``ownership`` (#964), revenue per employee and per FTE are derived only when
    revenue and workforce belong to one admitted organization, and not calculable
    when they do not.
    """
    inputs = AcquisitionInputs(costs, customers, horizon_end)
    acquisition = measure_acquisition(inputs, window)
    acquisition.update(measure_lifetime(LifetimeInputs(inputs, subscriptions, cost_of_revenue),
                                        window, acquisition["finance.cac"]))
    productivity = measure_productivity(ProductivityInputs(revenue, workforce, ownership), window)
    return dict(sorted({**acquisition, **productivity}.items()))


__all__ = [
    "BY_ID", "METRICS", "Account", "AcquisitionAccounts", "AcquisitionCost", "AcquisitionInputs",
    "Contract", "CostOfRevenue", "CustomerFacts", "Derivability", "EmployeeSpan", "FteTerm",
    "LifetimeInputs", "OrganizationBinding", "OwnershipFacts", "ProductivityInputs",
    "RevenueFigure", "SourceRef", "Status", "SubscriptionEvent", "SubscriptionFacts",
    "UnitEconomicsMetric", "UnitEconomicsResult", "Window", "WorkforceFacts", "cohort",
    "cohort_margin", "mean_fte", "mean_headcount", "measure_acquisition", "measure_lifetime",
    "measure_productivity", "measure_unit_economics", "posted_acquisition_costs",
]
