"""Durable posting entries on SOSE persistence, and their replay (ADR-0017 section 6).

:class:`DurablePostingLedger` records posting entries through the persistence's
unit of work, so Memory, SQLite and PostgreSQL keep them with the rest of the
durable state. It follows :class:`~sose.accounting.ledger.PostingLedger` exactly:
an identical entry again is a no-op, the same ``entry_id`` with another
``content_hash`` is a :class:`PostingConflict`, and only the chart's projection of
a source is accepted. :meth:`DurablePostingLedger.replay` rebuilds the in-memory
ledger from what is stored, so balances and the trial balance after a restart are
computed by the same code as before it.

The store holds a projection of domain facts. It is not an accounting authority:
an optional :class:`~sose.accounting.r2r.R2RPeriodGate` lets Record to Report's
period lifecycle decide which periods accept new postings.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from sose.accounting.chart import AccountingContractError, ChartOfAccounts
from sose.accounting.ledger import PostingConflict, PostingLedger, RecordOutcome, check_conforms
from sose.accounting.posting import PostingEntry
from sose.core.capability import supports

if TYPE_CHECKING:
    from sose.accounting.r2r import R2RPeriodGate


@dataclass(frozen=True, slots=True)
class PostingRecord:
    """The persisted form of one :class:`PostingEntry`.

    ``entry_json`` is the entry's canonical JSON, including ``chart_version`` as
    provenance. ``entry_id``, ``content_hash``, ``chart_id`` and ``chart_major`` are
    stored beside it so that stores can key, compare and filter without parsing it.
    """

    entry_id: str
    content_hash: str
    chart_id: str
    chart_major: int
    entry_json: str

    @classmethod
    def of(cls, entry: PostingEntry) -> PostingRecord:
        return cls(
            entry_id=entry.entry_id,
            content_hash=entry.content_hash,
            chart_id=entry.chart_id,
            chart_major=entry.chart_major,
            entry_json=entry.canonical_json(),
        )

    def entry(self) -> PostingEntry:
        """Decode and re-validate the entry; a record that disagrees with it is refused."""
        entry = PostingEntry.model_validate_json(self.entry_json)
        if PostingRecord.of(entry) != self:
            raise AccountingContractError(
                f"stored posting record {self.entry_id} does not match its entry"
            )
        return entry


@runtime_checkable
class PostingStore(Protocol):
    """The read side of ``posting_ledger`` (#978, ADR-0022).

    Structural twin of ``PostingLedgerReads`` in ``sose.persistence.base``, which
    ``accounting`` may not import (ADR-0021); a test keeps their signatures equal.
    ``transaction`` is core, not part of the capability: :meth:`DurablePostingLedger.record`
    forwards adapter-specific keywords (``owner_id``, ``owner_epoch``, ...) to it.
    """

    def posting_entry(self, entry_id: str) -> PostingRecord | None: ...
    def posting_entries(self) -> tuple[PostingRecord, ...]: ...


@runtime_checkable
class PostingUnitOfWork(Protocol):
    """Twin of ``PostingLedgerUnitOfWork``: the write side of ``posting_ledger``."""

    def get_posting_entry(self, entry_id: str) -> PostingRecord | None: ...
    def posting_entries(self) -> tuple[PostingRecord, ...]: ...
    def save_posting_entry(self, record: PostingRecord) -> None: ...


def _require(obj: Any, capability: type, what: str) -> None:
    if not supports(obj, capability):
        raise TypeError(
            f"{what} {type(obj).__name__} lacks the 'posting_ledger' persistence capability "
            f"({capability.__name__}); durable postings need it"
        )


def check_same_content(stored: PostingRecord, incoming: PostingRecord) -> None:
    """Accept an exact replay of ``stored``; raise :class:`PostingConflict` otherwise.

    A replay under a later chart minor has the same ``content_hash`` and is accepted;
    the first stored version is kept.
    """
    if stored.entry_id != incoming.entry_id:
        raise ValueError("compared posting records of different identities")
    if stored.content_hash != incoming.content_hash:
        raise PostingConflict(
            f"entry {incoming.entry_id} already recorded with {stored.content_hash}, "
            f"refusing {incoming.content_hash}"
        )


class DurablePostingLedger:
    """Entries of one chart, stored by a SOSE persistence adapter.

    ``record`` uses its own transaction; ``record_in`` writes inside the caller's
    unit of work, so that a posting commits atomically with the domain writes that
    caused it. Keyword arguments of ``record`` and ``record_all`` (``owner_epoch``,
    ``writer_scope``, ``owner_id``) are passed to ``persistence.transaction``.
    """

    def __init__(
        self,
        persistence: Any,
        chart: ChartOfAccounts,
        *,
        period_gate: R2RPeriodGate | None = None,
    ) -> None:
        _require(persistence, PostingStore, "persistence")
        self._persistence = persistence
        self._chart = chart
        self._period_gate = period_gate

    @property
    def chart(self) -> ChartOfAccounts:
        return self._chart

    @property
    def persistence(self) -> Any:
        return self._persistence

    @property
    def period_gate(self) -> R2RPeriodGate | None:
        return self._period_gate

    def record_in(self, uow: Any, entry: PostingEntry) -> RecordOutcome:
        _require(uow, PostingUnitOfWork, "unit of work")
        record = PostingRecord.of(entry)
        stored = uow.get_posting_entry(entry.entry_id)
        if stored is not None:
            check_same_content(stored, record)
            return RecordOutcome.DUPLICATE
        check_conforms(entry, self._chart)
        if self._period_gate is not None:
            self._period_gate.check(uow, entry)
        uow.save_posting_entry(record)
        return RecordOutcome.APPLIED

    def record(self, entry: PostingEntry, **transaction: Any) -> RecordOutcome:
        """Record one entry in its own transaction.

        On PostgreSQL, two writers racing on the same new identity both report
        ``APPLIED`` when their content is equal: the store keeps one entry. When the
        content differs, the later commit raises :class:`PostingConflict`.
        """
        with self._persistence.transaction(**transaction) as uow:
            return self.record_in(uow, entry)

    def record_all(
        self, entries: Iterable[PostingEntry], **transaction: Any
    ) -> dict[RecordOutcome, int]:
        """Record entries one transaction each; stops at the first error, keeping earlier ones."""
        counts = {RecordOutcome.APPLIED: 0, RecordOutcome.DUPLICATE: 0}
        for entry in entries:
            counts[self.record(entry, **transaction)] += 1
        return counts

    def get(self, entry_id: str) -> PostingEntry | None:
        record = self._persistence.posting_entry(entry_id)
        return None if record is None else record.entry()

    def entries(self) -> tuple[PostingEntry, ...]:
        """This chart major's stored entries in ``entry_id`` order; other charts are skipped."""
        chart = self._chart
        return tuple(
            record.entry()
            for record in self._persistence.posting_entries()
            if record.chart_id == chart.chart_id and record.chart_major == chart.major
        )

    def replay(self) -> PostingLedger:
        """Rebuild the in-memory ledger from the stored entries, re-checking each one."""
        ledger = PostingLedger(self._chart)
        ledger.record_all(self.entries())
        return ledger


__all__ = [
    "DurablePostingLedger",
    "PostingRecord",
    "PostingStore",
    "PostingUnitOfWork",
    "check_same_content",
]
