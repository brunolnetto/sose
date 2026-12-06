"""Shared helpers of the Storefront tests (#737)."""

from __future__ import annotations

from datetime import timedelta

from sose.backends.simpy import SimPyBackend
from sose.examples.storefront.definition import definition
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

M = timedelta(minutes=1)

# The order lifecycle in hours instead of days, so a run sees every outcome.
COMPRESSED = {
    "cancellation_window": "PT30M", "cancel_after": "PT10M", "delivery_lead_time": "PT1H",
    "return_window": "PT2H", "return_after": "PT1H", "return_transit": "PT30M",
}

WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 30.0, "per": "PT1H"},
    "horizon": {"until": "PT2H"},
    "attributes": {"traffic_source": {"kind": "categorical", "weights": {"search": 3, "email": 1}}},
}


def job(store, job_id: str = "storefront") -> SimulationJob:
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def run(store, *, config=None, ticks=60, workload=None, restart=False, job_id="storefront"):
    config = {} if config is None else config
    current = job(store, job_id)
    current.initialize(config, workload=workload)
    for index in range(ticks):
        if restart:
            current = job(store, job_id)
        current.run_trigger(trigger_id=f"t{index}")
    return current


def data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def transitions(store, entity_id: str) -> list[tuple[str, object]]:
    return [(e.payload["trigger"], e.occurred_at) for e in store.events()
            if e.name == "entity.state_transition" and e.entity_id == entity_id]


def of_type(store, entity_type: str) -> list:
    return sorted((e for e in store.entities() if e.entity_type == entity_type), key=lambda e: e.id)


def runtime(store, *, config=None, job_id: str = "storefront"):
    """An engine and backend at the job's committed position, for direct commands."""
    position = store.simulation_position(owner_id=job_id)
    parsed = definition.parse_config(config)
    _, engine = definition.build_runtime(store, parsed, position.logical_time, position.logical_tick, job_id)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    return engine, backend, parsed
