"""#991: an Engine stopped, reopened and continued equals an uninterrupted run, per adapter.

One scenario runs on every persistence adapter the shared conformance suites can open
offline (``tests/support/persistence_adapters.py``): memory, sqlite,
sqlite_incremental, jsonl, duckdb, ducklake (when its extension is installed) and
postgres (when the pytest plugin finds or starts a server).

Two work orders each get four durable scheduled commands, staggered over five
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
ORDERS = 2
TICKS = 6               # the last command is due at ORIGIN + 5h
STOP_AT = ORIGIN + timedelta(hours=3)
STOP_TICK = 3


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
            due_at = ORIGIN + timedelta(hours=1 + index + offset)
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


def _param(spec):
    """DuckLake opens a catalog per handle and costs ~30 s a test on a loaded host, so it
    is also ``slow``; the ``ducklake conformance`` CI job runs it without a marker filter."""
    param = spec.param()
    if spec.needs_ducklake:
        param = pytest.param(*param.values, id=param.id, marks=(*param.marks, pytest.mark.slow))
    return param


ALL_PARAMS = [_param(spec) for spec in adapters.ALL]
DURABLE_PARAMS = [_param(spec) for spec in adapters.DURABLE]


def _location(tmp_path, name):
    location = tmp_path / name
    location.mkdir()
    return location


def _in_process(opener, *actions):
    """Open one handle (one process), run ``actions`` on it, close it; return the
    durable truth that handle saw last."""
    store = opener()
    try:
        for action in actions:
            action(store)
        return _truth(store)
    finally:
        adapters.close(store)


def _restart_equivalence(spec, tmp_path, expected, *, run_all, run_to_stop, resume):
    continuous = spec.open(_location(tmp_path, "continuous"))
    assert _in_process(continuous, _seed, run_all) == expected

    restarted = spec.open(_location(tmp_path, "restarted"))
    stopped = _in_process(restarted, _seed, run_to_stop)
    assert stopped["position"] is not None, "the stop must come after committed progress"
    assert stopped["scheduled_work"], "the restart must have pending scheduled work"

    store = restarted()         # a new process on the same location
    try:
        assert _truth(store) == stopped
        resume(store)
        assert _truth(store) == expected
    finally:
        adapters.close(store)


@pytest.mark.parametrize("spec", ALL_PARAMS)
def test_backend_restart_with_pending_work_equals_an_uninterrupted_run(
        spec, tmp_path, memory_backend_truth):
    _restart_equivalence(
        spec, tmp_path, memory_backend_truth,
        run_all=lambda store: _backend_run(store, until=END),
        run_to_stop=lambda store: _backend_run(store, until=STOP_AT),
        resume=lambda store: _backend_continue(store, until=END),
    )


@pytest.mark.parametrize("spec", ALL_PARAMS)
def test_tick_restart_with_pending_work_equals_an_uninterrupted_run(
        spec, tmp_path, memory_tick_truth):
    _restart_equivalence(
        spec, tmp_path, memory_tick_truth,
        run_all=lambda store: _tick(store, TICKS),
        run_to_stop=lambda store: _tick(store, STOP_TICK),
        resume=_tick_continue,
    )


@pytest.mark.parametrize("spec", DURABLE_PARAMS)
def test_crash_before_commit_mid_tick_recovers_to_an_uninterrupted_run(
        spec, tmp_path, memory_tick_truth):
    opener = spec.open(_location(tmp_path, "crashed"))
    committed = _in_process(opener, _seed, lambda store: _tick(store, STOP_TICK))
    tick_end = committed["position"].logical_time + STEP
    assert any(work.due_at <= tick_end for work in committed["scheduled_work"])

    store = opener()
    try:
        _context, engine = _runtime(store, now=committed["position"].logical_time,
                                    tick=STOP_TICK)
        dispatched = []
        dispatch = engine._dispatch_scheduled_in_uow

        def counting(item, uow):
            executed = dispatch(item, uow)
            if executed:
                dispatched.append(item.work.work_id)
            return executed

        engine._dispatch_scheduled_in_uow = counting
        with adapters.crash_after_durable_write(spec, store), \
                pytest.raises(adapters.SimulatedCrash):
            engine.advance_tick()       # due work at this tick: the crash loses it
        # The crash hit the tick's own write, after it applied due work: an empty
        # commit earlier in the tick would have crashed with nothing dispatched.
        assert dispatched
    finally:
        try:
            adapters.close(store)
        except Exception:       # a dead process does not close cleanly
            pass

    store = opener()
    try:
        assert _truth(store) == committed
        _tick_continue(store)
        assert _truth(store) == memory_tick_truth
    finally:
        adapters.close(store)
