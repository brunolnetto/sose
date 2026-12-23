from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .codec import CODEC_VERSION
from .memory import (
    MemoryPersistence,
    MemoryUnitOfWork,
    _State,
    fork_state,
    tracked_transaction_depth,
)
from .records import (
    StateRecord,
    StateRecordChange,
    changes_for_dirty_records,
    records_to_state,
)

# 2 adds ``codec_version`` to every line (#993). A journal may mix 1 and 2 lines:
# a schema 1 line was written with codec 2, the only codec record stores have used.
_SCHEMA_VERSION = 2
_CODEC_VERSION_OF_SCHEMA_1 = 2


def _check_entry_versions(entry: dict) -> None:
    """Refuse a line from a newer or unknown schema, or with a newer codec."""
    schema_version = int(entry.get("schema_version", -1))
    if schema_version == 1:
        return
    if schema_version != _SCHEMA_VERSION:
        raise RuntimeError(
            f"unsupported JSONLJournalPersistence schema version: {entry.get('schema_version')}"
        )
    codec_version = entry.get("codec_version")
    if not isinstance(codec_version, int) or not (
        _CODEC_VERSION_OF_SCHEMA_1 <= codec_version <= CODEC_VERSION
    ):
        raise RuntimeError(
            f"unsupported JSONLJournalPersistence codec version: {entry.get('codec_version')}"
        )


def _parses(raw_line: bytes) -> bool:
    try:
        json.loads(raw_line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return True


class JSONLJournalPersistence(MemoryPersistence):
    """Single-writer append-only durable transaction journal.

    Each committed transaction is one JSON line containing record-level deltas.
    A malformed/truncated final line is ignored during replay, so only complete
    transaction records become durable semantic truth.
    """

    def __init__(self, path: str | Path) -> None:
        super().__init__()
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch()
        self._transaction_count = 0
        self._refresh_from_journal()

    @staticmethod
    def _journal_change(raw: dict[str, object]) -> StateRecordChange:
        return StateRecordChange(
            operation=str(raw["operation"]),
            collection=str(raw["collection"]),
            key=str(raw["key"]),
            position=(None if raw.get("position") is None else int(raw["position"])),
            payload=raw.get("payload"),
        )

    @staticmethod
    def _apply_change(
        records: dict[tuple[str, str], StateRecord],
        change: StateRecordChange,
    ) -> None:
        identity = (change.collection, change.key)
        if change.operation == "delete":
            records.pop(identity, None)
            return
        if change.operation != "upsert":
            raise RuntimeError(f"unknown JSONL journal operation: {change.operation}")
        if change.position is None or change.payload is None:
            raise RuntimeError("invalid JSONL journal upsert without payload")
        records[identity] = StateRecord(
            collection=change.collection,
            key=change.key,
            position=change.position,
            payload=str(change.payload),
        )

    def _load_state_from_journal(self) -> tuple[_State, int]:
        records: dict[tuple[str, str], StateRecord] = {}
        transaction_count = 0

        with self.path.open("rb") as handle:
            snapshot_size = os.fstat(handle.fileno()).st_size
            snapshot_bytes = handle.read(snapshot_size)

        lines = snapshot_bytes.splitlines(keepends=True)

        for index, raw_line in enumerate(lines):
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError as exc:
                if not b"".join(lines[index + 1 :]).strip():
                    break
                raise RuntimeError(f"corrupt JSONL journal at line {index + 1}") from exc

            if not line.strip():
                continue

            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                if not b"".join(lines[index + 1 :]).strip():
                    break
                raise RuntimeError(f"corrupt JSONL journal at line {index + 1}") from exc

            _check_entry_versions(entry)

            transaction_count = max(
                transaction_count,
                int(entry["transaction"]),
            )
            for raw in entry["changes"]:
                change = self._journal_change(raw)
                self._apply_change(records, change)

        return records_to_state(records.values()), transaction_count

    def _refresh_from_journal(self) -> None:
        self._state, self._transaction_count = self._load_state_from_journal()

    def _snapshot_state(self) -> _State:
        state, _ = self._load_state_from_journal()
        return state

    def _append_transaction(
        self,
        changes: tuple[StateRecordChange, ...],
    ) -> None:
        if not changes:
            return

        transaction = self._transaction_count + 1
        entry = {
            "schema_version": _SCHEMA_VERSION,
            "codec_version": CODEC_VERSION,
            "transaction": transaction,
            "changes": [
                {
                    "operation": change.operation,
                    "collection": change.collection,
                    "key": change.key,
                    "position": change.position,
                    "payload": change.payload,
                }
                for change in changes
            ],
        }
        payload = (
            json.dumps(
                entry,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
            + "\n"
        )

        self._end_torn_tail()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

        self._transaction_count = transaction

    def _end_torn_tail(self) -> None:
        """Forgive what replay forgives before appending (#907): truncate a malformed
        last record (blank lines may follow it), else end a valid one with its newline.
        A valid record is never truncated; the fix is fsynced before the append.
        """
        with self.path.open("rb+") as handle:
            data = handle.read()
            offset, last = 0, None
            for raw_line in data.splitlines(keepends=True):     # the lines replay sees
                if raw_line.strip():
                    last = (offset, raw_line)
                offset += len(raw_line)
            if last is None or _parses(last[1]):
                if data and not data.endswith(b"\n"):
                    handle.write(b"\n")
            else:
                handle.truncate(last[0])
            handle.flush()
            os.fsync(handle.fileno())

    def boundary_protocol_snapshot(self):
        """Observe the latest committed journal, not the opening-time cache.

        Preserve this instance's working state and append index: a read must
        neither emit a JSONL transaction nor mutate writer cursor metadata.
        Refresh of the append-only journal completes before taking the
        detached in-memory protocol snapshot.
        """
        previous, previous_count = self._state, self._transaction_count
        try:
            self._refresh_from_journal()
            return super().boundary_protocol_snapshot()
        finally:
            self._state = previous
            self._transaction_count = previous_count

    @tracked_transaction_depth
    @contextmanager
    def transaction(self, *, owner_id: str | None = None) -> Iterator[MemoryUnitOfWork]:
        if owner_id is not None and not owner_id:
            raise ValueError("owner_id must not be empty")
        self._refresh_from_journal()
        before = self._state
        try:
            uow = MemoryUnitOfWork(fork_state(self._state), self)
            yield uow
            if not uow._closed:
                uow.commit()
            changes = changes_for_dirty_records(
                before,
                self._state,
                uow.dirty_records,
            )
            self._append_transaction(changes)
        except Exception:
            self._state = before
            raise

    def journal_transaction_count(self) -> int:
        self._refresh_from_journal()
        return self._transaction_count

    def job_state(self, job_id: str):
        self._refresh_from_journal()
        return super().job_state(job_id)

    def domain_delivery(self, mutation_id: str):
        self._fresh()
        return super().domain_delivery(mutation_id)

    def domain_deliveries(self):
        self._fresh()
        return super().domain_deliveries()

    def sink_delivery(self, delivery_id: str):
        self._refresh_from_journal()
        return super().sink_delivery(delivery_id)

    def sink_deliveries(self, *, job_id=None, sink_name=None):
        self._refresh_from_journal()
        return super().sink_deliveries(job_id=job_id, sink_name=sink_name)

    def sink_checkpoint(self, job_id: str, sink_name: str):
        self._refresh_from_journal()
        return super().sink_checkpoint(job_id, sink_name)

    def sink_checkpoints(self, *, job_id=None):
        self._refresh_from_journal()
        return super().sink_checkpoints(job_id=job_id)

    def business_effect(self, effect_id: str):
        self._refresh_from_journal()
        return super().business_effect(effect_id)

    def business_effects(self):
        self._refresh_from_journal()
        return super().business_effects()

    def posting_entry(self, entry_id: str):
        self._refresh_from_journal()
        return super().posting_entry(entry_id)

    def posting_entries(self):
        self._refresh_from_journal()
        return super().posting_entries()

    def job_states(self):
        self._refresh_from_journal()
        return super().job_states()

    def committed_tick(self, *, owner_id: str) -> int:
        self._refresh_from_journal()
        return super().committed_tick(owner_id=owner_id)

    def events(self):
        self._refresh_from_journal()
        return super().events()

    def count_events(self, *, owner_id: str) -> int:
        self._refresh_from_journal()
        return super().count_events(owner_id=owner_id)

    def entity(self, entity_type: str, entity_id: str):
        self._refresh_from_journal()
        return super().entity(entity_type, entity_id)

    def command(self, command_id: str):
        self._refresh_from_journal()
        return super().command(command_id)

    def missing_command_ids(self, command_ids):
        self._refresh_from_journal()
        return super().missing_command_ids(command_ids)

    def scheduled_work(self):
        self._refresh_from_journal()
        return super().scheduled_work()

    def due_scheduled_work(self, at):
        self._refresh_from_journal()
        return tuple(work for work in super().scheduled_work() if work.due_at <= at)

    def simulation_position(self, *, owner_id: str):
        self._refresh_from_journal()
        return super().simulation_position(owner_id=owner_id)

    def scenario_state(self, *, owner_id: str):
        self._refresh_from_journal()
        return super().scenario_state(owner_id=owner_id)

    def resource_definitions(self):
        self._refresh_from_journal()
        return super().resource_definitions()

    def resource_demands(self):
        self._refresh_from_journal()
        return super().resource_demands()

    def resource_reservations(self):
        self._refresh_from_journal()
        return super().resource_reservations()

    def resource_release_intents(self):
        self._refresh_from_journal()
        return super().resource_release_intents()

    def resource_occupancies(self):
        self._refresh_from_journal()
        return super().resource_occupancies()

    def preemptive_occupancies(self):
        self._refresh_from_journal()
        return super().preemptive_occupancies()

    def store_definitions(self):
        self._refresh_from_journal()
        return super().store_definitions()

    def store_items(self):
        self._refresh_from_journal()
        return super().store_items()

    def store_put_intents(self):
        self._refresh_from_journal()
        return super().store_put_intents()

    def store_get_requests(self):
        self._refresh_from_journal()
        return super().store_get_requests()

    def store_get_results(self):
        self._refresh_from_journal()
        return super().store_get_results()

    def container_definitions(self):
        self._refresh_from_journal()
        return super().container_definitions()

    def container_states(self):
        self._refresh_from_journal()
        return super().container_states()

    def container_operation_intents(self):
        self._refresh_from_journal()
        return super().container_operation_intents()

    def container_operation_results(self):
        self._refresh_from_journal()
        return super().container_operation_results()

    def preemptive_resource_definitions(self):
        self._refresh_from_journal()
        return super().preemptive_resource_definitions()

    def preemptive_resource_demands(self):
        self._refresh_from_journal()
        return super().preemptive_resource_demands()

    def preemptive_resource_reservations(self):
        self._refresh_from_journal()
        return super().preemptive_resource_reservations()

    def preemptive_resource_release_intents(self):
        self._refresh_from_journal()
        return super().preemptive_resource_release_intents()

    def resource_preemption_results(self):
        self._refresh_from_journal()
        return super().resource_preemption_results()
