from sose.backends.simpy import SimPyBackend
from sose.examples.energy_utilities.entities import MeterReading
from sose.examples.energy_utilities.scenarios import ORIGIN
from sose.examples.energy_utilities.simulation import (
    build_runtime,
    dr_event_id,
    dr_participation_id,
    reconcile_demand_response,
    record_meter_reading,
    schedule_demand_response,
    seed_reference,
)
from sose.examples.energy_utilities.simulation_runtime import reading_id
from sose.persistence.memory import MemoryPersistence
from sose.scenarios import AttributeEffect, Scenario, ScheduledTrigger
from sose.testing.restart import restart_reference_runtime

REFERENCE_OWNER_ID = "energy-utilities-reference-organization"


def test_demand_response_window_survives_runtime_rebuild():
    persistence = MemoryPersistence()
    entities = seed_reference(persistence, owner_id=REFERENCE_OWNER_ID)
    _, engine = build_runtime(persistence, owner_id=REFERENCE_OWNER_ID)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)

    event, _participation, start_at, end_at = schedule_demand_response(
        persistence,
        engine,
        backend,
        entities=entities,
        event_key="dr-restart",
    )
    assert len(persistence.scheduled_work()) == 2

    rebuilt = restart_reference_runtime(
        persistence,
        build_runtime,
        backend,
        owner_id=REFERENCE_OWNER_ID,
        backend_factory=SimPyBackend,
    )
    rebuilt.backend.run_until(start_at)
    assert persistence.entity("utility_dr_event", event.id).state == "active"
    assert reconcile_demand_response(
        persistence,
        rebuilt.engine,
        entities=entities,
        event_key="dr-restart",
    )

    rebuilt.backend.run_until(end_at)
    assert reconcile_demand_response(
        persistence,
        rebuilt.engine,
        entities=entities,
        event_key="dr-restart",
    )
    assert persistence.entity("utility_dr_event", dr_event_id("dr-restart")).state == "completed"
    assert persistence.entity(
        "utility_dr_participation",
        dr_participation_id(event.id, entities.service_point_id),
    ).state == "completed"
    assert persistence.scheduled_work() == ()


def test_captured_meter_reading_resumes_commit_after_rebuild():
    persistence = MemoryPersistence()
    entities = seed_reference(persistence, owner_id=REFERENCE_OWNER_ID)
    _, engine = build_runtime(persistence, owner_id=REFERENCE_OWNER_ID)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)

    reading = engine.context.entities.create(
        MeterReading,
        key=("energy-reference", entities.meter_id, ORIGIN.isoformat(), 0),
        state="captured",
        attributes={
            "meter_id": entities.meter_id,
            "service_point_id": entities.service_point_id,
            "interval_end": ORIGIN.isoformat(),
            "quantity_kwh": 7.5,
            "quality": "actual",
            "correction_ordinal": 0,
            "supersedes_reading_id": None,
        },
    )
    with persistence.transaction() as uow:
        uow.save_entity(reading)

    rebuilt = restart_reference_runtime(
        persistence,
        build_runtime,
        backend,
        owner_id=REFERENCE_OWNER_ID,
        backend_factory=SimPyBackend,
    )
    recovered = record_meter_reading(
        persistence,
        rebuilt.engine,
        entities=entities,
        interval_end=ORIGIN,
        quantity_kwh=7.5,
    )

    assert recovered is not None
    assert recovered.id == reading_id(entities.meter_id, ORIGIN)
    assert recovered.state == "committed"

def test_persisted_reading_replay_ignores_new_ingestion_outage():
    persistence = MemoryPersistence()
    entities = seed_reference(persistence, owner_id=REFERENCE_OWNER_ID)
    _, engine = build_runtime(persistence, owner_id=REFERENCE_OWNER_ID)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)

    reading = record_meter_reading(
        persistence,
        engine,
        entities=entities,
        interval_end=ORIGIN,
        quantity_kwh=8.25,
    )
    assert reading is not None and reading.state == "committed"

    _, unavailable_engine = build_runtime(
        persistence, owner_id=REFERENCE_OWNER_ID,
        scenarios=(
            Scenario(
                name="metering-outage",
                trigger=ScheduledTrigger(at=ORIGIN),
                effects=(AttributeEffect("energy.metering.available", False),),
            ),
        ),
    )
    unavailable_engine.advance_tick()
    replay = record_meter_reading(
        persistence,
        unavailable_engine,
        entities=entities,
        interval_end=ORIGIN,
        quantity_kwh=8.25,
    )

    assert replay is not None
    assert replay.id == reading.id
    assert replay.state == "committed"

