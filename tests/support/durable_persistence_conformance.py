"""Reusable durability contract for process-durable Persistence adapters (#907).

``PersistenceConformanceSuite`` checks the contract through one live handle. These
tests close the handle and read the store back through a new one, so they check what
a restarted process sees: committed records, the absence of a crashed commit, retry
and identity rules, record order, owner isolation and the canonical export bytes.

A subclass provides:

- ``open_store()``: a new handle on the same durable location;
- ``crash_after_durable_write(store)``: a context manager under which the next
  commit of ``store`` dies after its durable write and before it is acknowledged.
"""
from __future__ import annotations

from abc import abstractmethod
from datetime import UTC, datetime, timedelta

import pytest

from sose.core.events import Command, DomainEvent
from sose.core.runtime import (
    DurableStoreItem,
    ScheduledWork,
    SimulationPosition,
    StoreDefinition,
    StoreGetRequest,
    StoreGetResult,
)
from sose.domain.entity import Entity
from sose.jobs.model import SimulationJobState
from sose.scenarios.model import ScenarioRuntimeState
from tests.support.persistence_adapters import SimulatedCrash
from tests.support.persistence_export_scenario import (
    build_run,
    canonical_reference,
    export_bytes,
)

NOW = datetime(2026, 1, 1, 8, tzinfo=UTC)
OWNER = "durable-conformance"


def _job(revision: int) -> SimulationJobState:
    return SimulationJobState(
        job_id="job-1", domain_name="demo", config_json="{}", config_revision=revision,
        status="ready", initialized=True, logical_time=NOW, next_tick=revision,
    )


def _entity(entity_id: str, state: str = "ready") -> Entity:
    return Entity(id=entity_id, entity_type="demo", state=state,
                  attributes={"nested": {"value": entity_id}}, version=1)


def _event(index: int) -> DomainEvent:
    return DomainEvent(
        event_id=f"event-{index}", name="demo.happened", entity_type="demo",
        entity_id="entity-1", occurred_at=NOW + timedelta(minutes=10 - index), tick=index,
        payload={"index": index}, owner_id=OWNER,
    )


def _scheduled(index: int) -> tuple[Command, ScheduledWork]:
    command = Command(command_id=f"command-{index}", name="run", entity_type="demo",
                      entity_id="entity-1", due_at=NOW + timedelta(hours=1),
                      payload={"index": index}, owner_id=OWNER)
    work = ScheduledWork(f"work-{index}", command.due_at, priority=100, sequence=index,
                         command_id=command.command_id, owner_id=OWNER)
    return command, work


def _position(hours: int, sequence: int) -> SimulationPosition:
    return SimulationPosition(logical_time=NOW + timedelta(hours=hours),
                              execution_sequence=sequence, committed_sequence=sequence,
                              logical_tick=sequence)


class DurablePersistenceConformanceSuite:
    """What a new process reads back from a process-durable adapter."""

    @abstractmethod
    def open_store(self):
        raise NotImplementedError

    @abstractmethod
    def crash_after_durable_write(self, store):
        raise NotImplementedError

    def close_store(self, store) -> None:
        close = getattr(store, "close", None)
        if callable(close):
            close()

    def reopen(self, store):
        self.close_store(store)
        return self.open_store()

    # Crash recovery (durable replay) ------------------------------------------------

    def test_committed_records_survive_close_and_reopen(self):
        store = self.open_store()
        command, work = _scheduled(1)
        with store.transaction() as uow:
            uow.save_job_state(_job(1))
            uow.save_entity(_entity("entity-1"))
            uow.append_event(_event(1))
            uow.save_command(command)
            uow.save_scheduled_work(work)
            uow.set_committed_tick(4, owner_id=OWNER)
        store = self.reopen(store)
        try:
            assert store.job_state("job-1") == _job(1)
            assert store.entity("demo", "entity-1") == _entity("entity-1")
            assert store.events() == (_event(1),)
            assert store.command(command.command_id) == command
            assert store.scheduled_work() == (work,)
            assert store.committed_tick(owner_id=OWNER) == 4
            with store.transaction() as uow:
                uow.save_job_state(_job(2))
                uow.delete_scheduled_work(work.work_id)
                uow.delete_command(command.command_id)
            store = self.reopen(store)
            assert store.job_state("job-1") == _job(2)
            assert store.scheduled_work() == ()
            assert store.command(command.command_id) is None
        finally:
            self.close_store(store)

    # Atomic commit ------------------------------------------------------------------

    def test_a_crash_after_the_durable_write_leaves_no_partial_transaction(self):
        store = self.open_store()
        with store.transaction() as uow:
            uow.save_job_state(_job(1))
            uow.save_entity(_entity("entity-0"))
        with pytest.raises(SimulatedCrash), self.crash_after_durable_write(store):
            with store.transaction() as uow:
                uow.save_job_state(_job(2))
                uow.save_entity(_entity("entity-1"))
                uow.save_entity(_entity("entity-0", state="changed"))
                uow.append_event(_event(1))
        store = self.reopen(store)
        try:
            assert store.job_state("job-1") == _job(1)
            assert store.entity("demo", "entity-0") == _entity("entity-0")
            assert store.entity("demo", "entity-1") is None
            assert store.events() == ()
            # The store stays writable: the next commit is durable.
            with store.transaction() as uow:
                uow.save_job_state(_job(3))
            assert store.job_state("job-1") == _job(3)
            store = self.reopen(store)
            assert store.job_state("job-1") == _job(3)
            assert store.entity("demo", "entity-1") is None
        finally:
            self.close_store(store)

    # Idempotent retry ---------------------------------------------------------------

    def test_a_retry_after_reopen_is_idempotent_or_refused(self):
        store = self.open_store()
        item = DurableStoreItem("consumed", "inbox", value=1, priority=100, sequence=1)
        request = StoreGetRequest("get-1", "inbox", NOW, sequence=2)
        result = StoreGetResult("get-1", "inbox", item, NOW, sequence=2)
        with store.transaction() as uow:
            uow.save_store_definition(StoreDefinition("inbox", capacity=2))
            uow.save_store_get_request(request)
            uow.save_store_get_result(result)
            uow.delete_store_get_request(request.request_id)
        store = self.reopen(store)
        try:
            with store.transaction() as uow:            # the identical retry is accepted
                uow.save_store_definition(StoreDefinition("inbox", capacity=2))
            with pytest.raises(ValueError, match="already exists"), store.transaction() as uow:
                uow.save_store_definition(StoreDefinition("inbox", capacity=3))
            with pytest.raises(ValueError, match="already completed"):
                with store.transaction() as uow:
                    uow.save_store_get_request(request)
            store = self.reopen(store)
            assert store.store_definitions() == (StoreDefinition("inbox", capacity=2),)
            assert store.store_get_requests() == ()
            assert store.store_get_results() == (result,)
        finally:
            self.close_store(store)

    # Ordering of events and schedules -------------------------------------------------

    def test_event_log_and_schedule_order_survive_reopen(self):
        store = self.open_store()
        pairs = [_scheduled(index) for index in (3, 1, 2)]
        with store.transaction() as uow:
            for index in (1, 2, 3):
                uow.append_event(_event(index))
            for command, work in pairs:
                uow.save_command(command)
                uow.save_scheduled_work(work)
        with store.transaction() as uow:
            for index in (4, 5):
                uow.append_event(_event(index))
        store = self.reopen(store)
        try:
            # The event log keeps append order, not time or identity order.
            assert [event.event_id for event in store.events()] == [
                f"event-{index}" for index in (1, 2, 3, 4, 5)]
            assert [work.work_id for work in store.scheduled_work()] == [
                "work-1", "work-2", "work-3"]
        finally:
            self.close_store(store)

    # Organization (owner) isolation -------------------------------------------------

    def test_owner_scoped_records_are_isolated_across_reopen(self):
        store = self.open_store()
        scenario = ScenarioRuntimeState()
        with store.transaction() as uow:
            uow.set_simulation_position(_position(1, 1), owner_id="organization-a")
            uow.set_simulation_position(_position(3, 3), owner_id="organization-b")
            uow.set_committed_tick(1, owner_id="organization-a")
            uow.set_committed_tick(3, owner_id="organization-b")
            uow.set_scenario_state(scenario, owner_id="organization-a")
        store = self.reopen(store)
        try:
            assert store.simulation_position(owner_id="organization-a") == _position(1, 1)
            assert store.simulation_position(owner_id="organization-b") == _position(3, 3)
            assert store.committed_tick(owner_id="organization-b") == 3
            assert store.scenario_state(owner_id="organization-a") == scenario
            assert store.scenario_state(owner_id="organization-b") is None
            with store.transaction() as uow:
                uow.set_simulation_position(_position(4, 4), owner_id="organization-b")
                uow.set_committed_tick(4, owner_id="organization-b")
            store = self.reopen(store)
            assert store.simulation_position(owner_id="organization-a") == _position(1, 1)
            assert store.committed_tick(owner_id="organization-a") == 1
            assert store.simulation_position(owner_id="organization-b") == _position(4, 4)
            assert store.committed_tick(owner_id="organization-b") == 4
            for read in (store.simulation_position, store.committed_tick,
                         store.scenario_state):
                with pytest.raises(TypeError):
                    read()                               # no unscoped, global reader
        finally:
            self.close_store(store)

    # Export byte identity -----------------------------------------------------------

    def test_canonical_export_is_byte_identical_after_reopen(self, tmp_path):
        store = self.open_store()
        build_run(store)
        store = self.reopen(store)
        try:
            exported = export_bytes(store, tmp_path / "adapter")
            expected = canonical_reference(tmp_path / "memory", namespace_of=store)
            assert sorted(exported) == sorted(expected)
            assert exported == expected
        finally:
            self.close_store(store)
