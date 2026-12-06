"""Opt-in accounting postings for the Trading Company customer path (#869, ADR-0017).

:func:`run_customer_demand_path_with_postings` runs the unchanged customer path on
an :class:`~sose.composition.o2c_postings.O2CPostingPersistence`. Each O2C
transition the chart maps is posted in the unit of work that commits it, through
``DurablePostingLedger.record_in`` and an ``R2RPeriodGate``. The period is the one
of the R2R journal that the order's durable settlement binding names, so a worker
that resumes the path on another connection resolves the same period.

The default path, :func:`~sose.composition.trading_company_customer.run_customer_demand_path`,
writes no posting and is byte-identical to before. In this path only the
``sales_order``/``invoice`` effect occurs: the receivable is settled by the card
payment, and ADR-0017 section 8 maps one authoritative source of that cash, so O2C
``collect`` is not reached and card settlement stays unmapped. Revenue is
therefore derivable from a Trading Company run, and cash received is not.

A worker that resumes intents of an opted-in path wraps its own persistence with
:func:`posting_persistence` before it executes them.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sose.accounting.chart import ChartOfAccounts
from sose.accounting.effects import SourceEffect
from sose.accounting.reference import REFERENCE_CHART

from .o2c_postings import O2CPostingPersistence, o2c_source_effects, settlement_journal_period
from .trading_company_customer import CustomerDemandPathResult, run_customer_demand_path


def posting_persistence(
    persistence: Any, *, chart: ChartOfAccounts = REFERENCE_CHART
) -> O2CPostingPersistence:
    """Wrap a Trading Company store so that its O2C transitions are posted."""
    return O2CPostingPersistence(
        persistence, chart=chart, period_source=settlement_journal_period
    )


def run_customer_demand_path_with_postings(
    *,
    organization_id: str,
    persistence: Any,
    instance_key: str,
    chart: ChartOfAccounts = REFERENCE_CHART,
) -> CustomerDemandPathResult:
    """Run the customer path with O2C postings; the result names the unwrapped store."""
    result = run_customer_demand_path(
        organization_id=organization_id,
        persistence=posting_persistence(persistence, chart=chart),
        instance_key=instance_key,
    )
    return replace(result, persistence=persistence)


def customer_source_effects(
    persistence: Any, *, chart: ChartOfAccounts = REFERENCE_CHART
) -> tuple[SourceEffect, ...]:
    """The O2C source effects of a Trading Company store, to reconcile its postings."""
    return o2c_source_effects(persistence, chart=chart, period_source=settlement_journal_period)


__all__ = [
    "customer_source_effects",
    "posting_persistence",
    "run_customer_demand_path_with_postings",
]
