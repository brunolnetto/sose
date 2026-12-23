"""Acquisition cost posted through a #739 chart of accounts (#961).

Sales cost (rep compensation, sales expense) and marketing expense are durable once
they are posted: a :class:`~sose.accounting.DurablePostingLedger` stores the entries and
replays them after a restart. This adapter reads a replayed
:class:`~sose.accounting.PostingLedger` and never a store.

:class:`AcquisitionAccounts` names the expense accounts of one chart that hold
acquisition cost, each with its cost category. For one owner, period, currency and
value status, every mapped account with postings gives one :class:`AcquisitionCost` per
component: its net debit over the period. An account without postings gives no cost,
so a missing sales cost stays missing and CAC stays a proxy; it is never 0 (a posted
amount is always positive, so there is no posted zero).

A period that Record to Report has not closed may still receive postings: its costs
are not observed through the period end, and a metric that reads them is not
calculable.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from sose.accounting import (
    AccountingContractError,
    AccountType,
    ChartOfAccounts,
    PostingLedger,
    ValueStatus,
)
from sose.organizational.model_spec import EvidenceClass

from .facts import AcquisitionCost, CostCategory, SourceRef, Window

CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class AcquisitionAccounts:
    """The expense accounts of one chart major that hold acquisition cost, by category."""

    chart_id: str
    chart_major: int
    accounts: Mapping[str, CostCategory]

    def __post_init__(self) -> None:
        if not self.accounts:
            raise ValueError("an acquisition account mapping names at least one account")

    def check(self, chart: ChartOfAccounts) -> None:
        """Every mapped account is an expense account of ``chart``, of the same major."""
        if (chart.chart_id, chart.major) != (self.chart_id, self.chart_major):
            raise AccountingContractError(
                f"acquisition accounts are for {self.chart_id} {self.chart_major}, "
                f"the ledger uses {chart.chart_id} {chart.version}")
        for key in sorted(self.accounts):
            if chart.account(key).type is not AccountType.EXPENSE:
                raise AccountingContractError(
                    f"{key} is not an expense account of {chart.chart_id}")


def posted_acquisition_costs(
    ledger: PostingLedger, period_states: Mapping[str, str], accounts: AcquisitionAccounts,
    *, owner_id: str, period: str, currency: str,
    value_status: ValueStatus = ValueStatus.OBSERVED,
) -> tuple[AcquisitionCost, ...]:
    """Acquisition cost of the owner's ``YYYY-MM`` period from the mapped accounts."""
    accounts.check(ledger.chart)
    window = Window.month(period)
    evidence = (EvidenceClass.OBSERVED if value_status is ValueStatus.OBSERVED
                else EvidenceClass.ASSUMED)
    closed = period_states.get(period) == CLOSED
    ref = SourceRef("accounting", f"{owner_id}:{period}", evidence,
                    window.end if closed else None,
                    f"postings (#739) of {ledger.chart.chart_id} {ledger.chart.version}, "
                    f"accounts {sorted(accounts.accounts)}; period {period} "
                    f"{period_states.get(period, 'unbound')}")
    costs = []
    for key, balances in ledger.balances().items():
        if (key.owner_id, key.period, key.currency, key.value_status) != (
                owner_id, period, currency, value_status):
            continue
        costs.extend(
            AcquisitionCost(f"accounting:{owner_id}:{key.component_id}:{period}:{account}",
                            category, currency, Fraction(balances[account].net_debit_minor),
                            window, ref)
            for account, category in sorted(accounts.accounts.items()) if account in balances)
    return tuple(costs)
