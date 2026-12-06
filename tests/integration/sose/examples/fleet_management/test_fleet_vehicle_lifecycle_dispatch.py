"""Vehicle lifecycle (#765) dispatched through the real Engine on every OLTP adapter.

The population is persisted first (#771, #763); every later state comes from an
``Engine`` transition, read back from the store. Runs on memory, SQLite incremental
and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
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
from sose.core.transition_authority import ATTESTATION_EVENT, TransitionAuthority
from sose.examples.fleet_management.entities import build_registry, validate_entity
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.lifecycle import (
    choose_triage,
    dispatch_event,
    dispatch_triage,
)
from tests.support.faults import FaultInjector, InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "fleet-vehicle-lifecycle"
SEED = 765
SECRET = b"0123456789abcdef0123456789abcdef"
TRIAGE_TARGET = {"clear_fault": "assigned", "request_maintenance": "under_maintenance"}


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


def _engine(persistence, *, seed: int = SEED, authority=None):
    config, population = fixture_population(seed, tenants=1, vehicles_per_fleet=2)
    persist_population(persistence, population, config.start_at)
    context = SimulationContext(
        clock=SimulationClock(now=config.start_at, step=timedelta(hours=1)),
        random=CounterRandomSource(config.seed),
        scheduler=Scheduler(),
    )
    engine = Engine(context=context, registry=build_registry(), persistence=persistence,
                    owner_id=OWNER, transition_authority=authority)
    return engine, population.tenants[0].vehicles[0].entity_id


def _vehicle(persistence, vehicle_id):
    return persistence.entity("fleet_vehicle", vehicle_id)


def _transitions(persistence, vehicle_id):
    return [(e.payload["trigger"], e.payload["from_state"], e.payload["to_state"])
            for e in persistence.events()
            if e.name == "entity.state_transition" and e.entity_id == vehicle_id]


def _step(engine, persistence, vehicle_id, event, **kwargs):
    dispatch_event(engine, _vehicle(persistence, vehicle_id), event, **kwargs)
    engine.context.clock.tick += 1


def test_scripted_lifecycle_persists_every_transition(store) -> None:
    engine, vehicle_id = _engine(store)
    assert _vehicle(store, vehicle_id).state == "available"

    _step(engine, store, vehicle_id, "assign", assignment_open=True)
    _step(engine, store, vehicle_id, "depart", assignment_open=True, trip_in_progress=True)
    _step(engine, store, vehicle_id, "arrive", assignment_open=True)
    _step(engine, store, vehicle_id, "report_fault", assignment_open=True)
    decision = dispatch_triage(engine, _vehicle(store, vehicle_id), assignment_open=True)

    assert decision.event in TRIAGE_TARGET  # write_off is guarded by the open assignment
    after = _vehicle(store, vehicle_id)
    assert after.state == TRIAGE_TARGET[decision.event]
    assert after.version == 5
    assert validate_entity(after) is not None
    assert _transitions(store, vehicle_id) == [
        ("assign", "available", "assigned"),
        ("depart", "assigned", "in_operation"),
        ("arrive", "in_operation", "assigned"),
        ("report_fault", "assigned", "unavailable"),
        (decision.event, "unavailable", TRIAGE_TARGET[decision.event]),
    ]
    transitions = [e for e in store.events() if e.name == "entity.state_transition"]
    markers = [e for e in store.events() if e.name == CONSUMED_EVENT]
    # One command per transition, each consumed once (#811).
    assert len({e.causation_id for e in transitions}) == len(transitions) == len(markers)
    assert {e.causation_id for e in markers} == {e.causation_id for e in transitions}


def test_maintenance_and_retirement_paths(store) -> None:
    engine, vehicle_id = _engine(store)
    _step(engine, store, vehicle_id, "schedule_maintenance")
    _step(engine, store, vehicle_id, "maintenance_completed")
    _step(engine, store, vehicle_id, "decommission")

    assert _vehicle(store, vehicle_id).state == "retired"
    assert _transitions(store, vehicle_id) == [
        ("schedule_maintenance", "available", "under_maintenance"),
        ("maintenance_completed", "under_maintenance", "available"),
        ("decommission", "available", "retired"),
    ]


def test_triage_is_the_same_decision_on_every_backend(store) -> None:
    from sose.persistence.memory import MemoryPersistence

    def triage(persistence):
        engine, vehicle_id = _engine(persistence)
        dispatch_event(engine, _vehicle(persistence, vehicle_id), "report_fault")
        vehicle = _vehicle(persistence, vehicle_id)
        return [choose_triage(engine, vehicle, visit=v).event for v in range(20)]

    assert triage(store) == triage(MemoryPersistence())


def test_failed_triage_rolls_back_and_the_retry_commits_it_once(store) -> None:
    engine, vehicle_id = _engine(store)
    dispatch_event(engine, _vehicle(store, vehicle_id), "report_fault")
    faults = FaultInjector()
    faults.arm("save-entity")
    save = engine._save_entity
    engine._save_entity = faults.before("save-entity", save)
    vehicle = _vehicle(store, vehicle_id)

    with pytest.raises(InjectedCrash):
        dispatch_triage(engine, vehicle)

    assert _vehicle(store, vehicle_id).state == "unavailable"
    assert len(_transitions(store, vehicle_id)) == 1
    assert engine.context.pending_events == []

    retried = dispatch_triage(engine, vehicle)
    dispatch_triage(engine, vehicle)  # a second delivery of the same decision

    assert retried == choose_triage(engine, vehicle)
    assert [t[0] for t in _transitions(store, vehicle_id)] == ["report_fault", retried.event]


def test_the_flat_chart_supports_attested_dispatch() -> None:
    # #809: attestation covers flat charts only; the vehicle chart is flat.
    from sose.persistence.memory import MemoryPersistence

    persistence = MemoryPersistence()
    authority = TransitionAuthority(issuer_id="engine:trusted", key_id="fleet:v1", secret=SECRET)
    engine, vehicle_id = _engine(persistence, authority=authority)
    dispatch_event(engine, _vehicle(persistence, vehicle_id), "report_fault")
    decision = dispatch_triage(engine, _vehicle(persistence, vehicle_id))

    receipts = [e for e in persistence.events() if e.name == ATTESTATION_EVENT]
    assert len(receipts) == 2
    assert _transitions(persistence, vehicle_id)[-1][0] == decision.event
