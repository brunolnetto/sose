"""Shared helpers of the Product usage tests (#731)."""

from __future__ import annotations

from datetime import timedelta

from sose.backends.simpy import SimPyBackend
from sose.examples.product_usage.definition import definition
from sose.examples.product_usage.foundation import DAY
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6.0, "per": "P1D"},
    "horizon": {"until": "P4D"},
    "attributes": {"session_minutes": {"kind": "uniform", "low": 5, "high": 40}},
}


def job(store, job_id: str = "product-usage") -> SimulationJob:
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def ticks(config: dict, days: int) -> int:
    step = definition.parse_config(config).tick_step
    return days * (DAY // step)


def run(store, *, config=None, days=10, workload=None, restart=False, job_id="product-usage"):
    config = {} if config is None else config
    current = job(store, job_id)
    state = current.initialize(config, workload=workload)
    for index in range(ticks(config, days)):
        if restart:
            current = job(store, job_id)
        current.run_trigger(trigger_id=f"t{index}")
    return current, state.bootstrap_state


def data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def transitions(store, entity_id: str) -> list[tuple[str, object]]:
    return [(e.payload["trigger"], e.occurred_at) for e in store.events()
            if e.name == "entity.state_transition" and e.entity_id == entity_id]


HOUR = timedelta(hours=1)


def runtime(store, *, config=None, job_id: str = "product-usage"):
    """An engine and backend at the job's committed position, for direct commands."""
    position = store.simulation_position(owner_id=job_id)
    parsed = definition.parse_config(config)
    _, engine = definition.build_runtime(store, parsed, position.logical_time, position.logical_tick,
                                         job_id)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    return engine, backend, parsed


def advance(current, start: int, count: int) -> None:
    for index in range(start, start + count):
        current.run_trigger(trigger_id=f"t{index}")
