"""Fleet telemetry stress test (#774): more than a million records, exact count.

Marked ``slow``: the fast suite (``pytest -m "not slow"``) leaves it out; the full
suite runs it. 300 vehicles of one tenant each drive two trips of 6 hours and 6
hours 30 seconds at a 1-minute interval with every gap exactly one interval, so the
count is arithmetic: ``300 * (360 + 361) * 5 = 1 081 500`` records (the 30 seconds add one
sample; an inclusive arrival would add another per trip). The stream is consumed in
batches and never materialised.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import batched

import pytest

from sose.core.randomness import CounterRandomSource
from sose.examples.fleet_management import identity
from sose.examples.fleet_management.distributions import Fixed
from sose.examples.fleet_management.entities import FleetVehicle
from sose.examples.fleet_management.factories import build_entities, fixture_population
from sose.examples.fleet_management.quantities import ANY, DEFAULT_MODEL
from sose.examples.fleet_management.telemetry import CHANNELS, TelemetryPolicy, VehicleHistory
from sose.examples.fleet_management.telemetry_generation import generate_telemetry
from sose.examples.fleet_management.trip import FleetTrip

pytestmark = pytest.mark.slow

VEHICLES = 300
EXACT = DEFAULT_MODEL.with_distribution("telemetry_interval_factor", ANY, Fixed(1.0), "exact")


def _trip(vehicle: FleetVehicle, ordinal: int, depart, arrive) -> FleetTrip:
    return FleetTrip(
        id=identity.trip_id(vehicle.id, ordinal), state="completed",
        attributes={"tenant_id": vehicle.tenant_id, "ordinal": ordinal,
                    "vehicle_id": vehicle.id, "assignment_id": "assignment",
                    "origin_label": "depot", "destination_label": "site",
                    "departed_at": depart.isoformat(), "arrived_at": arrive.isoformat(),
                    "interruptions": []})


def _histories(config):
    _, population = fixture_population(9, tenants=1, vehicles_per_fleet=VEHICLES)
    start = config.start_at
    for entity in build_entities(population, start):
        if isinstance(entity, FleetVehicle):
            yield VehicleHistory(entity, (
                _trip(entity, 0, start, start + timedelta(hours=6)),
                _trip(entity, 1, start + timedelta(hours=7),
                      start + timedelta(hours=13, seconds=30))))


@pytest.mark.parametrize("order", ["vehicle", "ingested"])
def test_a_million_records_stream_with_the_expected_count(order: str) -> None:
    config, _ = fixture_population(9, tenants=1, vehicles_per_fleet=VEHICLES)
    stream = generate_telemetry(
        CounterRandomSource(config.seed), _histories(config),
        sample_interval=timedelta(minutes=1), start=config.start_at, end=config.end_at,
        policy=TelemetryPolicy(order=order), model=EXACT)
    count, vehicles, last = 0, set(), None
    for batch in batched(stream, 50_000):
        count += len(batch)
        vehicles.update(record.vehicle_id for record in batch)
        if order == "ingested":
            keys = [(r.ingested_at, r.vehicle_id, r.ordinal) for r in batch]
            assert keys == sorted(keys) and (last is None or last <= keys[0])
            last = keys[-1]
    assert count == VEHICLES * (360 + 361) * len(CHANNELS)
    assert count > 1_000_000
    assert len(vehicles) == VEHICLES
