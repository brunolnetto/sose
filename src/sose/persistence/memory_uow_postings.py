"""Accounting posting records of the in-memory unit of work (#739, ADR-0017).

A posting record is keyed by its ``entry_id`` and is append-only: saving the same
identity again with the same ``content_hash`` changes nothing, and with another
``content_hash`` it raises ``PostingConflict``. There is no delete.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sose.accounting.durable import PostingRecord

    from .memory import _State


class PostingRecordsUnitOfWorkMixin:
    """Staged reads and idempotent writes of durable posting records."""

    _working: _State

    def get_posting_entry(self, entry_id: str) -> PostingRecord | None:
        return self._working.posting_entries.get(entry_id)

    def posting_entries(self) -> tuple[PostingRecord, ...]:
        """All posting records of this snapshot, in ``entry_id`` order."""
        entries = self._working.posting_entries
        return tuple(entries[key] for key in sorted(entries))

    def save_posting_entry(self, record: PostingRecord) -> None:
        from sose.accounting.durable import PostingRecord, check_same_content

        if not isinstance(record, PostingRecord):
            raise TypeError("save_posting_entry needs a PostingRecord")
        previous = self._working.posting_entries.get(record.entry_id)
        if previous is not None:
            check_same_content(previous, record)
            return
        self._working.posting_entries[record.entry_id] = record
        self._mark_dirty("posting_entries", record.entry_id)
