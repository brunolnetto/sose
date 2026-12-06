"""Financial-statement classification of a chart's accounts and cash rules (#740).

A :class:`StatementMapping` says which statement line each revenue and expense
account of one chart major feeds, and which cash-flow activity each cash-moving
rule belongs to. It never adds an account, a rule or an amount: it only classifies
what the chart already maps, and it is checked against that chart.

Coverage is a property of the chart and the mapping, not of the data. A line is
*covered* when at least one rule of the chart posts to an account of that line. A
metric that needs an uncovered line is not derivable: absent postings on an
uncovered line are unknown, never zero. On a covered line, a period without
postings is a genuine zero once the period is validated (see
``sose.accounting.consolidate``).

The statement types that consolidation produces (:class:`UnitStatement`,
:class:`Consolidation`, :class:`Issue`) are defined here too.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, model_validator

from sose.accounting.chart import (
    STRICT,
    AccountingContractError,
    AccountType,
    ChartOfAccounts,
    PostingRule,
    Slug,
    Text,
    Version,
)
from sose.accounting.effects import ValueStatus


class PnlLine(StrEnum):
    """Lines of the income statement. Amounts are kept as income effects (credit - debit)."""

    REVENUE = "revenue"
    COST_OF_GOODS_SOLD = "cost_of_goods_sold"
    OPERATING_EXPENSE = "operating_expense"
    """Operating expenses other than depreciation and amortization."""
    DEPRECIATION_AMORTIZATION = "depreciation_amortization"
    INTEREST = "interest"
    """Net interest: interest income (revenue accounts) and interest expense (expense accounts)."""
    INCOME_TAX = "income_tax"


class CashActivity(StrEnum):
    """Cash-flow statement activity of a rule that moves cash."""

    OPERATING = "operating"
    CAPITAL_EXPENDITURE = "capital_expenditure"
    INVESTING_OTHER = "investing_other"
    FINANCING = "financing"


class CashDirection(StrEnum):
    INFLOW = "inflow"
    OUTFLOW = "outflow"


CASH = "cash"
"""Issue category for every cash figure of a unit."""
CashBucket = tuple[CashActivity | None, CashDirection]
"""(activity, direction); activity ``None`` is a cash rule the mapping leaves unclassified."""


class IssueKind(StrEnum):
    PERIOD_UNBOUND = "period_unbound"
    PERIOD_NOT_CLOSED = "period_not_closed"
    UNBALANCED = "unbalanced"
    UNRECONCILED = "unreconciled"
    CASH_UNRECONCILED = "cash_unreconciled"
    DUPLICATE_SOURCE = "duplicate_source"
    CASH_DISCONTINUITY = "cash_discontinuity"


@dataclass(frozen=True, slots=True)
class Issue:
    """A validation failure. ``affects`` is ``None`` for the whole unit, else the
    :class:`PnlLine` values and/or :data:`CASH` whose figures it withholds."""

    kind: IssueKind
    detail: str
    affects: frozenset[str] | None = None

    def blocks(self, category: str) -> bool:
        return self.affects is None or category in self.affects


@dataclass(frozen=True, slots=True)
class StatementKey:
    owner_id: str
    period: str
    currency: str
    value_status: ValueStatus
    component_id: str | None
    """``None`` for the owner's consolidated statement."""

    def sort_key(self) -> tuple:
        return (self.owner_id, self.period, self.currency, self.value_status,
                self.component_id is not None, self.component_id or "")


@dataclass(frozen=True, slots=True)
class UnitStatement:
    """Accrual P&L lines and cash movements of one unit, with provenance and issues.

    ``pnl`` holds the income effect (credit - debit) of every *covered* line; a line
    the chart does not cover is absent, never zero. ``cash`` holds the gross amount of
    every covered (activity, direction) bucket, plus unclassified buckets that moved.
    """

    key: StatementKey
    components: tuple[str, ...]
    entry_ids: tuple[str, ...]
    rule_ids: tuple[str, ...]
    pnl: Mapping[PnlLine, int]
    cash: Mapping[CashBucket, int]
    cash_inflow_minor: int
    cash_outflow_minor: int
    unmapped_effects: int = 0
    issues: tuple[Issue, ...] = ()

    @property
    def net_cash_movement_minor(self) -> int:
        return self.cash_inflow_minor - self.cash_outflow_minor

    def blocking(self, category: str) -> tuple[Issue, ...]:
        return tuple(issue for issue in self.issues if issue.blocks(category))

    @property
    def validated(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class Consolidation:
    chart_id: str
    chart_version: str
    mapping_id: str
    mapping_version: str
    covered_lines: frozenset[PnlLine]
    covered_cash: frozenset[tuple[CashActivity, CashDirection]]
    all_cash_classified: bool
    components: tuple[UnitStatement, ...]
    owners: tuple[UnitStatement, ...]


_LINE_TYPES: dict[PnlLine, frozenset[AccountType]] = {
    PnlLine.REVENUE: frozenset({AccountType.REVENUE}),
    PnlLine.COST_OF_GOODS_SOLD: frozenset({AccountType.EXPENSE}),
    PnlLine.OPERATING_EXPENSE: frozenset({AccountType.EXPENSE}),
    PnlLine.DEPRECIATION_AMORTIZATION: frozenset({AccountType.EXPENSE}),
    PnlLine.INTEREST: frozenset({AccountType.REVENUE, AccountType.EXPENSE}),
    PnlLine.INCOME_TAX: frozenset({AccountType.EXPENSE}),
}
_PNL_TYPES = frozenset({AccountType.REVENUE, AccountType.EXPENSE})


class StatementMapping(BaseModel):
    """Classifies one chart major's accounts and cash rules for the statements.

    ``pnl_accounts`` must name every revenue and expense account of the chart, so no
    income or cost is silently left out. Every rule that moves cash (exactly one side
    is a cash account) is either in ``cash_activities`` or in ``unclassified_cash``
    with the reason the chart does not settle its activity.
    """

    model_config = STRICT
    mapping_id: Slug
    version: Version
    chart_id: Slug
    chart_major: Annotated[int, Field(ge=1)]
    pnl_accounts: Mapping[Slug, PnlLine]
    cash_activities: Mapping[Slug, CashActivity] = Field(default_factory=dict)
    unclassified_cash: Mapping[Slug, Text] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _disjoint(self) -> StatementMapping:
        both = set(self.cash_activities) & set(self.unclassified_cash)
        if both:
            raise ValueError(f"cash rules both classified and unclassified: {sorted(both)}")
        return self

    def check(self, chart: ChartOfAccounts) -> None:
        """Raise unless this mapping classifies exactly what ``chart`` maps."""
        if (self.chart_id, self.chart_major) != (chart.chart_id, chart.major):
            raise AccountingContractError(
                f"mapping {self.mapping_id} is for {self.chart_id} {self.chart_major}, "
                f"not {chart.chart_id} {chart.major}"
            )
        _check_pnl_accounts(self, chart)
        _check_cash_rules(self, chart)

    def line_of(self, account: str) -> PnlLine | None:
        return self.pnl_accounts.get(account)

    def activity_of(self, rule_id: str) -> CashActivity | None:
        return self.cash_activities.get(rule_id)

    def covered_lines(self, chart: ChartOfAccounts) -> frozenset[PnlLine]:
        """Lines that at least one rule of ``chart`` posts to."""
        return frozenset(
            line
            for rule in chart.rules
            for account in (rule.debit, rule.credit)
            if (line := self.line_of(account)) is not None
        )

    def covered_cash(self, chart: ChartOfAccounts) -> frozenset[tuple[CashActivity, CashDirection]]:
        """(activity, direction) pairs that at least one classified rule of ``chart`` moves."""
        covered = set()
        for rule in chart.rules:
            direction = cash_direction(rule, chart)
            activity = self.activity_of(rule.rule_id)
            if direction is not None and activity is not None:
                covered.add((activity, direction))
        return frozenset(covered)

    def all_cash_classified(self, chart: ChartOfAccounts) -> bool:
        return not any(
            cash_direction(rule, chart) is not None and rule.rule_id in self.unclassified_cash
            for rule in chart.rules
        )


def cash_direction(rule: PostingRule, chart: ChartOfAccounts) -> CashDirection | None:
    """The rule's cash direction, or ``None`` if it does not move cash.

    A rule between two cash accounts moves no cash in total and returns ``None``.
    """
    debit_cash = chart.account(rule.debit).cash
    credit_cash = chart.account(rule.credit).cash
    if debit_cash == credit_cash:
        return None
    return CashDirection.INFLOW if debit_cash else CashDirection.OUTFLOW


def _check_pnl_accounts(mapping: StatementMapping, chart: ChartOfAccounts) -> None:
    for key, line in mapping.pnl_accounts.items():
        account = chart.account(key)
        if account.type not in _LINE_TYPES[line]:
            raise AccountingContractError(
                f"{account.type} account {key} cannot feed the {line} line"
            )
    missing = [
        account.key
        for account in chart.accounts
        if account.type in _PNL_TYPES and account.key not in mapping.pnl_accounts
    ]
    if missing:
        raise AccountingContractError(f"revenue/expense accounts without a line: {missing}")


def _check_cash_rules(mapping: StatementMapping, chart: ChartOfAccounts) -> None:
    moving = {rule.rule_id for rule in chart.rules if cash_direction(rule, chart) is not None}
    listed = set(mapping.cash_activities) | set(mapping.unclassified_cash)
    if listed - moving:
        raise AccountingContractError(
            f"classified rules that move no cash or are not in the chart: {sorted(listed - moving)}"
        )
    if moving - listed:
        raise AccountingContractError(
            f"cash-moving rules without an activity or a reason: {sorted(moving - listed)}"
        )


_LOAN_REASON = (
    "Loan principal is an operating flow for a lender and an investing flow otherwise; "
    "the chart and the credit_loans domain do not record which."
)

REFERENCE_STATEMENT_MAPPING = StatementMapping(
    mapping_id="sose.reference-statements",
    version="1.0",
    chart_id="sose.reference",
    chart_major=1,
    pnl_accounts={"sales_revenue": PnlLine.REVENUE},
    cash_activities={"o2c.receivable.collect": CashActivity.OPERATING},
    unclassified_cash={
        "credit_loans.loan.disburse": _LOAN_REASON,
        "credit_loans.loan_payment.post": _LOAN_REASON,
    },
)
"""Classification of ``sose.reference`` 1.x: sales revenue, and customer collections as
operating cash (IAS 7.14(a)). Nothing feeds cost, expense, interest or tax lines."""


__all__ = [
    "CASH",
    "REFERENCE_STATEMENT_MAPPING",
    "CashActivity",
    "CashBucket",
    "CashDirection",
    "Consolidation",
    "Issue",
    "IssueKind",
    "PnlLine",
    "StatementKey",
    "StatementMapping",
    "UnitStatement",
    "cash_direction",
]
