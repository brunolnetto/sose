"""An in-memory, idempotent set of posting entries and its balances (ADR-0017 section 6).

This is the reference semantics of recording: a durable store must behave the same
way, keyed by ``entry_id`` and checked by ``content_hash``. It is a derived
projection of source effects, never an accounting authority of its own: Record to
Report keeps its journal, reconciliation and close lifecycle.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from sose.accounting.chart import AccountingContractError, ChartOfAccounts, Side
from sose.accounting.effects import ValueStatus
from sose.accounting.posting import PostingEntry, post


class PostingConflict(AccountingContractError):
    """The same entry identity arrived with different content."""


class RecordOutcome(StrEnum):
    APPLIED = "applied"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True, order=True)
class BalanceKey:
    """The unit within which amounts may be added: never across these dimensions."""

    owner_id: str
    component_id: str
    period: str
    currency: str
    value_status: ValueStatus

    @classmethod
    def of(cls, entry: PostingEntry) -> BalanceKey:
        source = entry.source
        return cls(
            source.owner_id,
            source.component_id,
            source.period,
            source.currency,
            source.value_status,
        )


@dataclass(frozen=True, slots=True)
class AccountBalance:
    debit_minor: int
    credit_minor: int

    @property
    def net_debit_minor(self) -> int:
        return self.debit_minor - self.credit_minor


class PostingLedger:
    """Entries of one chart, keyed by ``entry_id``.

    Recording an identical entry again is a no-op (``DUPLICATE``). The same
    ``entry_id`` with another ``content_hash`` raises :class:`PostingConflict` and
    leaves the ledger unchanged. Every entry must be exactly the chart's projection
    of its source, so a hand-built entry cannot bypass the mapping.
    """

    def __init__(self, chart: ChartOfAccounts) -> None:
        self._chart = chart
        self._entries: dict[str, PostingEntry] = {}

    @property
    def chart(self) -> ChartOfAccounts:
        return self._chart

    def record(self, entry: PostingEntry) -> RecordOutcome:
        existing = self._entries.get(entry.entry_id)
        if existing is not None:
            if existing.content_hash != entry.content_hash:
                raise PostingConflict(
                    f"entry {entry.entry_id} already recorded with {existing.content_hash}, "
                    f"refusing {entry.content_hash}"
                )
            return RecordOutcome.DUPLICATE
        check_conforms(entry, self._chart)
        self._entries[entry.entry_id] = entry
        return RecordOutcome.APPLIED

    def record_all(self, entries: Iterable[PostingEntry]) -> dict[RecordOutcome, int]:
        """Record several entries; stops at the first conflict, keeping earlier ones."""
        counts = {RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: 0}
        for entry in entries:
            counts[self.record(entry)] += 1
        return counts

    def entries(self) -> tuple[PostingEntry, ...]:
        """All entries in ``entry_id`` order: independent of arrival order."""
        return tuple(self._entries[key] for key in sorted(self._entries))

    def get(self, entry_id: str) -> PostingEntry | None:
        return self._entries.get(entry_id)

    def balances(self) -> dict[BalanceKey, dict[str, AccountBalance]]:
        """Debit and credit totals per account, within each :class:`BalanceKey`."""
        sums: dict[BalanceKey, dict[str, list[int]]] = {}
        for entry in self.entries():
            accounts = sums.setdefault(BalanceKey.of(entry), {})
            for line in entry.lines:
                pair = accounts.setdefault(line.account, [0, 0])
                pair[0 if line.side is Side.DEBIT else 1] += line.amount_minor
        return {
            key: {account: AccountBalance(*pair) for account, pair in sorted(accounts.items())}
            for key, accounts in sorted(sums.items())
        }

    def trial_balance(self) -> dict[BalanceKey, int]:
        """Total debits per key; raises if any key's debits and credits differ."""
        return trial_balance(self.balances())


def check_conforms(entry: PostingEntry, chart: ChartOfAccounts) -> None:
    """Raise unless ``entry`` is exactly ``chart``'s projection of its source."""
    if entry.chart_id != chart.chart_id or entry.chart_major != chart.major:
        raise AccountingContractError(
            f"entry belongs to {entry.chart_id} {entry.chart_version}, "
            f"ledger uses {chart.chart_id} {chart.version}"
        )
    expected = post(entry.source, chart)
    if expected.content_hash != entry.content_hash:
        raise AccountingContractError(
            f"entry {entry.entry_id} is not the {chart.chart_id} projection of its source"
        )


def trial_balance(balances: Mapping[BalanceKey, Mapping[str, AccountBalance]]) -> dict[BalanceKey, int]:
    totals: dict[BalanceKey, int] = {}
    for key, accounts in balances.items():
        debit = sum(balance.debit_minor for balance in accounts.values())
        credit = sum(balance.credit_minor for balance in accounts.values())
        if debit != credit:
            raise AccountingContractError(f"{key} does not balance: {debit} != {credit}")
        totals[key] = debit
    return totals


__all__ = [
    "AccountBalance",
    "BalanceKey",
    "PostingConflict",
    "PostingLedger",
    "RecordOutcome",
    "check_conforms",
    "trial_balance",
]
