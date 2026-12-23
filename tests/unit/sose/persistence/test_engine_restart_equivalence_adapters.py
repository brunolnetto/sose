"""#991: an Engine stopped, reopened and continued equals an uninterrupted run, per adapter.

One scenario runs on every persistence adapter the shared conformance suites can open
offline (``tests/support/persistence_adapters.py``): memory, sqlite,
sqlite_incremental, jsonl, duckdb, ducklake (when its extension is installed) and
postgres (when the pytest plugin finds or starts a server).

Three work orders each get four durable scheduled commands, staggered over nine
hours. A run stops after part of that work has committed, with work still pending,
closes the store, and opens a new handle on the same location. A new context, engine
and backend start at the persisted ``simulation_position``, the public restart path of
``docs/getting-started/first-domain.md`` step 8, and run to completion. The durable
truth (entities, events, pending scheduled work, simulation position) must equal an
uninterrupted run on the same adapter and on ``MemoryPersistence``.

- ``test_backend_restart_*``: SimPy backend, ``rebuild_backend`` at the persisted position;
- ``test_tick_restart_*``: ``Engine.advance_tick``, restarted at the persisted tick;
- ``test_crash_before_commit_*``: the process dies after the adapter's durable write
  and before its commit (``crash_after_durable_write``); the reopened store holds the
  last committed tick and the continued run still equals an uninterrupted one.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.durable import DurableScheduler
from sose.core.engine import Engine
from sose.core.randomness import RandomSource
from sose.core.scheduler import Scheduler
from sose.domain.registry import DomainRegistry, EntityType
from sose.examples.mro.entities import WorkOrder
from sose.examples.mro.statecharts import WorkOrderChart
from sose.persistence.memory import MemoryPersistence
from tests.support import persistence_adapters as adapters

OWNER_ID = "restart-equivalence-organization"
ORIGIN = datetime(2026, 1, 1, 8, tzinfo=UTC)
STEP = timedelta(hours=1)
LIFECYCLE = ("release", "start", "complete", "close")
ORDERS = 3
TICKS = 10              # the last command is due at ORIGIN + 9h
STOP_AT = ORIGIN + timedelta(hours=4)
STOP_TICK = 4


def _runtime(store, *, now=ORIGIN, tick=0) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=STEP, tick=tick),
        random=RandomSource(root_seed=42),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType("work_order", WorkOrderChart))
    return context, Engine(context=context, registry=registry, persistence=store,
                           owner_id=OWNER_ID)


def _seed(store) -> None:
    """Persist the work orders and their durable scheduled lifecycle commands."""
    context, _engine = _runtime(store)
    scheduler = DurableScheduler(store, owner_id=OWNER_ID)
    for index in range(ORDERS):
        order = context.entities.create(WorkOrder, key=("restart", index), state="planned")
        with store.transaction() as uow:
            uow.save_entity(order)
        for offset, name in enumerate(LIFECYCLE):
            due_at = ORIGIN + timedelta(hours=1 + index + 2 * offset)
            scheduler.schedule(context.commands.create(
                name, target=order, due_at=due_at, key=("restart", order.id, name),
            ))


def _truth(store) -> dict:
    return {
        "entities": tuple(sorted(store.entities(), key=lambda e: (e.entity_type, e.id))),
        "events": store.events(),
        "scheduled_work": store.scheduled_work(),
        "position": store.simulation_position(owner_id=OWNER_ID),
    }


def _restart_point(store) -> tuple[datetime, int]:
    position = store.simulation_position(owner_id=OWNER_ID)
    assert position is not None, "the stop must come after committed progress"
    return position.logical_time, position.logical_tick


# -- SimPy backend, rebuilt at the persisted position --------------------------------

def _backend_run(store, *, until) -> None:
    _context, engine = _runtime(store)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)
    backend.run_until(until)


def _backend_continue(store, *, until) -> None:
    restart_at, restart_tick = _restart_point(store)
    _context, engine = _runtime(store, now=restart_at, tick=restart_tick)
    backend = SimPyBackend(origin=restart_at)
    engine.rebuild_backend(backend)
    backend.run_until(until)


END = ORIGIN + timedelta(hours=TICKS)


def _memory_backend_truth() -> dict:
    store = MemoryPersistence()
    _seed(store)
    _backend_run(store, until=END)
    return _truth(store)


# -- Engine.advance_tick, restarted at the persisted tick ----------------------------

def _tick(store, ticks: int, *, now=ORIGIN, tick=0) -> None:
    _context, engine = _runtime(store, now=now, tick=tick)
    for _ in range(ticks):
        engine.advance_tick()


def _tick_continue(store) -> None:
    restart_at, restart_tick = _restart_point(store)
    _tick(store, TICKS - restart_tick, now=restart_at, tick=restart_tick)


def _memory_tick_truth() -> dict:
    store = MemoryPersistence()
    _seed(store)
    _tick(store, TICKS)
    return _truth(store)


@pytest.fixture(scope="module")
def memory_backend_truth() -> dict:
    truth = _memory_backend_truth()
    assert {e.state for e in truth["entities"]} == {"closed"}
    assert truth["scheduled_work"] == ()
    return truth


@pytest.fixture(scope="module")
def memory_tick_truth() -> dict:
    truth = _memory_tick_truth()
    assert {e.state for e in truth["entities"]} == {"closed"}
    assert truth["scheduled_work"] == ()
    return truth


ALL_PARAMS = [spec.param() for spec in adapters.ALL]
DURABLE_PARAMS = [spec.param() for spec in adapters.DURABLE]


def _location(tmp_path, name):
    location = tmp_path / name
    location.mkdir()
    return location


def _run_closed(opener, action) -> None:
    store = opener()
    try:
        action(store)
    finally:
        adapters.close(store)


def _read_truth(opener) -> dict:
    store = opener()
    try:
        return _truth(store)
    finally:
        adapters.close(store)


@pytest.mark.parametrize("spec", ALL_PARAMS)
def test_backend_restart_with_pending_work_equals_an_uninterrupted_run(
        spec, tmp_path, memory_backend_truth):
    continuous = spec.open(_location(tmp_path, "continuous"))
    _run_closed(continuous, _seed)
    _run_closed(continuous, lambda store: _backend_run(store, until=END))
    assert _read_truth(continuous) == memory_backend_truth

    restarted = spec.open(_location(tmp_path, "restarted"))
    _run_closed(restarted, _seed)
    _run_closed(restarted, lambda store: _backend_run(store, until=STOP_AT))
    stopped = _read_truth(restarted)
    assert stopped["position"] is not None
    assert stopped["scheduled_work"], "the restart must have pending scheduled work"
    _run_closed(restarted, lambda store: _backend_continue(store, until=END))
    assert _read_truth(restarted) == memory_backend_truth


@pytest.mark.parametrize("spec", ALL_PARAMS)
def test_tick_restart_with_pending_work_equals_an_uninterrupted_run(
        spec, tmp_path, memory_tick_truth):
    continuous = spec.open(_location(tmp_path, "continuous"))
    _run_closed(continuous, _seed)
    _run_closed(continuous, lambda store: _tick(store, TICKS))
    assert _read_truth(continuous) == memory_tick_truth

    restarted = spec.open(_location(tmp_path, "restarted"))
    _run_closed(restarted, _seed)
    _run_closed(restarted, lambda store: _tick(store, STOP_TICK))
    stopped = _read_truth(restarted)
    assert stopped["position"].logical_tick == STOP_TICK
    assert stopped["scheduled_work"], "the restart must have pending scheduled work"
    _run_closed(restarted, _tick_continue)
    assert _read_truth(restarted) == memory_tick_truth


@pytest.mark.parametrize("spec", DURABLE_PARAMS)
def test_crash_before_commit_mid_tick_recovers_to_an_uninterrupted_run(
        spec, tmp_path, memory_tick_truth):
    opener = spec.open(_location(tmp_path, "crashed"))
    _run_closed(opener, _seed)
    _run_closed(opener, lambda store: _tick(store, STOP_TICK))
    committed = _read_truth(opener)

    store = opener()
    try:
        _context, engine = _runtime(store, now=committed["position"].logical_time,
                                    tick=STOP_TICK)
        with adapters.crash_after_durable_write(spec, store), \
                pytest.raises(adapters.SimulatedCrash):
            engine.advance_tick()       # due work at this tick: the crash loses it
    finally:
        try:
            adapters.close(store)
        except Exception:       # a dead process does not close cleanly
            pass

    assert _read_truth(opener) == committed
    _run_closed(opener, _tick_continue)
    assert _read_truth(opener) == memory_tick_truth
