"""Fleet telemetry (#774) over the integrated scenarios (#769) on every OLTP adapter.

Each scenario runs end to end through the real ``Engine``; its telemetry is then
generated from the stored vehicles and trips. The records must be causally
compatible with the stored history (every sample in a trip interval, the derived trip
equal to ``trip.trip_at``, ignition off exactly inside interruptions), identical on
memory, SQLite and PostgreSQL, and generating them writes nothing to the store.
"""

from __future__ import annotations

import itertools
import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.examples.fleet_management.factories import fixture_population
from sose.examples.fleet_management.scenario_catalog import BREAKDOWN, SCENARIOS
from sose.examples.fleet_management.scenarios import ScenarioRun
from sose.examples.fleet_management.telemetry import TelemetryPolicy, vehicle_histories
from sose.examples.fleet_management.telemetry_generation import persisted_telemetry
from sose.examples.fleet_management.trip import trip_at, trips
from sose.persistence.memory import MemoryPersistence

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NAMES = sorted(SCENARIOS)
POLICY = TelemetryPolicy(latency=timedelta(seconds=3), gap_rate=0.1, late_rate=0.2,
                         max_late_delay=timedelta(minutes=20), duplicate_rate=0.05,
                         max_duplicate_delay=timedelta(minutes=2), counter_reset_rate=0.02)


def _open(kind: str, tmp_path):
    if kind == "memory":
        return MemoryPersistence()
    if kind == "sqlite":
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        return SQLiteIncrementalPersistence(tmp_path / f"fleet-{uuid4().hex[:8]}.sqlite")
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"fleet_{uuid4().hex[:12]}")


KINDS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite", id="sqlite"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _telemetry(persistence, name: str, policy: TelemetryPolicy = POLICY):
    scenario = SCENARIOS[name]
    run = ScenarioRun(persistence, scenario).run()
    config, _ = fixture_population(scenario.seed, tenants=1, vehicles_per_fleet=2)
    return run, list(persisted_telemetry(persistence, run.tenant, config,
                                         until=run.clock.now, policy=policy))


def _plain(records):
    return [record.as_row() for record in records]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name", NAMES)
def test_scenario_telemetry_is_causal_and_adapter_independent(kind, name, tmp_path) -> None:
    persistence = _open(kind, tmp_path)
    try:
        run, records = _telemetry(persistence, name)
        before = (len(list(persistence.entities())), len(list(persistence.events())))
        again = list(persisted_telemetry(
            persistence, run.tenant, fixture_population(run.scenario.seed, tenants=1,
                                                        vehicles_per_fleet=2)[0],
            until=run.clock.now, policy=POLICY))
        after = (len(list(persistence.entities())), len(list(persistence.events())))
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()
    assert before == after  # generating telemetry writes nothing
    assert again == records
    assert records
    _, reference = _telemetry(MemoryPersistence(), name)
    assert _plain(records) == _plain(reference)


@pytest.mark.parametrize("name", NAMES)
def test_every_record_falls_into_its_derived_trip(name: str) -> None:
    persistence = MemoryPersistence()
    run, records = _telemetry(persistence, name)
    stored = {trip.id: trip for trip in trips(persistence, run.tenant)}
    for record in records:
        found = trip_at(persistence, run.tenant, record.vehicle_id, record.observed_at)
        assert found is not None and found.id == record.trip_id
        assert record.assignment_id == stored[record.trip_id].assignment_id
        assert record.observed_at < run.clock.now
        assert record.ingested_at >= record.observed_at
        if record.channel == "ignition":
            assert record.value == float(found.moving_at(record.observed_at))
    vehicles_with_trips = {trip.vehicle_id for trip in stored.values()
                           if trip.interval is not None}
    assert {record.vehicle_id for record in records} == vehicles_with_trips


@pytest.mark.parametrize("name", NAMES)
def test_odometer_never_decreases_within_a_counter_epoch(name: str) -> None:
    _, records = _telemetry(MemoryPersistence(), name)
    odometer = sorted((r for r in records if r.channel == "odometer" and r.delivery == 0),
                      key=lambda r: (r.vehicle_id, r.ordinal))
    for before, after in itertools.pairwise(odometer):
        if before.vehicle_id == after.vehicle_id and before.counter_epoch == after.counter_epoch:
            assert after.value >= before.value


def test_breakdown_reports_the_interruption_with_ignition_off() -> None:
    persistence = MemoryPersistence()
    run, records = _telemetry(persistence, BREAKDOWN.name, TelemetryPolicy())
    aborted = next(trip for trip in trips(persistence, run.tenant) if trip.state == "aborted")
    pause = aborted.interruptions[0]
    ignition = [r for r in records if r.trip_id == aborted.id and r.channel == "ignition"]
    off = [r for r in ignition if r.value == 0.0]
    assert off and all(pause.contains(r.observed_at) for r in off)
    assert all(r.value == 1.0 for r in ignition if not pause.contains(r.observed_at))
    histories = list(vehicle_histories(persistence, run.tenant))
    assert [h.vehicle.id for h in histories] == list(run.vehicles)
