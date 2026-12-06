"""#774 follow-up and #775 on a Fleet workload store (#772).

A workload run's trips draw their speed and duration from the job engine's
``CounterRandomSource``. Its telemetry is generated with that same source
(``workload_telemetry.job_telemetry``, ``telemetry.md`` section 9), so every moving
sample reports the speed that set its trip's duration. The batch validator then
holds for every tenant of the run, with the telemetry of its window, on memory,
SQLite and PostgreSQL, and a restarted run gives the same telemetry and reports.
"""

from __future__ import annotations

import os
from datetime import timedelta
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.randomness import CounterRandomSource
from sose.examples.fleet_management.definition import definition as DEFINITION
from sose.examples.fleet_management.quantities import trip_quantities
from sose.examples.fleet_management.telemetry import TelemetryPolicy, vehicle_histories
from sose.examples.fleet_management.telemetry_generation import (
    engine_telemetry,
    generate_telemetry,
)
from sose.examples.fleet_management.trip import trips
from sose.examples.fleet_management.validation import partitions
from sose.examples.fleet_management.workload_telemetry import (
    job_runtime,
    job_telemetry,
    validate_job,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"population": {"tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 3,
                         "drivers_per_fleet": 3}}
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4, "per": "PT1H"}, "horizon": {"until": "P3D"}}
SMALL = {"arrival": {"kind": "poisson", "rate": 4, "per": "PT1H"}, "horizon": {"max_cases": 40}}
POLICY = TelemetryPolicy(latency=timedelta(seconds=3), gap_rate=0.1, late_rate=0.2,
                         max_late_delay=timedelta(minutes=20), duplicate_rate=0.05,
                         max_duplicate_delay=timedelta(minutes=2), counter_reset_rate=0.02,
                         order="ingested")


def _job(store, job_id="fleet-wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, triggers=80, restart=False):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(CONFIG, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


@lru_cache(maxsize=1)
def _default():
    return _run()


def _vehicle_class(store, vehicle_id):
    return store.entity("fleet_vehicle", vehicle_id).attributes["vehicle_class"]


def test_telemetry_reports_the_speed_that_set_each_trip_duration() -> None:
    store, job = _default()
    engine, config = job_runtime(job)
    source = engine.context.random
    tenants = partitions(store)
    assert len(tenants) == 2
    states = set()
    for tenant in tenants:
        stored = {trip.id: trip for trip in trips(store, tenant)}
        states |= {trip.state for trip in stored.values()}
        records = list(job_telemetry(job, tenant, policy=POLICY))
        assert records and {r.trip_id for r in records} <= set(stored)
        for record in records:
            trip = stored[record.trip_id]
            drawn = trip_quantities(source, trip.id, _vehicle_class(store, trip.vehicle_id))
            if record.channel == "speed" and trip.moving_at(record.observed_at):
                assert record.value == drawn.average_speed_kmh
        for trip in stored.values():
            if trip.state == "completed" and not trip.attributes["interruptions"]:
                drawn = trip_quantities(source, trip.id, _vehicle_class(store, trip.vehicle_id))
                # The reconciler ends the trip at the first tick after its drawn duration.
                elapsed = trip.arrived_at - trip.departed_at
                assert drawn.duration <= elapsed < drawn.duration + config.tick_step
    assert {"completed", "aborted"} <= states


def test_the_job_source_is_the_engine_source_not_another_seed() -> None:
    store, job = _default()
    engine, config = job_runtime(job)
    tenant = partitions(store)[0]
    ours = list(job_telemetry(job, tenant))
    assert ours == list(engine_telemetry(engine, tenant, config.dataset(),
                                         until=engine.context.clock.now))
    dataset = config.dataset()
    foreign = list(generate_telemetry(
        CounterRandomSource(config.random_seed + 1), vehicle_histories(store, tenant),
        sample_interval=dataset.telemetry.sample_interval, start=dataset.start_at,
        end=engine.context.clock.now))
    assert [r.value for r in foreign if r.channel == "speed"] != [
        r.value for r in ours if r.channel == "speed"]


def test_every_tenant_of_the_run_validates_with_its_telemetry() -> None:
    store, job = _default()
    before = [dumps(item) for item in (*store.entities(), *store.events())]
    reports = validate_job(job, policy=POLICY)
    assert [report.tenant for report in reports] == list(partitions(store))
    for report in reports:
        assert report.ok and report.complete, [str(item) for item in report.diagnostics]
        assert report.diagnostics == ()
    assert [dumps(item) for item in (*store.entities(), *store.events())] == before


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"wl-{uuid4().hex[:8]}.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_val_{uuid4().hex[:12]}")


@pytest.mark.parametrize("opener", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_telemetry_and_reports_are_adapter_and_restart_independent(opener, tmp_path) -> None:
    _, reference = _run(workload=SMALL, triggers=30)
    store = opener(tmp_path)
    try:
        _, job = _run(store, workload=SMALL, triggers=30, restart=True)
        for tenant in partitions(store):
            assert ([r.as_row() for r in job_telemetry(job, tenant, policy=POLICY)]
                    == [r.as_row() for r in job_telemetry(reference, tenant, policy=POLICY)])
        assert validate_job(job, policy=POLICY) == validate_job(reference, policy=POLICY)
    finally:
        close = getattr(store, "close", None)
        if close is not None:
            close()


def test_an_uninitialized_job_has_no_runtime() -> None:
    with pytest.raises(ValueError, match="not initialized"):
        job_runtime(_job(MemoryPersistence()))
