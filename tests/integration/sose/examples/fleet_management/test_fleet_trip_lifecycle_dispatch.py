"""Trip lifecycle (#766) dispatched through the real Engine on every OLTP adapter.

The population is persisted first (#771, #763), an assignment is put in force through
``assignment_lifecycle`` (#764), and every trip is planned, started and advanced only
through ``trip_lifecycle``. Runs on memory, SQLite incremental and (with
``SOSE_TEST_POSTGRES_DSN``) PostgreSQL, including a restart on a reopened store.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.core.clock import SimulationClock
from sose.core.consumed import CONSUMED_EVENT
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.examples.fleet_management.assignment import FleetAssignmentError
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    create_assignment,
    end_assignment,
)
from sose.examples.fleet_management.entities import build_registry, validate_entity
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.statecharts import TRIP_OPEN_STATES
from sose.examples.fleet_management.trip import (
    TRIP_TYPE,
    FleetTripError,
    as_trip,
    trip_at,
    trips,
    validate_trip,
)
from sose.examples.fleet_management.trip_lifecycle import (
    advance_trip,
    cancel_trip,
    plan_trip,
    start_trip,
)
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import FaultInjector, InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "fleet-trip-lifecycle"
SEED = 778
HOUR = timedelta(hours=1)
TRIPS = 10   # with this seed the script sees completed, resumed, aborted and cancelled trips


class Store:
    """Opens (and reopens, for a restart) one durable store."""

    def __init__(self, kind: str, tmp_path) -> None:
        self.kind, self.path = kind, tmp_path / "fleet.sqlite"
        self.namespace = f"fleet_{uuid4().hex[:12]}"
        self.memory = MemoryPersistence() if kind == "memory" else None
        self.opened: list = []

    def open(self):
        if self.memory is not None:
            return self.memory
        if self.kind == "sqlite":
            from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

            persistence = SQLiteIncrementalPersistence(self.path)
        else:
            from sose.persistence.postgres import PostgresPersistence

            persistence = PostgresPersistence(DSN, namespace=self.namespace)
        self.opened.append(persistence)
        return persistence

    def close(self, persistence) -> None:
        close = getattr(persistence, "close", None)
        if close is not None and persistence is not self.memory:
            close()


@pytest.fixture(params=[
    pytest.param("memory", id="memory"),
    pytest.param("sqlite", id="sqlite"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def store(request, tmp_path):
    opener = Store(request.param, tmp_path)
    try:
        yield opener
    finally:
        for persistence in opener.opened:
            opener.close(persistence)


class Run:
    """One engine over ``persistence``; ``tick`` and ``now`` resume a stopped run."""

    def __init__(self, persistence, *, populate: bool = True, tick: int = 0) -> None:
        config, population = fixture_population(SEED, tenants=1, vehicles_per_fleet=2)
        if populate:
            persist_population(persistence, population, config.start_at)
        self.store = persistence
        self.start = config.start_at
        self.clock = SimulationClock(now=config.start_at + tick * HOUR, step=HOUR, tick=tick)
        context = SimulationContext(clock=self.clock, random=CounterRandomSource(config.seed),
                                    scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=persistence, owner_id=OWNER)
        tenant = population.tenants[0]
        self.tenant = tenant.tenant.entity_id
        self.vehicle_id = tenant.vehicles[0].entity_id
        self.driver_id = tenant.drivers[0].entity_id

    def assignment(self):
        created = create_assignment(self.engine, tenant=self.tenant, ordinal=0,
                                    vehicle_id=self.vehicle_id, driver_id=self.driver_id,
                                    valid_from=self.start)
        return activate_assignment(self.engine, created)

    def trips(self, ordinals: range) -> None:
        """Plan, start and advance each trip to its end, one hour per step; the trip
        after each fifth one is planned and cancelled instead."""
        assignment = self.assignment()
        for ordinal in ordinals:
            trip = plan_trip(self.engine, assignment, ordinal=ordinal, origin=f"O{ordinal}",
                             destination=f"D{ordinal}")
            if ordinal % 5 == 4:
                cancel_trip(self.engine, trip)
                continue
            trip = start_trip(self.engine, trip)
            while trip.state in TRIP_OPEN_STATES:
                self.clock.advance()
                trip = advance_trip(self.engine, trip)
            self.clock.advance()

    def vehicle(self):
        return self.store.entity("fleet_vehicle", self.vehicle_id)


def _history(persistence) -> tuple[list, list]:
    events = [(e.event_id, e.name, e.entity_type, e.entity_id, e.occurred_at, e.tick,
               dict(e.payload), e.causation_id, e.correlation_id) for e in persistence.events()]
    entities = sorted((e.entity_type, e.id, e.state, e.version, e.attributes)
                      for e in persistence.entities()
                      if e.entity_type in {TRIP_TYPE, "fleet_vehicle", "fleet_assignment"})
    return events, entities


def _trip_transitions(persistence):
    return [e for e in persistence.events()
            if e.name == "entity.state_transition" and e.entity_type == TRIP_TYPE]


def test_trips_are_persisted_with_causal_order_and_event_time(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    run.trips(range(TRIPS))

    recorded = trips(persistence, run.tenant, vehicle_id=run.vehicle_id)
    assert len(recorded) == TRIPS
    assert {t.state for t in recorded} == {"completed", "aborted", "cancelled"}
    assert any(t.state == "completed" and t.interruptions for t in recorded)
    for trip in recorded:
        validate_trip(trip)
        if trip.state == "cancelled":
            assert trip.interval is None and trip.version == 1
            continue
        events = _trip_transitions(persistence)
        mine = [e for e in events if e.entity_id == trip.id]
        # Event time: the recorded instants are the transitions' occurred_at.
        assert mine[0].payload["trigger"] == "start"
        assert mine[0].occurred_at == trip.departed_at
        assert mine[-1].occurred_at == trip.arrived_at
        assert [e.occurred_at for e in mine] == sorted(e.occurred_at for e in mine)
        pauses = [e.occurred_at for e in mine if e.payload["trigger"] == "interrupt"]
        assert pauses == [pause.start for pause in trip.interruptions]
        # Causal order: the trip step first, then the vehicle step it caused.
        chain = [(e.entity_type, e.payload["trigger"]) for e in persistence.events()
                 if e.name == "entity.state_transition" and e.correlation_id == trip.id]
        assert chain[:2] == [(TRIP_TYPE, "start"), ("fleet_vehicle", "depart")]
        assert chain[-2:] == [(TRIP_TYPE, mine[-1].payload["trigger"]), ("fleet_vehicle", "arrive")]
        middle = trip.departed_at + (trip.arrived_at - trip.departed_at) / 2
        assert trip_at(persistence, run.tenant, run.vehicle_id, middle) == trip
    assert validate_entity(run.vehicle()).state == "assigned"
    triggers = {e.payload["trigger"] for e in _trip_transitions(persistence)}
    assert triggers == {"start", "complete", "interrupt", "resume", "abort", "cancel"}
    transitions = [e for e in persistence.events() if e.name == "entity.state_transition"]
    markers = [e for e in persistence.events() if e.name == CONSUMED_EVENT]
    assert len(markers) == len(transitions)   # every transition is consumed once (#811)


def test_replay_writes_nothing_and_a_fresh_run_replays_the_same_history(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    run.trips(range(TRIPS))
    recorded = _history(persistence)

    Run(persistence, populate=False).trips(range(TRIPS))
    assert _history(persistence) == recorded

    fresh = MemoryPersistence()
    Run(fresh).trips(range(TRIPS))
    assert _history(fresh) == recorded


def test_a_restarted_engine_continues_the_same_history(store) -> None:
    persistence = store.open()
    first = Run(persistence)
    first.trips(range(5))
    tick = first.clock.tick
    store.close(persistence)

    reopened = store.open()
    second = Run(reopened, populate=False, tick=tick)
    second.trips(range(5, TRIPS))

    reference = MemoryPersistence()
    Run(reference).trips(range(TRIPS))
    assert _history(reopened) == _history(reference)


def test_a_crash_between_trip_and_vehicle_is_completed_once(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    assignment = run.assignment()
    trip = plan_trip(run.engine, assignment, ordinal=0, origin="O0", destination="D0")
    faults = FaultInjector()
    save = run.engine._save_entity
    run.engine._save_entity = faults.before("save-entity", save)

    faults.arm("save-entity", occurrence=2)          # the vehicle depart
    with pytest.raises(InjectedCrash):
        start_trip(run.engine, trip)
    assert as_trip(persistence.entity(TRIP_TYPE, trip.id)).state == "in_progress"
    assert run.vehicle().state == "assigned"
    started = start_trip(run.engine, trip)           # the retry completes the departure
    assert run.vehicle().state == "in_operation"

    current = started
    while current.state in TRIP_OPEN_STATES:
        run.clock.advance()
        faults.arm("save-entity", occurrence=2)      # the vehicle arrive, if the trip ends
        try:
            current = advance_trip(run.engine, current)
        except InjectedCrash:
            current = advance_trip(run.engine, current)   # a stale read: completes it
        faults.armed.clear()
    assert run.vehicle().state == "assigned"
    vehicle = [e.payload["trigger"] for e in persistence.events()
               if e.name == "entity.state_transition" and e.entity_type == "fleet_vehicle"]
    assert vehicle == ["assign", "depart", "arrive"]


def test_sad_paths_write_nothing(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    assignment = run.assignment()
    first = start_trip(run.engine, plan_trip(run.engine, assignment, ordinal=0, origin="O",
                                             destination="D"))
    second = plan_trip(run.engine, assignment, ordinal=1, origin="O", destination="D")
    before = (len(persistence.entities()), len(persistence.events()))
    with pytest.raises(FleetTripError, match="not assigned"):
        start_trip(run.engine, second)                       # FLEET-X3
    with pytest.raises(TransitionNotAllowed):
        cancel_trip(run.engine, first)                       # departed: not cancellable
    run.clock.advance()
    with pytest.raises(FleetAssignmentError, match="FLEET-T2"):
        end_assignment(run.engine, assignment, run.clock.now)
    with pytest.raises(FleetTripError, match="another trip"):
        plan_trip(run.engine, assignment, ordinal=1, origin="O", destination="X")
    assert (len(persistence.entities()), len(persistence.events())) == before
