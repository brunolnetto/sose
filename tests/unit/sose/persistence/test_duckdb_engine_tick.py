"""#953: DuckDB and DuckLake drive ``Engine.advance_tick``.

The tick holds one write transaction and reads the due schedule
(``DurableScheduler.pending``) through a nested ``transaction()``. DuckDB refuses a
nested ``BEGIN`` and has no savepoints, so the adapter joins the open transaction
for that nested read scope. These tests pin the ticked results to a
MemoryPersistence run, and pin the joined scope to read-only.
"""
from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.durable import DurableScheduler
from sose.core.engine import Engine
from sose.core.events import DomainEvent
from sose.core.randomness import RandomSource
from sose.core.scheduler import Scheduler
from sose.domain.registry import DomainRegistry, EntityType
from sose.examples.mro.entities import WorkOrder
from sose.examples.mro.statecharts import WorkOrderChart
from sose.persistence.memory import MemoryPersistence
from tests.support import persistence_adapters as adapters

OWNER_ID = "duckdb-engine-tick-organization"
ORIGIN = datetime(2026, 1, 1, 8, tzinfo=UTC)
TICKS = 6


def _engine(store) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=ORIGIN, step=timedelta(hours=1), tick=0),
        random=RandomSource(root_seed=42),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType("work_order", WorkOrderChart))
    return context, Engine(context=context, registry=registry, persistence=store,
                           owner_id=OWNER_ID)


def _tick_run(store) -> dict:
    """Schedule a work-order lifecycle, run ``TICKS`` ticks, return what persisted."""
    context, engine = _engine(store)
    work_order = context.entities.create(WorkOrder, key=("tick", 1), state="planned")
    with store.transaction() as uow:
        uow.save_entity(work_order)
    scheduler = DurableScheduler(store, owner_id=OWNER_ID)
    for offset, name in ((1, "release"), (2, "start"), (3, "complete"), (4, "close")):
        scheduler.schedule(context.commands.create(
            name, target=work_order, due_at=ORIGIN + timedelta(hours=offset),
            key=("tick", work_order.id, name),
        ))
    for _ in range(TICKS):
        engine.advance_tick()
    return {
        "entity": store.entity("work_order", work_order.id),
        "events": store.events(),
        "scheduled_work": store.scheduled_work(),
        "position": store.simulation_position(owner_id=OWNER_ID),
        "committed_tick": store.committed_tick(owner_id=OWNER_ID),
        "clock": (context.clock.now, context.clock.tick),
    }


@pytest.mark.parametrize("spec", [adapters.DUCKDB.param(), adapters.DUCKLAKE.param()])
def test_ticks_on_duckdb_adapters_equal_a_memory_run(spec, tmp_path):
    expected = _tick_run(MemoryPersistence())
    assert expected["entity"].state == "closed"
    assert expected["scheduled_work"] == ()

    store = spec.open(tmp_path)()
    try:
        assert _tick_run(store) == expected
    finally:
        store.close()
    reopened = spec.open(tmp_path)()
    try:
        assert reopened.events() == expected["events"]
        assert reopened.simulation_position(owner_id=OWNER_ID) == expected["position"]
    finally:
        reopened.close()


def _event(event_id: str) -> DomainEvent:
    return DomainEvent(event_id=event_id, name="marker", entity_type="test",
                       entity_id="marker", occurred_at=ORIGIN, owner_id=OWNER_ID)


def test_a_nested_duckdb_scope_reads_the_state_the_outer_transaction_started_from(tmp_path):
    store = adapters.DUCKDB.open(tmp_path)()
    try:
        with store.transaction() as uow:
            uow.append_event(_event("committed"))
        with store.transaction(owner_id=OWNER_ID) as outer:
            outer.append_event(_event("outer"))
            with store.transaction(owner_id=OWNER_ID) as inner:
                # Like a nested MemoryPersistence transaction: committed state only.
                assert tuple(e.event_id for e in inner.events()) == ("committed",)
            assert store.transaction_depth == 1
        assert tuple(e.event_id for e in store.events()) == ("committed", "outer")
    finally:
        store.close()


def test_a_nested_duckdb_write_is_refused_and_the_outer_transaction_still_commits(tmp_path):
    store = adapters.DUCKDB.open(tmp_path)()
    try:
        with store.transaction(owner_id=OWNER_ID) as outer:
            outer.append_event(_event("outer"))
            with pytest.raises(RuntimeError, match="nested transaction"), \
                    store.transaction(owner_id=OWNER_ID) as inner:
                inner.append_event(_event("inner"))
        assert tuple(e.event_id for e in store.events()) == ("outer",)
        with pytest.raises(OSError, match="outer failure"), \
                store.transaction(owner_id=OWNER_ID) as outer:
            outer.append_event(_event("rolled-back"))
            with store.transaction(owner_id=OWNER_ID):
                pass
            raise OSError("outer failure")
        assert tuple(e.event_id for e in store.events()) == ("outer",)
        # The connection left the SQL transaction: a new top-level one opens.
        with store.transaction() as uow:
            uow.append_event(_event("after"))
        assert tuple(e.event_id for e in store.events()) == ("outer", "after")
    finally:
        store.close()


def test_a_transaction_from_another_thread_fails_loudly_instead_of_joining(tmp_path):
    """Only a scope nested in the same context joins; another thread gets BEGIN.

    The two threads share one DuckDB connection, so the refused BEGIN also
    aborts the first thread's transaction, as it did before #953: both sides fail
    loudly and nothing commits, rather than the second silently joining.
    """
    store = adapters.DUCKDB.open(tmp_path)()
    outcome: dict[str, object] = {}

    def other_thread() -> None:
        try:
            with store.transaction(owner_id=OWNER_ID) as uow:
                outcome["joined"] = True
                uow.append_event(_event("other-thread"))
        except Exception as error:
            outcome["error"] = error

    try:
        with pytest.raises(duckdb.TransactionException), \
                store.transaction(owner_id=OWNER_ID) as outer:
            outer.append_event(_event("outer"))
            worker = threading.Thread(target=other_thread)
            worker.start()
            worker.join(timeout=30)
            assert not worker.is_alive()
            assert store.transaction_depth == 1
        assert "joined" not in outcome
        assert isinstance(outcome["error"], duckdb.TransactionException)
        assert "within a transaction" in str(outcome["error"])
        assert store.events() == ()
        with store.transaction() as uow:
            uow.append_event(_event("after"))
        assert tuple(e.event_id for e in store.events()) == ("after",)
    finally:
        store.close()
