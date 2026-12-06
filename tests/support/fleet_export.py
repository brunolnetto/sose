"""Fleet workload runs for the Fleet export tests (#777)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from sose.backends.simpy import SimPyBackend
from sose.examples.fleet_management.config import ANOMALY_KIND_ORDER
from sose.examples.fleet_management.definition import definition
from sose.examples.fleet_management.export import shard_job_id
from sose.examples.fleet_management.transaction_ingest import (
    FuelReport,
    TollReport,
    record_fuel_transaction,
    record_toll_transaction,
)
from sose.examples.fleet_management.trip import trips
from sose.examples.fleet_management.validation import partitions
from sose.examples.fleet_management.workload_telemetry import job_runtime
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

POPULATION = {"tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 3,
              "drivers_per_fleet": 3}
EVERY_KIND = {kind: 0.3 for kind in ANOMALY_KIND_ORDER}
CONFIG = {"population": POPULATION, "anomalies": EVERY_KIND}
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4, "per": "PT1H"},
            "horizon": {"max_cases": 40}}


def fleet_job(store, config: Mapping[str, object], *, job_id: str | None = None) -> SimulationJob:
    return SimulationJob(job_id=job_id or shard_job_id(config), definition=definition,
                         persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))


def record_transactions(job: SimulationJob) -> int:
    """One fuel purchase and one toll in the middle of each finished trip.

    Recorded with the run engine at the run's logical time (the ingestion instant), as a
    card issuer and a toll operator would report them (#767). Returns the number of
    records written.
    """
    engine, _ = job_runtime(job)
    store, written = job.domain_persistence, 0
    for tenant in partitions(store):
        currency = store.entity("fleet_tenant", tenant).attributes["currency"]
        for index, trip in enumerate(trips(store, tenant)):
            if trip.departed_at is None or trip.arrived_at is None:
                continue
            vehicle = store.entity("fleet_vehicle", trip.vehicle_id)
            occurred = trip.departed_at + (trip.arrived_at - trip.departed_at) / 2
            fuel_type = vehicle.attributes["fuel_type"]
            record_fuel_transaction(engine, FuelReport(
                tenant_id=tenant, source="card-issuer", external_id=f"F-{index}",
                kind="purchase", occurred_at=occurred, currency=currency,
                amount_minor=1_000 + index, vehicle_id=vehicle.id, recorded_at=trip.arrived_at,
                card_ref=f"card-{vehicle.attributes['ordinal']}", station="station-1",
                fuel_type="ethanol" if fuel_type == "flex" else fuel_type, volume_ml=40_000))
            record_toll_transaction(engine, TollReport(
                tenant_id=tenant, source="toll-operator", external_id=f"T-{index}",
                kind="charge", occurred_at=occurred, currency=currency, amount_minor=500,
                vehicle_id=vehicle.id, posted_at=trip.arrived_at,
                tag_ref=f"tag-{vehicle.attributes['ordinal']}", toll_point="plaza-1"))
            written += 2
    return written


def run_fleet(store=None, *, config: Mapping[str, object] = CONFIG,
              workload: Mapping[str, object] = WORKLOAD, triggers: int = 30,
              transactions: bool = True) -> SimulationJob:
    """A Fleet workload run of ``triggers`` ticks, with its transactions recorded."""
    job = fleet_job(MemoryPersistence() if store is None else store, config)
    job.initialize(dict(config), workload=dict(workload))
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    if transactions:
        record_transactions(job)
    return job


def tree(directory: Path) -> dict[str, bytes]:
    """Every file under ``directory``, by relative POSIX path."""
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in sorted(directory.rglob("*")) if path.is_file()}
