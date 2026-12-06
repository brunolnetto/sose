"""Fuel and toll transactions (#767) recorded through the real Engine on every OLTP adapter.

The population is persisted (#771), an assignment is put in force (#764) and trips are
run through ``trip_lifecycle`` (#766). A third-party feed then reports one toll inside
each trip and one fuel purchase at each arrival, with amounts and volumes drawn by
``quantities`` (#773) and stored as integer minor units and millilitres, plus a
reversal, a correction, a double posting and an unattributed toll. Runs on memory,
SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL, including a
restart on a reopened store and a crash inside the recording transaction.
"""

from __future__ import annotations

import math
import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    create_assignment,
)
from sose.examples.fleet_management.entities import build_registry
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.quantities import fuel_purchase, toll_charge
from sose.examples.fleet_management.statecharts import TRIP_OPEN_STATES
from sose.examples.fleet_management.transaction_ingest import (
    FuelReport,
    TollReport,
    millilitres,
    minor_units,
    record_fuel_transaction,
    record_toll_transaction,
)
from sose.examples.fleet_management.transactions import (
    FUEL_TRANSACTION_TYPE,
    TOLL_TRANSACTION_TYPE,
    TRANSACTION_TYPES,
    correlate_trip,
    duplicates,
    histories,
    transactions,
    unattributed,
    validate_transaction,
)
from sose.examples.fleet_management.trip import TRIP_TYPE, trips
from sose.examples.fleet_management.trip_lifecycle import advance_trip, plan_trip, start_trip
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "fleet-transactions"
SEED = 767
HOUR = timedelta(hours=1)
TRIPS = 6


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
        if persistence is not self.memory:
            persistence.close()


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
    """One engine over ``persistence``; ``tick`` resumes a stopped run."""

    def __init__(self, persistence, *, populate: bool = True, tick: int = 0) -> None:
        config, population = fixture_population(SEED, tenants=1, vehicles_per_fleet=2)
        if populate:
            persist_population(persistence, population, config.start_at)
        self.store = persistence
        self.start = config.start_at
        self.clock = SimulationClock(now=config.start_at + tick * HOUR, step=HOUR, tick=tick)
        self.random = CounterRandomSource(config.seed)
        context = SimulationContext(clock=self.clock, random=self.random, scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=persistence, owner_id=OWNER)
        tenant = population.tenants[0]
        self.tenant = tenant.tenant.entity_id
        self.vehicle_id = tenant.vehicles[0].entity_id
        self.driver_id = tenant.drivers[0].entity_id
        vehicle = persistence.entity("fleet_vehicle", self.vehicle_id).attributes
        self.vehicle_class = vehicle["vehicle_class"]
        self.fuel_type = {"flex": "ethanol"}.get(vehicle["fuel_type"], vehicle["fuel_type"])
        self.currency = persistence.entity("fleet_tenant", self.tenant).attributes["currency"]

    def phase(self, ordinals: range) -> None:
        """Run trips ``ordinals``, then ingest the third-party feed about them."""
        assignment = create_assignment(self.engine, tenant=self.tenant, ordinal=0,
                                       vehicle_id=self.vehicle_id, driver_id=self.driver_id,
                                       valid_from=self.start)
        assignment = activate_assignment(self.engine, assignment)
        for ordinal in ordinals:
            trip = start_trip(self.engine, plan_trip(self.engine, assignment, ordinal=ordinal,
                                                     origin=f"O{ordinal}",
                                                     destination=f"D{ordinal}"))
            while trip.state in TRIP_OPEN_STATES:
                self.clock.advance()
                trip = advance_trip(self.engine, trip)
            self.clock.advance()
        self.feed([trip for trip in trips(self.store, self.tenant, vehicle_id=self.vehicle_id)
                   if trip.ordinal in ordinals])

    def feed(self, done) -> None:
        reports = [report for trip in done for report in self.reports(trip)]
        latest = max(getattr(r, "posted_at", None) or r.recorded_at for r in reports)
        steps = math.ceil((latest - self.clock.now) / HOUR)
        if steps > 0:                       # ingest once the last record was reported
            self.clock.advance(steps)
        recorded = {}
        for report in reports:
            record = (record_toll_transaction if isinstance(report, TollReport)
                      else record_fuel_transaction)
            recorded[report.external_id] = record(self.engine, report)
        first = done[0].ordinal
        toll, fuel = recorded[f"toll-{first}"], recorded[f"fuel-{first}"]
        self.clock.advance()
        now = self.clock.now
        record_toll_transaction(self.engine, TollReport(**{
            **_fields(toll), "external_id": f"toll-{first}-rev", "kind": "reversal",
            "supersedes": toll.id, "posted_at": now}))
        record_fuel_transaction(self.engine, FuelReport(**{
            **_fields(fuel), "external_id": f"fuel-{first}-fix", "kind": "correction",
            "supersedes": fuel.id, "amount_minor": fuel.amount_minor + 1, "recorded_at": now}))
        second = recorded[f"toll-{done[1].ordinal}"]
        record_toll_transaction(self.engine, TollReport(**{
            **_fields(second), "external_id": f"toll-{done[1].ordinal}-dup", "posted_at": now}))
        record_toll_transaction(self.engine, TollReport(**{
            **_fields(second), "external_id": f"toll-{first}-tag", "vehicle_id": None,
            "tag_ref": "UNKNOWN-TAG", "posted_at": now}))

    def reports(self, trip) -> list:
        middle = trip.departed_at + (trip.arrived_at - trip.departed_at) / 2
        charge = toll_charge(self.random, f"toll-{trip.ordinal}", self.vehicle_class,
                             self.currency)
        purchase = fuel_purchase(self.random, f"fuel-{trip.ordinal}", self.vehicle_class,
                                 self.fuel_type, self.currency)
        common = {"tenant_id": self.tenant, "currency": self.currency,
                  "vehicle_id": self.vehicle_id}
        return [
            TollReport(**common, source="operator", external_id=f"toll-{trip.ordinal}",
                       kind="charge", occurred_at=middle,
                       posted_at=middle + charge.posting_delay, tag_ref="TAG",
                       toll_point=f"P{trip.ordinal % 3}",
                       amount_minor=minor_units(charge.amount, self.currency)),
            FuelReport(**common, source="issuer", external_id=f"fuel-{trip.ordinal}",
                       kind="purchase", occurred_at=trip.arrived_at,
                       recorded_at=trip.arrived_at + purchase.recording_delay,
                       card_ref="CARD", station="S1", fuel_type=self.fuel_type,
                       volume_ml=millilitres(purchase.volume_l),
                       amount_minor=minor_units(purchase.amount, self.currency)),
        ]


def _fields(record) -> dict:
    values = dict(record.attributes)
    for name in ("occurred_at", "recorded_at", "posted_at"):
        if name in values:
            values[name] = datetime.fromisoformat(values[name])
    return values


def _history(persistence) -> tuple[list, list]:
    events = [(e.event_id, e.name, e.entity_type, e.entity_id, e.occurred_at, e.tick,
               dict(e.payload), e.causation_id, e.correlation_id) for e in persistence.events()]
    entities = sorted((e.entity_type, e.id, e.state, e.version, e.attributes, e.created_at)
                      for e in persistence.entities()
                      if e.entity_type in {*TRANSACTION_TYPES, TRIP_TYPE, "fleet_vehicle"})
    return events, entities


def test_the_feed_is_persisted_as_immutable_evidence(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    run.phase(range(TRIPS))

    tolls = transactions(persistence, run.tenant, TOLL_TRANSACTION_TYPE)
    fuels = transactions(persistence, run.tenant, FUEL_TRANSACTION_TYPE)
    assert (len(tolls), len(fuels)) == (TRIPS + 3, TRIPS + 1)
    for record in (*tolls, *fuels):
        validate_transaction(record)
        assert type(record.amount_minor) is int and record.amount_minor > 0
        assert record.occurred_at <= record.reported_at <= record.ingested_at
    for toll in (t for t in tolls if t.external_id.count("-") == 1):
        found = correlate_trip(persistence, toll)          # every toll is inside its trip
        assert found.status == "trip" and found.trip.ordinal == int(toll.external_id[5:])
    for fuel in (f for f in fuels if f.kind == "purchase"):
        assert correlate_trip(persistence, fuel).status == "no_trip"   # at the arrival
    statuses = sorted(h.status for t in (TOLL_TRANSACTION_TYPE, FUEL_TRANSACTION_TYPE)
                      for h in histories(persistence, run.tenant, t))
    assert statuses.count("reversed") == 1 and statuses.count("corrected") == 1
    assert len(duplicates(persistence, run.tenant, TOLL_TRANSACTION_TYPE)) == 1
    [loose] = unattributed(persistence, run.tenant, TOLL_TRANSACTION_TYPE)
    assert correlate_trip(persistence, loose).status == "unattributed"
    vehicle = [e.payload["trigger"] for e in persistence.events()
               if e.name == "entity.state_transition" and e.entity_type == "fleet_vehicle"]
    assert set(vehicle) == {"assign", "depart", "arrive"}   # the feed moved no vehicle


def test_replay_writes_nothing_and_a_fresh_run_replays_the_same_history(store) -> None:
    persistence = store.open()
    Run(persistence).phase(range(TRIPS))
    recorded = _history(persistence)

    Run(persistence, populate=False).phase(range(TRIPS))
    assert _history(persistence) == recorded

    fresh = MemoryPersistence()
    Run(fresh).phase(range(TRIPS))
    assert _history(fresh) == recorded


def test_a_restarted_engine_continues_the_same_history(store) -> None:
    persistence = store.open()
    first = Run(persistence)
    first.phase(range(3))
    tick = first.clock.tick
    store.close(persistence)

    reopened = store.open()
    Run(reopened, populate=False, tick=tick).phase(range(3, TRIPS))

    reference = Run(MemoryPersistence())
    reference.phase(range(3))
    reference.phase(range(3, TRIPS))
    assert _history(reopened) == _history(reference.store)


class _CrashOnEvent:
    def __init__(self, uow) -> None:
        self._uow = uow

    def __getattr__(self, name):
        return getattr(self._uow, name)

    def append_event(self, event) -> None:
        raise InjectedCrash("append-event")


def test_a_crash_inside_the_recording_transaction_leaves_nothing(store) -> None:
    persistence = store.open()
    run = Run(persistence)
    run.clock.advance()
    report = TollReport(tenant_id=run.tenant, source="operator", external_id="t-1",
                        kind="charge", occurred_at=run.start, posted_at=run.start,
                        currency=run.currency, amount_minor=1250, vehicle_id=run.vehicle_id,
                        tag_ref="TAG", toll_point="P0")
    real = persistence.transaction

    @contextmanager
    def crashing(*args, **kwargs):
        with real(*args, **kwargs) as uow:
            yield _CrashOnEvent(uow)

    persistence.transaction = crashing
    try:
        with pytest.raises(InjectedCrash):
            record_toll_transaction(run.engine, report)
    finally:
        del persistence.transaction
    assert transactions(persistence, run.tenant, TOLL_TRANSACTION_TYPE) == ()
    record = record_toll_transaction(run.engine, report)
    assert record_toll_transaction(run.engine, report) == record
    assert transactions(persistence, run.tenant, TOLL_TRANSACTION_TYPE) == (record,)
    assert [e.entity_id for e in persistence.events()
            if e.name == "fleet.toll_transaction_recorded"] == [record.id]
