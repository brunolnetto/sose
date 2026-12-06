"""Append-only accounting posting records on PostgreSQL (#739, ADR-0017 section 6).

It also gives the Record to Report period gate its locked read (#869). At READ
COMMITTED a unit of work works on the snapshot it loaded when it began, so a
period close committed after that would go unseen. The gate instead reads the
period's committed record ``FOR SHARE``: it waits for a close that already wrote
the record and sees its result, and a later close waits for the posting to commit.
"""

from __future__ import annotations

import psycopg
from psycopg import sql

from .codec import dumps, loads


class PostgresPostingWritesMixin:
    """Write ``posting_entries`` records with an insert that never overwrites.

    Concurrent writers of one ``entry_id`` both pass the in-memory check of their
    own snapshot. The record table's primary key serializes them here: the later
    insert waits for the earlier commit, finds its row and compares content. An
    exact replay is a no-op; changed content raises ``PostingConflict``, which
    rolls the whole unit of work back. Must precede ``PostgresRecordWritesMixin``
    in the MRO.
    """

    _connection: psycopg.Connection
    _record_table: sql.Identifier

    def _committed_entity_for_share(self, entity_type: str, entity_id: str):
        """Lock one committed entity record in share mode and decode it; ``None`` if absent."""
        row = self._connection.execute(
            sql.SQL(
                "SELECT payload FROM {} WHERE collection = 'entities' AND record_key = %s "
                "FOR SHARE"
            ).format(self._record_table),
            (dumps((entity_type, entity_id)),),
        ).fetchone()
        return None if row is None else loads(str(row[0]))

    def _write_record_change(self, change) -> None:
        if change.collection != "posting_entries":
            super()._write_record_change(change)
            return
        if change.operation != "upsert":
            raise ValueError("PostgreSQL posting entries are append-only")
        self._insert_posting_entry(change)

    def _insert_posting_entry(self, change) -> None:
        from sose.accounting.durable import check_same_content

        stored = self._connection.execute(
            sql.SQL(
                """
                    INSERT INTO {}(collection, record_key, position, payload)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT(collection, record_key) DO NOTHING
                    RETURNING record_key
                    """
            ).format(self._record_table),
            (change.collection, change.key, change.position, change.payload),
        ).fetchone()
        if stored is not None:
            return
        original = self._connection.execute(
            sql.SQL("SELECT payload FROM {} WHERE collection = %s AND record_key = %s").format(
                self._record_table
            ),
            (change.collection, change.key),
        ).fetchone()
        if original is None:
            raise RuntimeError(f"posting entry {change.key} conflicted but cannot be read")
        check_same_content(loads(str(original[0])), loads(change.payload))
