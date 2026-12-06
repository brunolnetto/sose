"""Accounting posting records of the in-memory unit of work (#739, ADR-0017).

A posting record is keyed by its ``entry_id`` and is append-only: saving the same
identity again with the same ``content_hash`` changes nothing, and with another
``content_hash`` it raises ``PostingConflict``. There is no delete.

:meth:`PostingRecordsUnitOfWorkMixin.get_entity_for_share` is the read the
Record to Report period gate uses (#869). It returns the entity as it stands when
this unit of work can no longer be overtaken by another writer of it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sose.accounting.durable import PostingRecord
    from sose.domain.entity import Entity

    from .memory import _State


class PostingRecordsUnitOfWorkMixin:
    """Staged reads and idempotent writes of durable posting records."""

    _working: _State
    _owner: object
    _dirty_records: set[tuple[str, object]]

    def get_entity_for_share(self, entity_type: str, entity_id: str) -> Entity | None:
        """Read an entity that no other writer can change before this unit of work ends.

        An adapter whose transactions overlap (PostgreSQL at READ COMMITTED) provides
        ``_committed_entity_for_share``: it locks the committed record in share mode,
        waiting for a writer that holds it, and returns what that writer committed.
        A writer of the entity then waits for this unit of work to end. Memory and
        SQLite serialize their write transactions, so this unit of work's snapshot is
        already current and is returned. So is an entity this unit of work changed.
        """
        locked_read = getattr(self._owner, "_committed_entity_for_share", None)
        if locked_read is not None:
            committed = locked_read(entity_type, entity_id)
            if ("entities", (entity_type, entity_id)) not in self._dirty_records:
                return committed
        return self.get_entity(entity_type, entity_id)  # type: ignore[attr-defined]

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
