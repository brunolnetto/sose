"""Fleet maintenance composed with MRO (#768) on every OLTP adapter.

One ``Engine`` on ``build_composed_registry()`` runs both domains on one store: the
Fleet vehicle chart and MRO's own ``WorkOrderChart`` / ``PartDemandChart``. MRO's
work orders are driven only by MRO (its reference flow, or its chart's events);
Fleet associates them with vehicles and reflects them on the vehicle's status. Runs
on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL,
including a restart on a reopened store.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.examples.fleet_management import maintenance_lifecycle as lifecycle
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    create_assignment,
    dispatch_vehicle_event,
    dispatch_vehicle_triage,
)
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.lifecycle import choose_triage
from sose.examples.fleet_management.maintenance import (
    MAINTENANCE_TYPE,
    FleetMaintenanceError,
    build_composed_registry,
    completion_event,
    validate_maintenance,
    window_at,
    windows,
)
from sose.examples.mro.simulation import (
    MROEntities,
    reconcile_start,
    run_happy_path,
    seed_reference,
)
from sose.examples.mro.simulation_capacity import release_capacity
from sose.examples.mro.simulation_closeout import reconcile_complete
from sose.examples.mro.simulation_parts import seed_spare_parts
from sose.examples.mro.simulation_runtime import ORIGIN, flow_correlation_id

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "fleet-maintenance-composition"
HOUR = timedelta(hours=1)
MRO_TYPES = ("work_order", "part_demand")


def _memory(tmp_path, namespace):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "fleet.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


DURABLE = [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


class Stores:
    """Opens a store, and reopens the same durable store after a restart."""

    def __init__(self, factory, tmp_path) -> None:
        self.factory, self.tmp_path = factory, tmp_path
        self.namespace = f"fleet_{uuid4().hex[:12]}"
        self.opened: list = []

    def open(self):
        store = self.factory(self.tmp_path, self.namespace)
        self.opened.append(store)
        return store

    def close(self) -> None:
        for store in self.opened:
            close = getattr(store, "close", None)
            if close is not None:
                close()


@pytest.fixture(params=[pytest.param(_memory, id="memory"), *DURABLE])
def stores(request, tmp_path):
    opened = Stores(request.param, tmp_path)
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture(params=DURABLE)
def durable(request, tmp_path):
    opened = Stores(request.param, tmp_path)
    try:
        yield opened
    finally:
        opened.close()


class Run:
    """A two-vehicle Fleet population and MRO's reference work order on one store."""

    def __init__(self, store, *, seed: bool = True) -> None:
        config, population = fixture_population(768, tenants=1, vehicles_per_fleet=2)
        self.store = store
        if seed:
            persist_population(store, population, ORIGIN)
            self.mro = seed_reference(store, owner_id=OWNER)
        else:
            self.mro = None
        context = SimulationContext(
            clock=SimulationClock(now=ORIGIN, step=HOUR),
            random=CounterRandomSource(config.seed), scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_composed_registry(),
                             persistence=store, owner_id=OWNER)
        tenant = population.tenants[0]
        self.tenant = tenant.tenant.entity_id
        self.vehicles = [v.entity_id for v in tenant.vehicles]
        self.drivers = [d.entity_id for d in tenant.drivers]

    def vehicle(self, index: int):
        return self.store.entity("fleet_vehicle", self.vehicles[index])

    def assign(self, index: int) -> None:
        assignment = create_assignment(
            self.engine, tenant=self.tenant, ordinal=index, vehicle_id=self.vehicles[index],
            driver_id=self.drivers[index], valid_from=ORIGIN)
        activate_assignment(self.engine, assignment)

    def run_mro_reference_flow(self, entities: MROEntities) -> None:
        """MRO's own happy path (``run_happy_path``), on the composed engine."""
        backend = SimPyBackend(origin=ORIGIN)
        self.engine.rebuild_backend(backend)
        seed_spare_parts(self.engine, backend, quantity=1.0)
        backend.run_until(ORIGIN + HOUR)
        assert reconcile_start(self.store, self.engine, backend, entities=entities,
                               quantity=1.0)
        reconcile_complete(self.store, self.engine, entities=entities)
        release_capacity(self.store, self.engine, backend, entities=entities)

    def mro_event(self, entity_type: str, entity_id: str, event: str) -> None:
        """One event of MRO's own chart; the chart decides whether it is legal."""
        target = self.store.entity(entity_type, entity_id)
        self.engine.dispatch(self.engine.context.commands.create(
            event, target=target, key=("mro", entity_id, event)), once=True)


def _transitions(store, *types: str):
    return [(e.entity_type, e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
            for e in store.events()
            if e.name == "entity.state_transition" and e.entity_type in types]


def _vehicle_triggers(store, vehicle_id: str):
    return [e.payload["trigger"] for e in store.events()
            if e.name == "entity.state_transition" and e.entity_id == vehicle_id]


def test_mro_reference_work_order_takes_a_vehicle_out_and_back(stores) -> None:
    store = stores.open()
    run = Run(store)
    run.assign(0)
    link = lifecycle.link_work_order(run.engine, run.vehicle(0), run.mro.work_order_id,
                                     ordinal=0)
    assert run.vehicle(0).state == "under_maintenance"
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(0)) == lifecycle.WAITING

    run.run_mro_reference_flow(run.mro)
    assert store.entity("work_order", run.mro.work_order_id).state == "closed"
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(0)) == lifecycle.RETURNED
    assert run.vehicle(0).state == "assigned"  # the assignment stayed open (VEH-5)

    # MRO's lifecycle is exactly the one MRO's own happy path produces alone.
    alone, _ = run_happy_path(owner_id=OWNER)
    assert _transitions(store, *MRO_TYPES) == _transitions(alone, *MRO_TYPES)
    assert _vehicle_triggers(store, run.vehicles[0]) == [
        "assign", "schedule_maintenance", "maintenance_completed"]

    (window,) = windows(store, run.vehicle(0))
    assert (window.start, window.end, window.work_order_ids) == (
        ORIGIN, ORIGIN + HOUR, (run.mro.work_order_id,))
    assert window_at(store, run.vehicle(0), ORIGIN) == window
    assert window_at(store, run.vehicle(0), ORIGIN + HOUR) is None
    validate_maintenance(store.entity(MAINTENANCE_TYPE, link.id))

    # The return is caused by MRO's ``complete`` transition: it joins MRO's flow.
    (returned,) = [e for e in store.events() if e.name == "entity.state_transition"
                   and e.payload["trigger"] == "maintenance_completed"]
    assert returned.correlation_id == completion_event(store, link).correlation_id
    assert returned.correlation_id == flow_correlation_id()


def test_a_cancelled_work_order_keeps_the_vehicle_out_until_its_successor(stores) -> None:
    store = stores.open()
    run = Run(store)
    first = lifecycle.raise_work_order(run.engine, run.vehicle(1), ordinal=0)
    assert run.vehicle(1).state == "under_maintenance"
    assert store.entity("work_order", first.work_order_id).state == "planned"
    assert store.entity("part_demand", first.part_demand_id).state == "open"

    run.mro_event("work_order", first.work_order_id, "cancel")
    run.mro_event("part_demand", first.part_demand_id, "cancel")
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(1)) == lifecycle.CANCELLED
    assert run.vehicle(1).state == "under_maintenance"

    run.engine.context.clock.advance()
    second = lifecycle.raise_work_order(run.engine, run.vehicle(1), ordinal=1)
    with pytest.raises(FleetMaintenanceError, match="already has work order"):
        lifecycle.raise_work_order(run.engine, run.vehicle(1), ordinal=2)
    for event in ("release", "start", "complete"):
        run.mro_event("work_order", second.work_order_id, event)
    run.engine.context.clock.advance()
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(1)) == lifecycle.RETURNED
    assert run.vehicle(1).state == "available"

    (window,) = windows(store, run.vehicle(1))
    assert window.work_order_ids == (first.work_order_id, second.work_order_id)
    assert (window.start, window.end) == (ORIGIN, ORIGIN + 2 * HOUR)
    assert _vehicle_triggers(store, run.vehicles[1]) == [
        "schedule_maintenance", "maintenance_completed"]


def test_a_fault_triage_sends_the_vehicle_to_mro(stores) -> None:
    store = stores.open()
    run = Run(store)
    dispatch_vehicle_event(run.engine, run.vehicle(0), "report_fault")
    visit = next(v for v in range(50)
                 if choose_triage(run.engine, run.vehicle(0), visit=v).event
                 == "request_maintenance")
    dispatch_vehicle_triage(run.engine, run.vehicle(0), visit=visit)
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(0)) == lifecycle.UNLINKED

    link = lifecycle.raise_work_order(run.engine, run.vehicle(0), ordinal=0, reason="fault")
    assert link.window == 0
    for event in ("release", "start", "complete", "close"):
        run.mro_event("work_order", link.work_order_id, event)
    assert lifecycle.reconcile_maintenance(run.engine, run.vehicle(0)) == lifecycle.RETURNED
    assert _vehicle_triggers(store, run.vehicles[0]) == [
        "report_fault", "request_maintenance", "maintenance_completed"]

    # A second visit is a new window with its own association.
    second = lifecycle.raise_work_order(run.engine, run.vehicle(0), ordinal=1)
    assert second.window == 1
    assert [w.work_order_ids for w in windows(store, run.vehicle(0))] == [
        (link.work_order_id,), (second.work_order_id,)]


def test_replay_writes_nothing_and_conflicts_are_refused(stores) -> None:
    store = stores.open()
    run = Run(store)

    def script() -> None:
        lifecycle.link_work_order(run.engine, run.vehicle(0), run.mro.work_order_id, ordinal=0)
        lifecycle.raise_work_order(run.engine, run.vehicle(1), ordinal=0)
        lifecycle.reconcile_maintenance(run.engine, run.vehicle(0))

    script()
    counts = (len(store.entities()), len(store.events()))
    script()
    assert (len(store.entities()), len(store.events())) == counts

    with pytest.raises(FleetMaintenanceError, match="associated with vehicle"):
        lifecycle.link_work_order(run.engine, run.vehicle(1), run.mro.work_order_id, ordinal=1)
    with pytest.raises(FleetMaintenanceError, match="another association"):
        lifecycle.raise_work_order(run.engine, run.vehicle(0), ordinal=0)
    assert (len(store.entities()), len(store.events())) == counts


def test_an_interrupted_step_completes_on_a_restarted_store(durable) -> None:
    store = durable.open()
    run = Run(store)
    original = lifecycle.validate_maintenance

    def crash(_link):
        raise RuntimeError("process died after the vehicle left service")

    lifecycle.validate_maintenance = crash
    try:
        with pytest.raises(RuntimeError, match="process died"):
            lifecycle.raise_work_order(run.engine, run.vehicle(0), ordinal=0)
    finally:
        lifecycle.validate_maintenance = original
    assert run.vehicle(0).state == "under_maintenance"
    assert not [e for e in store.entities() if e.entity_type == MAINTENANCE_TYPE]
    store.close()

    reopened = durable.open()
    restarted = Run(reopened, seed=False)
    link = lifecycle.raise_work_order(restarted.engine, restarted.vehicle(0), ordinal=0)
    for event in ("release", "start", "complete"):
        restarted.mro_event("work_order", link.work_order_id, event)
    assert lifecycle.reconcile_maintenance(
        restarted.engine, restarted.vehicle(0)) == lifecycle.RETURNED
    counts = (len(reopened.entities()), len(reopened.events()))
    lifecycle.raise_work_order(restarted.engine, restarted.vehicle(0), ordinal=0)
    assert lifecycle.reconcile_maintenance(
        restarted.engine, restarted.vehicle(0)) == lifecycle.NOT_IN_MAINTENANCE
    assert (len(reopened.entities()), len(reopened.events())) == counts
    assert _vehicle_triggers(reopened, restarted.vehicles[0]) == [
        "schedule_maintenance", "maintenance_completed"]
