"""Assignment history (#764) dispatched through the real Engine on every OLTP adapter.

The population is persisted first (#771, #763); assignments are recorded and changed
only through ``assignment_lifecycle``, and the history is read back from the store.
Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.core.clock import SimulationClock
from sose.core.consumed import CONSUMED_EVENT
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.examples.fleet_management.assignment import (
    ASSIGNMENT_TYPE,
    FleetAssignmentError,
    assignment_open,
    effective_at,
    history,
    validate_assignment,
)
from sose.examples.fleet_management.assignment_lifecycle import (
    activate_assignment,
    cancel_assignment,
    create_assignment,
    end_assignment,
    transfer_assignment,
)
from sose.examples.fleet_management.entities import build_registry, validate_entity
from sose.examples.fleet_management.factories import fixture_population, persist_population

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "fleet-assignment-history"
HOUR = timedelta(hours=1)


def _memory(tmp_path):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "fleet.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_{uuid4().hex[:12]}")


@pytest.fixture(params=[
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def store(request, tmp_path):
    persistence = request.param(tmp_path)
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()


class Run:
    def __init__(self, persistence) -> None:
        config, population = fixture_population(764, tenants=1, vehicles_per_fleet=2)
        persist_population(persistence, population, config.start_at)
        self.store = persistence
        self.start = config.start_at
        self.clock = SimulationClock(now=config.start_at, step=HOUR)
        context = SimulationContext(clock=self.clock, random=CounterRandomSource(config.seed),
                                    scheduler=Scheduler())
        self.engine = Engine(context=context, registry=build_registry(),
                             persistence=persistence, owner_id=OWNER)
        tenant = population.tenants[0]
        self.tenant = tenant.tenant.entity_id
        self.vehicles = [v.entity_id for v in tenant.vehicles]
        self.drivers = [d.entity_id for d in tenant.drivers]

    def at(self, hours: int):
        return self.start + hours * HOUR

    def advance(self) -> None:
        self.clock.advance()

    def vehicle(self, index: int):
        return self.store.entity("fleet_vehicle", self.vehicles[index])

    def script(self) -> None:
        """Assign, hand over to another driver, move to another vehicle, end, cancel."""
        first = create_assignment(self.engine, tenant=self.tenant, ordinal=0,
                                  vehicle_id=self.vehicles[0], driver_id=self.drivers[0],
                                  valid_from=self.at(0))
        activate_assignment(self.engine, first)
        self.advance()
        second = transfer_assignment(self.engine, first, at=self.at(1), ordinal=1,
                                     driver_id=self.drivers[1])
        self.advance()
        third = transfer_assignment(self.engine, second, at=self.at(2), ordinal=2,
                                    vehicle_id=self.vehicles[1])
        self.advance()
        end_assignment(self.engine, third, self.at(3))
        planned = create_assignment(self.engine, tenant=self.tenant, ordinal=3,
                                    vehicle_id=self.vehicles[0], driver_id=self.drivers[0],
                                    valid_from=self.at(5))
        cancel_assignment(self.engine, planned)


def _transitions(persistence, entity_type: str):
    return [(e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
            for e in persistence.events()
            if e.name == "entity.state_transition" and e.entity_type == entity_type]


def test_history_is_persisted_and_reconstructed(store) -> None:
    run = Run(store)
    run.script()

    facts = history(store, run.tenant)
    assert [(f.state, f.vehicle_id, f.driver_id) for f in facts] == [
        ("ended", run.vehicles[0], run.drivers[0]),
        ("ended", run.vehicles[0], run.drivers[1]),
        ("ended", run.vehicles[1], run.drivers[1]),
        ("cancelled", run.vehicles[0], run.drivers[0]),
    ]
    assert [(f.valid_from, f.valid_to) for f in facts[:3]] == [
        (run.at(0), run.at(1)), (run.at(1), run.at(2)), (run.at(2), run.at(3))]
    assert [f.transferred_from for f in facts] == [
        None, facts[0].assignment_id, facts[1].assignment_id, None]
    assert {f.tenant_id for f in facts} == {run.tenant}

    known = history(store, run.tenant, known_at=run.at(1))
    assert [(f.state, f.valid_to) for f in known] == [("ended", run.at(1)), ("active", None)]
    for hour, driver in ((0, 0), (1, 1), (2, 1)):
        (fact,) = effective_at(store, run.tenant, run.at(hour))
        assert fact.driver_id == run.drivers[driver]
    assert effective_at(store, run.tenant, run.at(3)) == ()

    for entity in store.entities():
        if entity.entity_type == ASSIGNMENT_TYPE:
            validate_assignment(entity)
    assert validate_entity(run.vehicle(0)).state == "available"
    assert validate_entity(run.vehicle(1)).state == "available"
    assert not assignment_open(store, run.vehicle(0))


def test_every_change_is_a_recorded_transition(store) -> None:
    run = Run(store)
    run.script()
    assert _transitions(store, "fleet_vehicle") == [
        ("assign", "available", "assigned"),     # first assignment
        ("release", "assigned", "available"),    # moved to the second vehicle
        ("assign", "available", "assigned"),
        ("release", "assigned", "available"),    # ended
    ]
    assert _transitions(store, ASSIGNMENT_TYPE) == [
        ("activate", "scheduled", "active"),
        ("end", "active", "ended"),
        ("activate", "scheduled", "active"),
        ("end", "active", "ended"),
        ("activate", "scheduled", "active"),
        ("end", "active", "ended"),
        ("cancel", "scheduled", "cancelled"),
    ]
    consumed = [e for e in store.events() if e.name == CONSUMED_EVENT]
    assert len(consumed) == 11


def test_replay_and_conflicts_write_nothing(store) -> None:
    run = Run(store)
    run.script()
    entities, events = len(store.entities()), len(store.events())
    run.script()
    assert (len(store.entities()), len(store.events())) == (entities, events)

    with pytest.raises(FleetAssignmentError, match="overlaps"):
        create_assignment(run.engine, tenant=run.tenant, ordinal=4,
                          vehicle_id=run.vehicles[1], driver_id=run.drivers[0],
                          valid_from=run.at(2))
    boundary = create_assignment(run.engine, tenant=run.tenant, ordinal=4,
                                 vehicle_id=run.vehicles[1], driver_id=run.drivers[0],
                                 valid_from=run.at(3))
    assert store.entity(ASSIGNMENT_TYPE, boundary.id).state == "scheduled"
