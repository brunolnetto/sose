"""Financial metric definitions and their derivability from a chart (#740).

Each :class:`MetricDefinition` states its formula, its period, its recognition
basis, the statement lines and cash buckets it reads, and any input that is not a
posting. :func:`classify` decides, from the chart and its statement mapping only,
whether a metric is computable, input-dependent or not derivable. A metric that
reads an uncovered line or bucket is not derivable: the missing part is unknown,
and it is never taken as zero.

Amounts are income effects (credit - debit) per :class:`~sose.accounting.statements.PnlLine`,
so a cost line is negative and every formula below is a plain sum of effects.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from sose.accounting.chart import ChartOfAccounts
from sose.accounting.consolidate import UnitStatement
from sose.accounting.statements import CashActivity, CashDirection, PnlLine, StatementMapping

OPENING_CASH = "opening_cash_balance"
PERIOD = "one monthly accounting period (YYYY-MM) as Record to Report labels it"


class Derivability(StrEnum):
    COMPUTABLE = "computable"
    INPUT_DEPENDENT = "input_dependent"
    NOT_DERIVABLE = "not_derivable"


class Basis(StrEnum):
    ACCRUAL = "accrual"
    CASH = "cash"
    ACCRUAL_AND_CASH = "accrual_and_cash"


class Unit(StrEnum):
    MINOR = "minor_units"
    RATIO = "ratio"
    MONTHS = "months"


class Undefined(Exception):
    """The formula has no value for this unit (for example a zero denominator)."""


Bucket = tuple[CashActivity, CashDirection]
OP_IN: Bucket = (CashActivity.OPERATING, CashDirection.INFLOW)
OP_OUT: Bucket = (CashActivity.OPERATING, CashDirection.OUTFLOW)
CAPEX_OUT: Bucket = (CashActivity.CAPITAL_EXPENDITURE, CashDirection.OUTFLOW)


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    formula: str
    basis: Basis
    unit: Unit
    lines: frozenset[PnlLine] = frozenset()
    cash: frozenset[Bucket] = frozenset()
    reads_cash: bool = False
    """True when the formula reads the unit's cash movement (all cash accounts)."""
    needs_cash_classified: bool = False
    inputs: tuple[str, ...] = ()
    compute: Callable[[UnitStatement, int | None], int | Fraction] | None = None
    period: str = PERIOD


@dataclass(frozen=True, slots=True)
class MetricClass:
    """The derivability of one metric under one chart and mapping, and why."""

    metric_id: str
    derivability: Derivability
    missing_lines: tuple[PnlLine, ...]
    missing_cash: tuple[Bucket, ...]
    unclassified_cash: bool
    inputs: tuple[str, ...]


def _line(statement: UnitStatement, line: PnlLine) -> int:
    return statement.pnl[line]


def _bucket(statement: UnitStatement, bucket: Bucket) -> int:
    return statement.cash.get(bucket, 0)


def _ratio(numerator: int, statement: UnitStatement) -> Fraction:
    revenue = _line(statement, PnlLine.REVENUE)
    if revenue <= 0:
        raise Undefined(f"revenue is {revenue}; a margin needs positive revenue")
    return Fraction(numerator, revenue)


def gross_profit(s: UnitStatement) -> int:
    return _line(s, PnlLine.REVENUE) + _line(s, PnlLine.COST_OF_GOODS_SOLD)


def ebitda(s: UnitStatement) -> int:
    return gross_profit(s) + _line(s, PnlLine.OPERATING_EXPENSE)


def operating_income(s: UnitStatement) -> int:
    return ebitda(s) + _line(s, PnlLine.DEPRECIATION_AMORTIZATION)


def net_income(s: UnitStatement) -> int:
    return operating_income(s) + _line(s, PnlLine.INTEREST) + _line(s, PnlLine.INCOME_TAX)


def operating_cash_flow(s: UnitStatement) -> int:
    return _bucket(s, OP_IN) - _bucket(s, OP_OUT)


def free_cash_flow(s: UnitStatement) -> int:
    return operating_cash_flow(s) - _bucket(s, CAPEX_OUT)


def burn(s: UnitStatement) -> int:
    return s.cash_outflow_minor - s.cash_inflow_minor


def cash_balance(s: UnitStatement, opening: int) -> int:
    return opening + s.net_cash_movement_minor


def runway(s: UnitStatement, opening: int) -> Fraction:
    monthly_burn, closing = burn(s), cash_balance(s, opening)
    if monthly_burn <= 0:
        raise Undefined(f"net burn is {monthly_burn}; runway needs a positive burn")
    if closing < 0:
        raise Undefined(f"closing cash is {closing}")
    return Fraction(closing, monthly_burn)


_REV = frozenset({PnlLine.REVENUE})
_GROSS = _REV | {PnlLine.COST_OF_GOODS_SOLD}
_EBITDA = _GROSS | {PnlLine.OPERATING_EXPENSE}
_EBIT = _EBITDA | {PnlLine.DEPRECIATION_AMORTIZATION}
_NET = _EBIT | {PnlLine.INTEREST, PnlLine.INCOME_TAX}
_OPERATING = frozenset({OP_IN, OP_OUT})


def _m(metric_id, formula, basis, unit, compute, **requirements) -> MetricDefinition:
    return MetricDefinition(metric_id, formula, basis, unit, compute=compute, **requirements)


METRICS: tuple[MetricDefinition, ...] = (
    _m("finance.revenue", "revenue = sum of revenue-line income effects",
       Basis.ACCRUAL, Unit.MINOR, lambda s, _: _line(s, PnlLine.REVENUE), lines=_REV),
    _m("finance.cash_received", "cash received = sum of debits to cash accounts",
       Basis.CASH, Unit.MINOR, lambda s, _: s.cash_inflow_minor, reads_cash=True),
    _m("finance.net_cash_movement",
       "net cash movement = cash received - cash paid, over the chart's cash accounts",
       Basis.CASH, Unit.MINOR, lambda s, _: s.net_cash_movement_minor, reads_cash=True),
    _m("finance.gross_profit", "gross profit = revenue - cost of goods sold",
       Basis.ACCRUAL, Unit.MINOR, lambda s, _: gross_profit(s), lines=_GROSS),
    _m("finance.gross_margin", "gross margin = gross profit / revenue (revenue > 0)",
       Basis.ACCRUAL, Unit.RATIO, lambda s, _: _ratio(gross_profit(s), s), lines=_GROSS),
    _m("finance.ebitda",
       "EBITDA = revenue - cost of goods sold - operating expenses excluding D&A",
       Basis.ACCRUAL, Unit.MINOR, lambda s, _: ebitda(s), lines=_EBITDA),
    _m("finance.ebitda_margin", "EBITDA margin = EBITDA / revenue (revenue > 0)",
       Basis.ACCRUAL, Unit.RATIO, lambda s, _: _ratio(ebitda(s), s), lines=_EBITDA),
    _m("finance.operating_income", "operating income (EBIT) = EBITDA - D&A",
       Basis.ACCRUAL, Unit.MINOR, lambda s, _: operating_income(s), lines=_EBIT),
    _m("finance.operating_margin", "operating margin = operating income / revenue (revenue > 0)",
       Basis.ACCRUAL, Unit.RATIO, lambda s, _: _ratio(operating_income(s), s), lines=_EBIT),
    _m("finance.net_income",
       "net income = operating income + interest income - interest expense - income tax",
       Basis.ACCRUAL, Unit.MINOR, lambda s, _: net_income(s), lines=_NET),
    _m("finance.net_margin", "net margin = net income / revenue (revenue > 0)",
       Basis.ACCRUAL, Unit.RATIO, lambda s, _: _ratio(net_income(s), s), lines=_NET),
    _m("finance.operating_cash_flow",
       "operating cash flow (direct) = operating cash inflows - operating cash outflows",
       Basis.CASH, Unit.MINOR, lambda s, _: operating_cash_flow(s),
       cash=_OPERATING, reads_cash=True, needs_cash_classified=True),
    _m("finance.free_cash_flow",
       "free cash flow = operating cash flow - capital expenditure outflows",
       Basis.CASH, Unit.MINOR, lambda s, _: free_cash_flow(s),
       cash=_OPERATING | {CAPEX_OUT}, reads_cash=True, needs_cash_classified=True),
    _m("finance.burn_rate",
       "net burn = cash paid - cash received in the period (negative: cash generated)",
       Basis.CASH, Unit.MINOR, lambda s, _: burn(s), cash=_OPERATING, reads_cash=True),
    _m("finance.cash_balance",
       "closing cash = opening cash balance (input) + net cash movement of the period",
       Basis.CASH, Unit.MINOR, cash_balance,
       cash=_OPERATING, reads_cash=True, inputs=(OPENING_CASH,)),
    _m("finance.runway",
       "runway (months) = closing cash / net burn of the same month (burn > 0)",
       Basis.CASH, Unit.MONTHS, runway,
       cash=_OPERATING, reads_cash=True, inputs=(OPENING_CASH,)),
)
"""The financial metrics of #740, with supporting measures. Burn and runway use one
monthly period as their window: a trailing window would add across periods."""


def classify(
    chart: ChartOfAccounts, mapping: StatementMapping
) -> tuple[MetricClass, ...]:
    """The derivability of every metric in :data:`METRICS` under ``chart`` and ``mapping``."""
    mapping.check(chart)
    lines = mapping.covered_lines(chart)
    cash = mapping.covered_cash(chart)
    classified = mapping.all_cash_classified(chart)
    return tuple(_classify(metric, lines, cash, classified) for metric in METRICS)


def _classify(
    metric: MetricDefinition,
    lines: frozenset[PnlLine],
    cash: frozenset[Bucket],
    classified: bool,
) -> MetricClass:
    missing_lines = tuple(sorted(metric.lines - lines))
    missing_cash = tuple(sorted(metric.cash - cash))
    unclassified = metric.needs_cash_classified and not classified
    if missing_lines or missing_cash or unclassified:
        derivability = Derivability.NOT_DERIVABLE
    elif metric.inputs:
        derivability = Derivability.INPUT_DEPENDENT
    else:
        derivability = Derivability.COMPUTABLE
    return MetricClass(
        metric.metric_id, derivability, missing_lines, missing_cash, unclassified, metric.inputs
    )


__all__ = [
    "METRICS",
    "OPENING_CASH",
    "Basis",
    "Derivability",
    "MetricClass",
    "MetricDefinition",
    "Undefined",
    "Unit",
    "classify",
]
