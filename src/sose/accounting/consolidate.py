"""Read-only consolidation of posted entries into per-period statements (#740).

:func:`consolidate` projects a :class:`~sose.accounting.ledger.PostingLedger` (for a
durable store, ``DurablePostingLedger.replay()``) into one :class:`UnitStatement`
per component unit and one per owner. A unit never mixes owners, periods,
currencies or value statuses. The owner statement adds its components' statements
once each and keeps them as provenance.

Before any figure is used, each unit is validated and every failure is kept as an
:class:`Issue` naming the figures it affects:

- **period**: Record to Report has the period bound and ``closed``;
- **balance**: debits equal credits in the unit;
- **reconciliation**: every mapped source effect of the unit is posted exactly, and
  no entry lacks its source effect (ADR-0017 section 7);
- **cash**: the cash buckets add up to the movement of the cash accounts;
- **duplicate source**: no source fact is posted by two components of one owner.

Nothing here writes: the ledger, the effects and the R2R period states are inputs.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from sose.accounting.chart import AccountingContractError, ChartOfAccounts, Side
from sose.accounting.effects import SourceEffect
from sose.accounting.ledger import PostingLedger
from sose.accounting.posting import PostingEntry
from sose.accounting.reconcile import ReconciliationStatus, reconcile
from sose.accounting.statements import (
    CASH,
    CashActivity,
    CashBucket,
    CashDirection,
    Consolidation,
    Issue,
    IssueKind,
    PnlLine,
    StatementKey,
    StatementMapping,
    UnitStatement,
    cash_direction,
)

CLOSED_PERIOD_STATE = "closed"
_BLOCKING = frozenset({
    ReconciliationStatus.UNPOSTED,
    ReconciliationStatus.MISMATCHED,
    ReconciliationStatus.UNAVAILABLE,
})


@dataclass(slots=True)
class _Unit:
    entries: list[PostingEntry] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    unmapped: int = 0


def consolidate(
    ledger: PostingLedger,
    effects: Iterable[SourceEffect],
    mapping: StatementMapping,
    period_states: Mapping[str, str],
) -> Consolidation:
    """Project ``ledger`` into validated component and owner statements.

    ``effects`` are the source effects the entries claim to project; ``period_states``
    maps a period label to its Record to Report state (see :func:`read_period_states`).
    """
    chart = ledger.chart
    mapping.check(chart)
    units = _units(ledger, list(effects), chart, mapping)
    lines, cash = mapping.covered_lines(chart), mapping.covered_cash(chart)
    components = tuple(
        _statement(key, unit, chart, mapping, (lines, cash), period_states)
        for key, unit in sorted(units.items(), key=lambda item: item[0].sort_key())
    )
    return Consolidation(
        chart_id=chart.chart_id,
        chart_version=chart.version,
        mapping_id=mapping.mapping_id,
        mapping_version=mapping.version,
        covered_lines=lines,
        covered_cash=cash,
        all_cash_classified=mapping.all_cash_classified(chart),
        components=components,
        owners=_owners(components, _duplicate_sources(ledger)),
    )


def _key(effect: SourceEffect) -> StatementKey:
    return StatementKey(effect.owner_id, effect.period, effect.currency,
                        effect.value_status, effect.component_id)


def _units(
    ledger: PostingLedger,
    effects: list[SourceEffect],
    chart: ChartOfAccounts,
    mapping: StatementMapping,
) -> dict[StatementKey, _Unit]:
    units: dict[StatementKey, _Unit] = defaultdict(_Unit)
    for entry in ledger.entries():
        units[_key(entry.source)].entries.append(entry)
    report = reconcile(effects, ledger)
    by_id = {effect.effect_id: effect for effect in effects}
    for item in report.items:
        effect = by_id[item.effect_id]
        unit = units[_key(effect)]
        if item.status is ReconciliationStatus.UNMAPPED:
            unit.unmapped += 1
        elif item.status in _BLOCKING:
            rule = chart.rule_for(effect.domain, effect.entity_type, effect.event)
            issue = Issue(
                IssueKind.UNRECONCILED,
                f"{item.status} source effect {item.effect_id} ({rule.rule_id})",
                _categories((rule.debit, rule.credit), chart, mapping),
            )
            unit.issues.append(issue)
            _flag_posted_unit(units, ledger.get(item.entry_id), _key(effect), issue)
    for entry_id in report.orphan_entry_ids:
        entry = ledger.get(entry_id)
        affects = _categories([line.account for line in entry.lines], chart, mapping)
        units[_key(entry.source)].issues.append(Issue(
            IssueKind.UNRECONCILED, f"entry {entry_id} has no source effect", affects,
        ))
    return units


def _flag_posted_unit(
    units: dict[StatementKey, _Unit], entry: PostingEntry | None, key: StatementKey, issue: Issue
) -> None:
    """A mismatched entry may sit in another unit (another period, say): flag it there too."""
    if entry is not None and _key(entry.source) != key:
        units[_key(entry.source)].issues.append(issue)


def _categories(
    accounts: Iterable[str], chart: ChartOfAccounts, mapping: StatementMapping
) -> frozenset[str]:
    categories = set()
    for key in accounts:
        line = mapping.line_of(key)
        if line is not None:
            categories.add(line.value)
        if chart.account(key).cash:
            categories.add(CASH)
    return frozenset(categories)


@dataclass(slots=True)
class _Sums:
    pnl: dict[PnlLine, int]
    cash: dict[CashBucket, int]
    inflow: int = 0
    outflow: int = 0
    debit: int = 0
    credit: int = 0
    cash_accounts: int = 0
    """Net debit of the cash accounts, from the lines themselves."""

    def add(self, entry: PostingEntry, chart: ChartOfAccounts, mapping: StatementMapping) -> None:
        rule = _rule(chart, entry)
        direction = cash_direction(rule, chart)
        if direction is not None:
            bucket = (mapping.activity_of(rule.rule_id), direction)
            self.cash[bucket] = self.cash.get(bucket, 0) + entry.amount_minor
            if direction is CashDirection.INFLOW:
                self.inflow += entry.amount_minor
            else:
                self.outflow += entry.amount_minor
        for line in entry.lines:
            debit = line.side is Side.DEBIT
            self.debit += line.amount_minor if debit else 0
            self.credit += 0 if debit else line.amount_minor
            signed = -line.amount_minor if debit else line.amount_minor
            pnl_line = mapping.line_of(line.account)
            if pnl_line is not None:
                self.pnl[pnl_line] += signed
            if chart.account(line.account).cash:
                self.cash_accounts -= signed

    def issues(self) -> list[Issue]:
        issues = []
        if self.debit != self.credit:
            issues.append(Issue(IssueKind.UNBALANCED, f"debits {self.debit} != credits {self.credit}"))
        if self.inflow - self.outflow != self.cash_accounts:
            issues.append(Issue(
                IssueKind.CASH_UNRECONCILED,
                f"cash buckets move {self.inflow - self.outflow}, "
                f"cash accounts move {self.cash_accounts}",
                frozenset({CASH}),
            ))
        return issues


def _statement(
    key: StatementKey,
    unit: _Unit,
    chart: ChartOfAccounts,
    mapping: StatementMapping,
    coverage: tuple[frozenset[PnlLine], frozenset[tuple[CashActivity, CashDirection]]],
    period_states: Mapping[str, str],
) -> UnitStatement:
    lines, covered_cash = coverage
    sums = _Sums(pnl=dict.fromkeys(sorted(lines), 0), cash=dict.fromkeys(sorted(covered_cash), 0))
    for entry in unit.entries:
        sums.add(entry, chart, mapping)
    issues = (*_period_issues(key.period, period_states), *unit.issues, *sums.issues())
    return UnitStatement(
        key=key,
        components=(key.component_id,),
        entry_ids=tuple(entry.entry_id for entry in unit.entries),
        rule_ids=tuple(sorted({entry.rule_id for entry in unit.entries})),
        pnl=sums.pnl,
        cash=sums.cash,
        cash_inflow_minor=sums.inflow,
        cash_outflow_minor=sums.outflow,
        unmapped_effects=unit.unmapped,
        issues=issues,
    )


def _rule(chart: ChartOfAccounts, entry: PostingEntry):
    source = entry.source
    rule = chart.rule_for(source.domain, source.entity_type, source.event)
    if rule is None or rule.rule_id != entry.rule_id:
        raise AccountingContractError(f"entry {entry.entry_id} does not follow {chart.chart_id}")
    return rule


def _period_issues(period: str, period_states: Mapping[str, str]) -> tuple[Issue, ...]:
    state = period_states.get(period)
    if state is None:
        return (Issue(IssueKind.PERIOD_UNBOUND, f"no Record to Report state for {period}"),)
    if state != CLOSED_PERIOD_STATE:
        return (Issue(IssueKind.PERIOD_NOT_CLOSED, f"Record to Report period {period} is {state}"),)
    return ()


def _duplicate_sources(ledger: PostingLedger) -> tuple[tuple[str, tuple[str, ...], frozenset[str]], ...]:
    """Source facts that two or more components of one owner posted: (fact, components, entries)."""
    facts: dict[tuple, dict[str, str]] = defaultdict(dict)
    for entry in ledger.entries():
        source = entry.source
        fact = (source.owner_id, source.domain, source.entity_type, source.entity_id,
                source.event, source.source_event_id)
        facts[fact][source.component_id] = entry.entry_id
    return tuple(
        (".".join(fact), tuple(sorted(posted)), frozenset(posted.values()))
        for fact, posted in sorted(facts.items())
        if len(posted) > 1
    )


def _owners(
    components: tuple[UnitStatement, ...],
    duplicates: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...],
) -> tuple[UnitStatement, ...]:
    groups: dict[StatementKey, list[UnitStatement]] = defaultdict(list)
    for statement in components:
        key = statement.key
        owner_key = StatementKey(key.owner_id, key.period, key.currency, key.value_status, None)
        groups[owner_key].append(statement)
    return tuple(
        _owner_statement(key, parts, duplicates)
        for key, parts in sorted(groups.items(), key=lambda item: item[0].sort_key())
    )


def _add(total: dict, part: Mapping) -> dict:
    for key, amount in part.items():
        total[key] = total.get(key, 0) + amount
    return total


def _owner_issues(
    parts: list[UnitStatement],
    entry_ids: frozenset[str],
    duplicates: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...],
) -> tuple[Issue, ...]:
    inherited = [
        Issue(issue.kind, f"component {part.key.component_id}: {issue.detail}", issue.affects)
        for part in parts
        for issue in part.issues
    ]
    duplicated = [
        Issue(IssueKind.DUPLICATE_SOURCE, f"source fact {fact} posted by components {posted_by}")
        for fact, posted_by, entries in duplicates
        if entries & entry_ids
    ]
    return (*inherited, *duplicated)


def _owner_statement(
    key: StatementKey,
    parts: list[UnitStatement],
    duplicates: tuple[tuple[str, tuple[str, ...], frozenset[str]], ...],
) -> UnitStatement:
    pnl: dict[PnlLine, int] = {}
    cash: dict[CashBucket, int] = {}
    for part in parts:
        _add(pnl, part.pnl)
        _add(cash, part.cash)
    entry_ids = tuple(sorted(entry for part in parts for entry in part.entry_ids))
    return UnitStatement(
        key=key,
        components=tuple(part.key.component_id for part in parts),
        entry_ids=entry_ids,
        rule_ids=tuple(sorted({rule for part in parts for rule in part.rule_ids})),
        pnl=pnl,
        cash=cash,
        cash_inflow_minor=sum(part.cash_inflow_minor for part in parts),
        cash_outflow_minor=sum(part.cash_outflow_minor for part in parts),
        unmapped_effects=sum(part.unmapped_effects for part in parts),
        issues=_owner_issues(parts, frozenset(entry_ids), duplicates),
    )


__all__ = [
    "CASH",
    "CLOSED_PERIOD_STATE",
    "CashBucket",
    "Consolidation",
    "Issue",
    "IssueKind",
    "StatementKey",
    "UnitStatement",
    "consolidate",
]
