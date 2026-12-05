"""Engine probabilistic dispatch over a REAL hierarchical/parallel StateChart (#761).

The chart lives in ``tests.support.hierarchical_charts``. Each test persists the
entity first, then drives ``Engine.choose_transition`` /
``Engine.dispatch_probabilistic`` and reads the result back from persistence.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from statemachine.orderedset import OrderedSet

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.durable import DurableScheduler
from sose.core.engine import Engine
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.core.transition_authority import TransitionAuthority
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.probability import StateConfiguration
from tests.support.faults import FaultInjector, InjectedCrash
from tests.support.hierarchical_charts import (
    ACTIVE_IDLE,
    ACTIVE_RUNNING,
    SERVICING_OPEN,
    DeviceChart,
)

OWNER_ID = "probabilistic-statechart-contract"
NOW = datetime(2026, 1, 1, 8, tzinfo=UTC)
SEED = 761
SECRET = b"0123456789abcdef0123456789abcdef"

# Configuration each event reaches from the initial configuration (not overheated).
FROM_IDLE = {
    "start": ACTIVE_RUNNING,
    "poll": ACTIVE_IDLE,
    "fault": SERVICING_OPEN,
    "retire": ("retired",),
}


def build_runtime(
    persistence=None,
    *,
    seed: int = SEED,
    prepare: tuple[str, ...] = (),
    state=None,
    authority=None,
    **attributes,
):
    persistence = persistence if persistence is not None else MemoryPersistence()
    context = SimulationContext(
        clock=SimulationClock(now=NOW, step=timedelta(hours=1)),
        random=CounterRandomSource(seed),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    registry.register(EntityType("device", DeviceChart))
    device = context.entities.create(
        Entity, entity_type="device", key=("device", 1), state=state, attributes=attributes
    )
    chart = DeviceChart(model=device)  # activates the initial configuration
    for event in prepare:
        chart.send(event)
    with persistence.transaction() as uow:
        uow.save_entity(device)
    engine = Engine(
        context=context,
        registry=registry,
        persistence=persistence,
        owner_id=OWNER_ID,
        transition_authority=authority,
    )
    return persistence, context, engine, device


def stored(persistence, device) -> Entity:
    return persistence.entity("device", device.id)


def configuration(entity) -> tuple[str, ...]:
    # The chart stores a scalar id when one state is active, an OrderedSet otherwise.
    return StateConfiguration.from_values(entity.state).states


def transitions(persistence) -> list[tuple[str, str, str]]:
    return [
        (e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
        for e in persistence.events()
        if e.name == "entity.state_transition"
    ]


def scope_choosing(event: str, *, event_kwargs=None, **runtime) -> tuple[object, ...]:
    """The first ``("lane", i)`` scope whose seeded draw selects ``event``."""
    persistence, _, engine, device = build_runtime(**runtime)
    current = stored(persistence, device)
    for index in range(200):
        scope = ("lane", index)
        if engine.choose_transition(current, event_kwargs=event_kwargs, scope=scope).event == event:
            return scope
    raise AssertionError(f"no scope selects {event!r}")


# --- choice without mutation -------------------------------------------------


def test_choose_transition_reads_the_real_configuration_without_writing():
    persistence, _, engine, device = build_runtime()

    decision = engine.choose_transition(stored(persistence, device), scope=("lane", 0))

    assert decision.configuration.states == ACTIVE_IDLE
    assert decision.event in FROM_IDLE
    # start=2, poll=fault=retire=1 after the chart's enabled_events() filter.
    assert decision.probability == pytest.approx(0.4 if decision.event == "start" else 0.2)
    assert configuration(stored(persistence, device)) == ACTIVE_IDLE
    assert stored(persistence, device).version == 0
    assert persistence.events() == ()


# --- end-to-end dispatch -----------------------------------------------------


@pytest.mark.parametrize("lane", range(12))
def test_dispatch_probabilistic_persists_the_sampled_event_and_its_target(lane):
    persistence, context, engine, device = build_runtime()
    scope = ("lane", lane)

    decision = engine.dispatch_probabilistic(stored(persistence, device), scope=scope)

    after = stored(persistence, device)
    assert configuration(after) == FROM_IDLE[decision.event]
    if decision.event == "retire":
        assert after.state == "retired"  # a lone top-level leaf is stored as a str
    assert after.version == 1
    events = persistence.events()
    assert len(events) == 1
    assert events[0].payload["trigger"] == decision.event
    # The command identity is the documented deterministic key.
    assert events[0].causation_id == deterministic_id(
        "command",
        OWNER_ID,
        "probabilistic-transition",
        context.clock.tick,
        "device",
        device.id,
        *ACTIVE_IDLE,
        *scope,
        decision.event,
    )


def test_every_reachable_event_is_sampled_across_scopes():
    persistence, _, engine, device = build_runtime()
    current = stored(persistence, device)

    sampled = {engine.choose_transition(current, scope=("lane", i)).event for i in range(60)}

    assert sampled == set(FROM_IDLE)


def test_memory_persistence_round_trips_a_parallel_configuration():
    persistence, _, engine, device = build_runtime()
    scope = scope_choosing("fault")

    engine.dispatch_probabilistic(stored(persistence, device), scope=scope)

    after = stored(persistence, device)
    # entity.state is typed `str` but holds the chart's OrderedSet of active ids.
    assert isinstance(after.state, OrderedSet)
    assert configuration(after) == SERVICING_OPEN
    follow_up = engine.choose_transition(after, scope=("lane", "next"))
    assert follow_up.configuration.states == SERVICING_OPEN


def test_shared_parallel_event_is_one_dispatch_applied_in_every_region():
    persistence, _, engine, device = build_runtime(prepare=("fault",))
    scope = scope_choosing("finish", prepare=("fault",))
    before = stored(persistence, device)

    decision = engine.dispatch_probabilistic(before, scope=scope)

    assert decision.event == "finish"
    assert len(decision.edges) == 2
    assert decision.probability == pytest.approx(1 / 3)  # finish, repair_shell, retire
    # One sampled event: each region records its own transition, then the
    # automatic done.state transition leaves the parallel state.
    assert transitions(persistence) == [
        ("finish", "core_open", "core_done"),
        ("finish", "shell_open", "shell_done"),
        ("done.state.servicing", "servicing", "active"),
    ]
    after = stored(persistence, device)
    assert configuration(after) == ACTIVE_IDLE
    assert after.version == before.version + 3
    assert len({e.causation_id for e in persistence.events()}) == 1


def test_guard_kwargs_drive_eligibility_and_reach_the_executed_event():
    persistence, _, engine, device = build_runtime(prepare=("fault",))
    current = stored(persistence, device)

    without = {engine.choose_transition(current, scope=("lane", i)).event for i in range(60)}
    assert "repair_core" not in without

    kwargs = {"parts": True}
    scope = scope_choosing("repair_core", event_kwargs=kwargs, prepare=("fault",))
    engine.dispatch_probabilistic(current, event_kwargs=kwargs, scope=scope)

    assert transitions(persistence) == [("repair_core", "core_open", "core_done")]
    assert configuration(stored(persistence, device)) == (
        "core",
        "core_done",
        "servicing",
        "shell",
        "shell_open",
    )


def test_eventless_transition_runs_automatically_inside_the_sampled_dispatch():
    persistence, _, engine, device = build_runtime(overheated=True)
    scope = scope_choosing("start", overheated=True)

    engine.dispatch_probabilistic(stored(persistence, device), scope=scope)

    # The eventless microstep is recorded with the string "None" as trigger.
    assert transitions(persistence) == [
        ("start", "idle", "running"),
        ("None", "running", "idle"),
    ]
    assert configuration(stored(persistence, device)) == ACTIVE_IDLE


# --- randomness contract (CounterRandomSource) -------------------------------


def test_draw_is_keyed_by_entity_full_configuration_scope_and_tick():
    persistence, context, engine, device = build_runtime(prepare=("fault",))

    decision = engine.choose_transition(stored(persistence, device), scope=("lane",))

    assert decision.draw == CounterRandomSource(SEED).uniform(
        stream="transition",
        entity_id=("device", device.id, SERVICING_OPEN, ("lane",)),
        mechanism="statechart-transition",
        draw_index=context.clock.tick,
    )


def test_same_seed_replays_while_scope_seed_or_tick_change_the_draw():
    def draw(*, seed=SEED, scope=("lane",), tick=0):
        persistence, context, engine, device = build_runtime(seed=seed)
        context.clock.tick = tick
        return engine.choose_transition(stored(persistence, device), scope=scope).draw

    reference = draw()

    assert draw() == reference
    assert draw(scope=("other-lane",)) != reference
    assert draw(seed=SEED + 1) != reference
    assert draw(tick=1) != reference


def test_stored_configuration_order_does_not_change_the_decision():
    ordered = OrderedSet(SERVICING_OPEN)
    reversed_order = OrderedSet(reversed(SERVICING_OPEN))
    first = build_runtime(state=ordered)
    second = build_runtime(state=reversed_order)

    decisions = [
        engine.choose_transition(stored(persistence, device), scope=("lane",))
        for persistence, _, engine, device in (first, second)
    ]

    assert decisions[0] == decisions[1]


# --- failure, retry and replay ----------------------------------------------


def test_failed_dispatch_rolls_back_and_retry_commits_the_same_decision_once():
    persistence, context, engine, device = build_runtime()
    faults = FaultInjector()
    faults.arm("save-entity")
    engine._save_entity = faults.before("save-entity", engine._save_entity)
    current = stored(persistence, device)

    with pytest.raises(InjectedCrash):
        engine.dispatch_probabilistic(current, scope=("lane", 0))

    assert configuration(stored(persistence, device)) == ACTIVE_IDLE
    assert persistence.events() == ()
    assert context.pending_events == []

    retried = engine.dispatch_probabilistic(current, scope=("lane", 0))

    assert retried == engine.choose_transition(current, scope=("lane", 0))
    assert [t[0] for t in transitions(persistence)] == [retried.event]
    assert stored(persistence, device).version == 1


def test_replayed_command_is_ignored_once_its_event_is_no_longer_enabled():
    persistence, context, engine, device = build_runtime()
    scope = scope_choosing("fault")
    current = stored(persistence, device)
    engine.dispatch_probabilistic(current, scope=scope)
    command = context.commands.create(
        "fault",
        target=current,
        key=("probabilistic-transition", 0, "device", device.id, *ACTIVE_IDLE, *scope, "fault"),
    )

    engine.dispatch(command)

    assert transitions(persistence) == [("fault", "active", "servicing")]
    assert configuration(stored(persistence, device)) == SERVICING_OPEN


def test_scheduled_decision_is_consumed_exactly_once():
    persistence, context, engine, device = build_runtime()
    current = stored(persistence, device)
    decision = engine.choose_transition(current, scope=("lane", 0))
    command = context.commands.create(
        decision.event,
        target=current,
        due_at=NOW,
        key=("scheduled-decision", device.id, *decision.configuration.states, decision.event),
    )
    DurableScheduler(persistence, owner_id=OWNER_ID).schedule(command)
    item = DurableScheduler(persistence, owner_id=OWNER_ID).pending()[0]

    assert engine.dispatch_scheduled(item) is True
    assert engine.dispatch_scheduled(item) is False

    assert [t[0] for t in transitions(persistence)] == [decision.event]
    assert configuration(stored(persistence, device)) == FROM_IDLE[decision.event]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "#761 gap: Engine.dispatch does not record consumed command ids, so a "
        "replayed dispatch_probabilistic of a committed self transition (same "
        "tick, scope and configuration) executes it again"
    ),
)
def test_replaying_a_committed_self_transition_does_not_duplicate_it():
    persistence, _, engine, device = build_runtime()
    scope = scope_choosing("poll")

    engine.dispatch_probabilistic(stored(persistence, device), scope=scope)
    engine.dispatch_probabilistic(stored(persistence, device), scope=scope)

    assert transitions(persistence) == [("poll", "idle", "idle")]


# --- persistence and attestation gaps ----------------------------------------


@pytest.mark.xfail(
    strict=True,
    raises=TypeError,
    reason=(
        "#761 gap: the durable codec cannot encode the OrderedSet that "
        "python-statemachine writes to entity.state for compound/parallel charts"
    ),
)
def test_sqlite_persists_a_hierarchical_configuration(tmp_path):
    # A plain set is encodable, so seeding works; the chart writes an OrderedSet back.
    with SQLiteIncrementalPersistence(tmp_path / "contract.sqlite") as persistence:
        persistence, _, engine, device = build_runtime(
            persistence, state=set(ACTIVE_IDLE)
        )
        engine.dispatch_probabilistic(stored(persistence, device), scope=("lane", 0))

        assert configuration(stored(persistence, device)) != ACTIVE_IDLE


@pytest.mark.xfail(
    strict=True,
    raises=TypeError,
    reason=(
        "#761 gap: transition attestation hashes entity.state and fails on the "
        "OrderedSet of a compound/parallel configuration"
    ),
)
def test_attested_dispatch_of_a_hierarchical_transition():
    authority = TransitionAuthority(issuer_id="engine:trusted", key_id="source:v1", secret=SECRET)
    persistence, _, engine, device = build_runtime(authority=authority)
    scope = scope_choosing("fault")

    engine.dispatch_probabilistic(stored(persistence, device), scope=scope)

    assert configuration(stored(persistence, device)) == SERVICING_OPEN
