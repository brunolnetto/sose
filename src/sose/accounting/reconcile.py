"""Reconcile source monetary effects with posted entries (ADR-0017 section 7).

Every effect gets a status; no effect is dropped and no missing amount becomes
zero. A group total is ``None`` when any of its source amounts is unavailable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from sose.accounting.chart import AccountingContractError
from sose.accounting.effects import SourceEffect
from sose.accounting.ledger import BalanceKey, PostingLedger
from sose.accounting.posting import PostingEntry, entry_id, post


class ReconciliationStatus(StrEnum):
    RECONCILED = "reconciled"
    """The posted entry is exactly the chart's projection of the effect."""
    UNPOSTED = "unposted"
    """The effect is mappable and recorded an amount, but no entry exists."""
    MISMATCHED = "mismatched"
    """An entry exists under the effect's identity with different content."""
    UNAVAILABLE = "unavailable"
    """The source recorded no amount; nothing may be posted for it."""
    UNMAPPED = "unmapped"
    """The chart maps no rule for the source event."""


@dataclass(frozen=True, slots=True)
class EffectReconciliation:
    effect_id: str
    entry_id: str
    status: ReconciliationStatus
    source_minor: int | None
    posted_minor: int | None


@dataclass(frozen=True, slots=True)
class GroupTotal:
    key: BalanceKey
    source_minor: int | None
    """Sum of mapped source amounts, or ``None`` if any of them is unavailable."""
    posted_minor: int
    unavailable: int
    unmapped: int

    @property
    def reconciled(self) -> bool:
        return self.source_minor is not None and self.source_minor == self.posted_minor


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    items: tuple[EffectReconciliation, ...]
    orphan_entry_ids: tuple[str, ...]
    """Entries whose source effect is not among the reconciled effects."""
    totals: tuple[GroupTotal, ...]

    @property
    def ok(self) -> bool:
        """Every effect reconciled, no orphan entry, every total reconciled."""
        return (
            all(item.status is ReconciliationStatus.RECONCILED for item in self.items)
            and not self.orphan_entry_ids
            and all(total.reconciled for total in self.totals)
        )


def reconcile(effects: Iterable[SourceEffect], ledger: PostingLedger) -> ReconciliationReport:
    unique = _unique_effects(effects)
    chart = ledger.chart
    items = tuple(_item(effect, ledger) for effect in unique.values())
    expected_ids = {entry_id(chart.chart_id, chart.major, e) for e in unique.values()}
    orphans = tuple(
        entry.entry_id for entry in ledger.entries() if entry.entry_id not in expected_ids
    )
    return ReconciliationReport(
        items=items,
        orphan_entry_ids=orphans,
        totals=_totals(unique.values(), items, ledger),
    )


def _unique_effects(effects: Iterable[SourceEffect]) -> dict[str, SourceEffect]:
    unique: dict[str, SourceEffect] = {}
    for effect in effects:
        known = unique.setdefault(effect.effect_id, effect)
        if known != effect:
            raise AccountingContractError(
                f"source effect {effect.effect_id} was reported with different content"
            )
    return dict(sorted(unique.items()))


def _item(effect: SourceEffect, ledger: PostingLedger) -> EffectReconciliation:
    chart = ledger.chart
    identity = entry_id(chart.chart_id, chart.major, effect)
    entry = ledger.get(identity)
    posted = None if entry is None else entry.amount_minor
    status = _status(effect, ledger, entry)
    return EffectReconciliation(effect.effect_id, identity, status, effect.amount_minor, posted)


def _status(
    effect: SourceEffect, ledger: PostingLedger, entry: PostingEntry | None
) -> ReconciliationStatus:
    if ledger.chart.rule_for(effect.domain, effect.entity_type, effect.event) is None:
        return ReconciliationStatus.UNMAPPED
    if not effect.available:
        return ReconciliationStatus.UNAVAILABLE
    if entry is None:
        return ReconciliationStatus.UNPOSTED
    if entry.content_hash != post(effect, ledger.chart).content_hash:
        return ReconciliationStatus.MISMATCHED
    return ReconciliationStatus.RECONCILED


def _totals(
    effects: Iterable[SourceEffect],
    items: tuple[EffectReconciliation, ...],
    ledger: PostingLedger,
) -> tuple[GroupTotal, ...]:
    status = {item.effect_id: item.status for item in items}
    groups: dict[BalanceKey, list] = {}
    for effect in effects:
        group = groups.setdefault(_key(effect), [0, 0, 0, 0])
        _add_source(group, effect, status[effect.effect_id])
    for entry in ledger.entries():
        groups.setdefault(BalanceKey.of(entry), [0, 0, 0, 0])[1] += entry.amount_minor
    return tuple(
        GroupTotal(key, None if unavailable else source, posted, unavailable, unmapped)
        for key, (source, posted, unavailable, unmapped) in sorted(groups.items())
    )


def _add_source(group: list, effect: SourceEffect, status: ReconciliationStatus) -> None:
    if status is ReconciliationStatus.UNMAPPED:
        group[3] += 1
    elif status is ReconciliationStatus.UNAVAILABLE:
        group[2] += 1
    else:
        group[0] += effect.amount_minor


def _key(effect: SourceEffect) -> BalanceKey:
    return BalanceKey(
        effect.owner_id, effect.component_id, effect.period, effect.currency, effect.value_status
    )


__all__ = [
    "EffectReconciliation",
    "GroupTotal",
    "ReconciliationReport",
    "ReconciliationStatus",
    "reconcile",
]
