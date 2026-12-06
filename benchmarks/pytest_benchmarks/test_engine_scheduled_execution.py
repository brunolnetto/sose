"""Benchmarks for dispatch payloads, durable scheduling and backend-driven execution.

Complements ``test_engine_dispatch.py``, ``test_engine_ticks.py``,
``test_durable_scheduler.py`` and ``test_temporal_backend.py`` (#720):

- direct ``Engine.dispatch()`` as the entity attributes or the command payload grow;
- ``Engine.dispatch_scheduled()`` executing live durable work behind a pending backlog;
- ``DurableScheduler.schedule()`` behind a pending backlog, with and without an
  attached backend mirror;
- end-to-end ``SimPyBackend.run_until()`` draining engine work restored by
  ``Engine.rebuild_backend()``. Seeding and the rebuild run in ``pedantic(setup=...)``
  and are excluded from timing.

Every case uses the in-memory adapter so dispatch and scheduler cost is not mixed with
durable I/O (persistence adapters are compared in the persistence benchmarks).
"""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
from statemachine import State, StateChart

from sose.backends.simpy import SimPyBackend
from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.durable import DurableScheduledItem
from sose.core.engine import Engine
from sose.core.events import Command
from sose.core.randomness import RandomSource
from sose.core.runtime import ScheduledWork
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType
from sose.persistence.memory import MemoryPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
ROUNDS = 1 if QUICK else 5
PAYLOAD_SIZES = [0, 100] if QUICK else [0, 10, 100, 1_000]
BACKLOG_SIZES = [10, 100] if QUICK else [100, 1_000, 10_000]
RUN_SIZES = [10, 100] if QUICK else [100, 1_000, 5_000]
ORIGIN = datetime(2026, 1, 1, tzinfo=UTC)
STEP = timedelta(minutes=1)
FAR_FUTURE = ORIGIN + timedelta(days=30)
OWNER_ID = "benchmark-engine-scheduled"
ADAPTER = "memory"
TEMPORAL_BACKEND = "simpy"


class ToggleChart(StateChart):
    idle = State(initial=True)
    busy = State()

    flip = idle.to(busy) | busy.to(idle)


def _payload(size: int) -> dict[str, int]:
    return {f"field_{index:05d}": index for index in range(size)}


def _expected_state(transitions: int) -> str:
    return "busy" if transitions % 2 else "idle"


def _build_engine(entity_count: int, *, attributes_size: int = 0):
    persistence = MemoryPersistence()
    context = SimulationContext(
        clock=SimulationClock(now=ORIGIN, step=STEP),
        random=RandomSource(root_seed=1701),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType("benchmark", ToggleChart))
    entities = [
        Entity(
            id=f"entity-{index:07d}",
            entity_type="benchmark",
            state="idle",
            attributes={"ordinal": index, **_payload(attributes_size)},
        )
        for index in range(entity_count)
    ]
    with persistence.transaction(owner_id=OWNER_ID) as uow:
        for entity in entities:
            uow.save_entity(entity)
    engine = Engine(
        context=context,
        registry=registry,
        persistence=persistence,
        owner_id=OWNER_ID,
    )
    return persistence, context, engine, entities


def _work_item(prefix: str, index: int, entity_id: str, due_at: datetime, sequence: int):
    command = Command(
        command_id=f"{prefix}-command-{index:07d}",
        name="flip",
        entity_type="benchmark",
        entity_id=entity_id,
        due_at=due_at,
        owner_id=OWNER_ID,
    )
    work = ScheduledWork(
        work_id=f"{prefix}-work-{index:07d}",
        due_at=due_at,
        priority=100,
        sequence=sequence,
        command_id=command.command_id,
        owner_id=OWNER_ID,
    )
    return DurableScheduledItem(work=work, command=command)


def _seed_items(persistence: MemoryPersistence, items) -> None:
    with persistence.transaction(owner_id=OWNER_ID) as uow:
        for item in items:
            uow.save_command(item.command)
            uow.save_scheduled_work(item.work)


def _future_backlog(size: int, *, first_sequence: int):
    """Pending work that is never due during the benchmark."""

    return [
        _work_item("backlog", index, f"entity-{index:07d}", FAR_FUTURE, first_sequence + index)
        for index in range(size)
    ]


@pytest.mark.parametrize("payload_size", PAYLOAD_SIZES)
@pytest.mark.parametrize("payload_kind", ["entity_attributes", "command_payload"])
def test_engine_dispatch_payload_scaling(benchmark, payload_kind, payload_size):
    attributes_size = payload_size if payload_kind == "entity_attributes" else 0
    command_payload = _payload(payload_size) if payload_kind == "command_payload" else {}
    persistence, context, engine, entities = _build_engine(
        1, attributes_size=attributes_size
    )
    target = entities[0]
    commands = [
        context.commands.create(
            "flip",
            target=target,
            payload=command_payload,
            key=("dispatch-payload-benchmark", payload_kind, index),
        )
        for index in range(ROUNDS)
    ]
    cursor = 0

    def dispatch_next():
        nonlocal cursor
        engine.dispatch(commands[cursor])
        cursor += 1

    benchmark.pedantic(dispatch_next, rounds=ROUNDS, iterations=1)

    assert cursor >= 1
    stored = persistence.entity("benchmark", target.id)
    assert stored is not None
    assert stored.state == _expected_state(cursor)
    assert len(stored.attributes) == 1 + attributes_size
    assert len(persistence.events()) == cursor

    benchmark.extra_info["persistence_adapter"] = ADAPTER
    benchmark.extra_info["payload_kind"] = payload_kind
    benchmark.extra_info["payload_fields"] = payload_size
    benchmark.extra_info["total_entities"] = 1
    benchmark.extra_info["dispatches"] = cursor


@pytest.mark.parametrize("backlog", BACKLOG_SIZES)
def test_engine_dispatch_scheduled_backlog_scaling(benchmark, backlog):
    """Execute one live durable item while ``backlog`` future items stay pending."""

    persistence, _, engine, _ = _build_engine(max(backlog, ROUNDS))
    live = [
        _work_item("live", index, f"entity-{index:07d}", ORIGIN + STEP * (index + 1), index + 1)
        for index in range(ROUNDS)
    ]
    _seed_items(persistence, [*live, *_future_backlog(backlog, first_sequence=ROUNDS + 1)])
    cursor = 0
    results = []

    def dispatch_next():
        nonlocal cursor
        results.append(engine.dispatch_scheduled(live[cursor]))
        cursor += 1

    benchmark.pedantic(dispatch_next, rounds=ROUNDS, iterations=1)

    assert cursor >= 1
    assert results == [True] * cursor
    assert len(persistence.scheduled_work()) == backlog + ROUNDS - cursor
    assert len(persistence.events()) == cursor
    position = persistence.simulation_position(owner_id=OWNER_ID)
    assert position is not None
    assert position.execution_sequence == cursor
    for item in live[:cursor]:
        stored = persistence.entity("benchmark", item.command.entity_id)
        assert stored is not None
        assert stored.state == "busy"

    benchmark.extra_info["persistence_adapter"] = ADAPTER
    benchmark.extra_info["pending_backlog"] = backlog
    benchmark.extra_info["scheduled_dispatches"] = cursor


@pytest.mark.parametrize("backlog", BACKLOG_SIZES)
@pytest.mark.parametrize("backend_attached", [False, True], ids=["detached", "attached"])
def test_durable_scheduler_schedule_backlog_scaling(benchmark, backlog, backend_attached):
    """Persist one new command (and mirror it when a backend is attached)."""

    persistence, _, engine, _ = _build_engine(0)
    _seed_items(persistence, _future_backlog(backlog, first_sequence=1))
    backend = None
    if backend_attached:
        backend = SimPyBackend(origin=ORIGIN)
        assert engine.rebuild_backend(backend) == backlog
    commands = [
        Command(
            command_id=f"new-command-{index:07d}",
            name="flip",
            entity_type="benchmark",
            entity_id=f"entity-{index:07d}",
            due_at=FAR_FUTURE + STEP,
            owner_id=OWNER_ID,
        )
        for index in range(ROUNDS)
    ]
    cursor = 0
    scheduled = []

    def schedule_next():
        nonlocal cursor
        scheduled.append(engine.scheduler.schedule(commands[cursor]))
        cursor += 1

    benchmark.pedantic(schedule_next, rounds=ROUNDS, iterations=1)

    assert cursor >= 1
    assert [work.sequence for work in scheduled] == list(
        range(backlog + 1, backlog + cursor + 1)
    )
    assert len(persistence.scheduled_work()) == backlog + cursor
    if backend is not None:
        assert len(backend._scheduled) == backlog + cursor

    benchmark.extra_info["persistence_adapter"] = ADAPTER
    benchmark.extra_info["temporal_backend"] = TEMPORAL_BACKEND if backend_attached else None
    benchmark.extra_info["pending_backlog"] = backlog
    benchmark.extra_info["schedule_operations"] = cursor


@pytest.mark.parametrize("size", RUN_SIZES)
@pytest.mark.parametrize("distribution", ["same_timestamp", "spread"])
def test_engine_backend_run_until_end_to_end(benchmark, size, distribution):
    """Drain ``size`` restored durable commands through the live backend."""

    def due_at(index: int) -> datetime:
        if distribution == "same_timestamp":
            return ORIGIN + STEP
        return ORIGIN + timedelta(seconds=index + 1)

    horizon = due_at(size - 1)
    runs = []

    def setup():
        persistence, _, engine, entities = _build_engine(size)
        _seed_items(
            persistence,
            [
                _work_item("run", index, entity.id, due_at(index), index + 1)
                for index, entity in enumerate(entities)
            ],
        )
        backend = SimPyBackend(origin=ORIGIN)
        assert engine.rebuild_backend(backend) == size
        runs.append({"persistence": persistence, "processed": None})
        return (backend,), {}

    def drain(backend):
        runs[-1]["processed"] = backend.run_until(horizon)

    benchmark.pedantic(drain, setup=setup, rounds=ROUNDS, iterations=1)

    assert runs
    for run in runs:
        persistence = run["persistence"]
        assert run["processed"] == size
        assert persistence.scheduled_work() == ()
        events = persistence.events()
        assert [event.entity_id for event in events] == [
            f"entity-{index:07d}" for index in range(size)
        ]
        assert all(
            persistence.entity("benchmark", event.entity_id).state == "busy"
            for event in events
        )
        position = persistence.simulation_position(owner_id=OWNER_ID)
        assert position is not None
        assert position.execution_sequence == size

    benchmark.extra_info["persistence_adapter"] = ADAPTER
    benchmark.extra_info["temporal_backend"] = TEMPORAL_BACKEND
    benchmark.extra_info["scheduled_commands"] = size
    benchmark.extra_info["distinct_entities"] = size
    benchmark.extra_info["distinct_timestamps"] = 1 if distribution == "same_timestamp" else size
    benchmark.extra_info["rounds_measured"] = len(runs)
