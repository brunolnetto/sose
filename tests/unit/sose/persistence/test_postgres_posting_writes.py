"""PostgreSQL posting-entry write path without a server (#739 PR 2).

The integration suite races real connections; this pins each branch of the
append-only insert with a scripted connection.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest
from psycopg import sql

from sose.accounting import REFERENCE_CHART, PostingConflict, PostingRecord, SourceEffect, post
from sose.persistence.codec import dumps
from sose.persistence.postgres_postings import PostgresPostingWritesMixin
from sose.persistence.records import StateRecordChange

RECORD = PostingRecord.of(post(
    SourceEffect(
        owner_id="org-1", component_id="o2c", domain="order_to_cash",
        entity_type="sales_order", entity_id="order-1", event="invoice",
        source_event_id="order-1:invoice", occurred_at=datetime(2026, 9, 3, tzinfo=UTC),
        period="2026-09", currency="USD", amount_minor=100,
    ),
    REFERENCE_CHART,
))


class _Rows:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.calls = 0

    def execute(self, query, params):
        self.calls += 1
        return _Rows(self.rows.pop(0))


class _Base:
    def __init__(self):
        self.generic = []

    def _write_record_change(self, change):
        self.generic.append(change)


class _Writer(PostgresPostingWritesMixin, _Base):
    def __init__(self, *rows):
        super().__init__()
        self._connection = _Connection(*rows)
        self._record_table = sql.Identifier("sose_record")


def change(record=RECORD, operation="upsert", collection="posting_entries"):
    return StateRecordChange(
        operation=operation, collection=collection, key=dumps(record.entry_id),
        position=0, payload=dumps(record),
    )


def test_other_collections_use_the_generic_write() -> None:
    writer = _Writer()
    other = change(collection="entities")
    writer._write_record_change(other)
    assert writer.generic == [other]
    assert writer._connection.calls == 0


def test_a_new_entry_is_inserted_once() -> None:
    writer = _Writer(("key",))
    writer._write_record_change(change())
    assert writer._connection.calls == 1


def test_an_exact_replay_of_a_committed_entry_is_a_no_op() -> None:
    writer = _Writer(None, (dumps(RECORD),))
    writer._write_record_change(change())
    assert writer._connection.calls == 2


def test_changed_content_of_a_committed_entry_is_a_conflict() -> None:
    other = dataclasses.replace(RECORD, content_hash="sha256:other")
    with pytest.raises(PostingConflict):
        _Writer(None, (dumps(other),))._write_record_change(change())


def test_an_unreadable_conflicting_row_fails_closed() -> None:
    with pytest.raises(RuntimeError, match="cannot be read"):
        _Writer(None, None)._write_record_change(change())


def test_posting_entries_are_never_deleted() -> None:
    with pytest.raises(ValueError, match="append-only"):
        _Writer()._write_record_change(change(operation="delete"))
