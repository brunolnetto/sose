"""Publish financial metrics per period from validated statements (#740).

:func:`financial_report` consolidates a ledger (:mod:`sose.accounting.consolidate`),
classifies every metric for the chart (:mod:`sose.accounting.financial_metrics`) and
evaluates each metric on each component and owner statement. A value is published
only when the metric is derivable, the unit passed period, balance, reconciliation
and cash validation for every figure the formula reads, and any input it needs was
given. Otherwise the value is ``None`` and its status and reason say why: a missing
part is never reported as zero.

The opening cash balance is the one input. It is given per owner, period, currency
and value status, and is only combined with a statement of the same unit. When the
openings of two consecutive months are given, the first month's closing cash must
equal the second's opening, or both months' cash balance and runway are withheld.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Any

from pydantic import BaseModel

from sose.accounting.chart import STRICT, AccountingContractError, CurrencyCode, Text
from sose.accounting.consolidate import (
    CASH,
    Consolidation,
    Issue,
    IssueKind,
    StatementKey,
    UnitStatement,
    consolidate,
)
from sose.accounting.effects import Identity, Period, SourceEffect, ValueStatus
from sose.accounting.financial_metrics import (
    METRICS,
    Derivability,
    MetricClass,
    MetricDefinition,
    Undefined,
    cash_balance,
    classify,
)
from sose.accounting.ledger import PostingLedger
from sose.accounting.r2r import PERIOD_ENTITY_TYPE
from sose.accounting.statements import StatementMapping
from sose.core.entity_reads import entity_reads_of


class FigureStatus(StrEnum):
    PUBLISHED = "published"
    NOT_DERIVABLE = "not_derivable"
    """The chart does not cover a line or cash bucket the formula reads."""
    WITHHELD = "withheld"
    """A period, balance, reconciliation or cash check failed for a figure it reads."""
    MISSING_INPUT = "missing_input"
    """An input that is not a posting (the opening cash balance) was not given."""
    UNDEFINED = "undefined"
    """The formula has no value here, such as a margin on zero revenue."""


class OpeningCash(BaseModel):
    """The cash balance at the start of one owner's period: an input, not a posting."""

    model_config = STRICT
    owner_id: Identity
    period: Period
    currency: CurrencyCode
    value_status: ValueStatus = ValueStatus.OBSERVED
    amount_minor: int
    source: Text

    @property
    def key(self) -> StatementKey:
        return StatementKey(self.owner_id, self.period, self.currency, self.value_status, None)


@dataclass(frozen=True, slots=True)
class MetricValue:
    """One metric on one statement, with the statement's provenance."""

    metric_id: str
    key: StatementKey
    status: FigureStatus
    value: int | Fraction | None
    reason: str
    components: tuple[str, ...]
    entry_ids: tuple[str, ...]
    input_source: str | None = None


@dataclass(frozen=True, slots=True)
class FinancialReport:
    consolidation: Consolidation
    classification: tuple[MetricClass, ...]
    values: tuple[MetricValue, ...]

    def value(self, metric_id: str, key: StatementKey) -> MetricValue:
        for value in self.values:
            if value.metric_id == metric_id and value.key == key:
                return value
        raise KeyError((metric_id, key))

    def derivability(self, metric_id: str) -> Derivability:
        for item in self.classification:
            if item.metric_id == metric_id:
                return item.derivability
        raise KeyError(metric_id)

    def published(self) -> tuple[MetricValue, ...]:
        return tuple(v for v in self.values if v.status is FigureStatus.PUBLISHED)


def financial_report(
    ledger: PostingLedger,
    effects: Iterable[SourceEffect],
    mapping: StatementMapping,
    period_states: Mapping[str, str],
    opening_cash: Iterable[OpeningCash] = (),
) -> FinancialReport:
    """Consolidate ``ledger`` and evaluate every metric on every statement."""
    consolidation = consolidate(ledger, effects, mapping, period_states)
    classification = classify(ledger.chart, mapping)
    openings = _openings(opening_cash)
    gaps = _discontinuities(consolidation.owners, openings)
    classes = {item.metric_id: item for item in classification}
    values = tuple(
        _evaluate(metric, classes[metric.metric_id], statement, openings, gaps)
        for statement in (*consolidation.components, *consolidation.owners)
        for metric in METRICS
    )
    return FinancialReport(consolidation, classification, values)


def _openings(opening_cash: Iterable[OpeningCash]) -> dict[StatementKey, OpeningCash]:
    openings: dict[StatementKey, OpeningCash] = {}
    for opening in opening_cash:
        if opening.key in openings:
            raise AccountingContractError(f"two opening cash balances for {opening.key}")
        openings[opening.key] = opening
    return openings


def next_period(period: str) -> str:
    year, month = (int(part) for part in period.split("-"))
    return f"{year + month // 12:04d}-{month % 12 + 1:02d}"


def _discontinuities(
    owners: tuple[UnitStatement, ...], openings: Mapping[StatementKey, OpeningCash]
) -> dict[StatementKey, list[Issue]]:
    gaps: dict[StatementKey, list[Issue]] = {}
    for statement in owners:
        key = statement.key
        opening = openings.get(key)
        following = StatementKey(key.owner_id, next_period(key.period), key.currency,
                                 key.value_status, None)
        upcoming = openings.get(following)
        if opening is None or upcoming is None or statement.blocking(CASH):
            continue
        closing = cash_balance(statement, opening.amount_minor)
        if closing != upcoming.amount_minor:
            issue = Issue(
                IssueKind.CASH_DISCONTINUITY,
                f"closing cash {closing} of {key.period} != opening "
                f"{upcoming.amount_minor} of {following.period}",
                frozenset({CASH}),
            )
            gaps.setdefault(key, []).append(issue)
            gaps.setdefault(following, []).append(issue)
    return gaps


def _evaluate(
    metric: MetricDefinition,
    klass: MetricClass,
    statement: UnitStatement,
    openings: Mapping[StatementKey, OpeningCash],
    gaps: Mapping[StatementKey, list[Issue]],
) -> MetricValue:
    def result(status: FigureStatus, reason: str, value=None, source=None) -> MetricValue:
        return MetricValue(metric.metric_id, statement.key, status, value, reason,
                           statement.components, statement.entry_ids, source)

    if klass.derivability is Derivability.NOT_DERIVABLE:
        return result(FigureStatus.NOT_DERIVABLE, _not_derivable_reason(klass))
    blocking = _blocking(metric, statement, gaps)
    if blocking:
        return result(FigureStatus.WITHHELD, "; ".join(f"{i.kind}: {i.detail}" for i in blocking))
    opening = None
    if metric.inputs:
        opening = openings.get(statement.key)
        if opening is None:
            return result(FigureStatus.MISSING_INPUT, _missing_input_reason(statement))
    try:
        value = metric.compute(statement, None if opening is None else opening.amount_minor)
    except Undefined as error:
        return result(FigureStatus.UNDEFINED, str(error))
    return result(FigureStatus.PUBLISHED, metric.formula, value,
                  None if opening is None else opening.source)


def _blocking(
    metric: MetricDefinition, statement: UnitStatement, gaps: Mapping[StatementKey, list[Issue]]
) -> tuple[Issue, ...]:
    categories = {line.value for line in metric.lines} | ({CASH} if metric.reads_cash else set())
    found = [i for i in statement.issues if any(i.blocks(c) for c in categories)]
    if metric.inputs:
        found.extend(gaps.get(statement.key, ()))
    return tuple(found)


def _not_derivable_reason(klass: MetricClass) -> str:
    parts = []
    if klass.missing_lines:
        parts.append("the chart maps no source for " + ", ".join(klass.missing_lines))
    if klass.missing_cash:
        parts.append("the chart maps no cash flow for " + ", ".join(
            f"{activity} {direction}" for activity, direction in klass.missing_cash))
    if klass.unclassified_cash:
        parts.append("some cash rules have no cash-flow activity")
    if klass.inputs:
        parts.append("it would also need " + ", ".join(klass.inputs))
    return "; ".join(parts)


def _missing_input_reason(statement: UnitStatement) -> str:
    if statement.key.component_id is not None:
        return "the opening cash balance is an owner-level input"
    return f"no opening cash balance for {statement.key}"


def read_period_states(persistence: Any, periods: Mapping[str, str]) -> dict[str, str]:
    """Read Record to Report's state of each bound period, without writing.

    ``periods`` binds a period label to its R2R ``accounting_period`` entity id, as
    :class:`~sose.accounting.r2r.R2RPeriodGate` does. A missing entity is left out, so
    the period is unbound; an entity labelled with another period is refused.
    """
    states: dict[str, str] = {}
    persistence = entity_reads_of(persistence)  # entity_reads or a core fallback (#978)
    for label, period_id in sorted(periods.items()):
        period = persistence.entity(PERIOD_ENTITY_TYPE, period_id)
        if period is None:
            continue
        if period.attributes.get("period") != label:
            raise AccountingContractError(
                f"Record to Report period {period_id} is "
                f"{period.attributes.get('period')!r}, not {label}"
            )
        states[label] = period.state
    return states


class PeriodsMoved(AccountingContractError):
    """A bound R2R period changed while the books were read, on every attempt."""


def _period_versions(persistence: Any, periods: Mapping[str, str]) -> dict[str, object]:
    versions: dict[str, object] = {}
    persistence = entity_reads_of(persistence)
    for label, period_id in sorted(periods.items()):
        period = persistence.entity(PERIOD_ENTITY_TYPE, period_id)
        versions[label] = None if period is None else (period.state, period.version)
    return versions


def read_books(
    ledger: Any, periods: Mapping[str, str], *, attempts: int = 3
) -> tuple[PostingLedger, dict[str, str]]:
    """Read R2R's period states and the posted entries as one consistent view (#869).

    ``ledger`` is a :class:`~sose.accounting.durable.DurablePostingLedger` whose
    store also holds the R2R periods. The states are read before the entries, and
    each bound period's state and version again after them. Since the R2R gate lets
    no posting commit into a period after its close, an unchanged closed period has
    all of its entries in the replay. A period that moved (a close, a reopen) is read
    again, up to ``attempts`` times, then :class:`PeriodsMoved` is raised.
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    store = ledger.persistence
    for _ in range(attempts):
        before = _period_versions(store, periods)
        states = read_period_states(store, periods)
        replayed = ledger.replay()
        if _period_versions(store, periods) == before:
            return replayed, states
    raise PeriodsMoved(f"Record to Report periods kept changing over {attempts} reads")


__all__ = [
    "FigureStatus",
    "FinancialReport",
    "MetricValue",
    "OpeningCash",
    "PeriodsMoved",
    "financial_report",
    "next_period",
    "read_books",
    "read_period_states",
]
