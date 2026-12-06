"""Shared helpers of the Marketing funnel tests (#733)."""

from __future__ import annotations

from sose.backends.simpy import SimPyBackend
from sose.examples.marketing_funnel.definition import definition
from sose.examples.marketing_funnel.foundation import DAY
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 30.0, "per": "P1D"},
    "horizon": {"until": "P3D"},
    "attributes": {"session_minutes": {"kind": "uniform", "low": 2, "high": 20},
                   "source": {"kind": "categorical",
                              "weights": {"paid_search_spring": 3.0, "direct": 1.0}}},
    "decisions": {"conversion": {"convert_lead": 0.4, "convert_signup": 0.1, "leave": 0.5}},
}


def job(store, job_id: str = "marketing-funnel") -> SimulationJob:
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def ticks(config: dict, days: int) -> int:
    return days * (DAY // definition.parse_config(config).tick_step)


def run(store, *, config=None, days=10, workload=None, restart=False, job_id="marketing-funnel"):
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


def runtime(store, *, config=None, job_id: str = "marketing-funnel"):
    """An engine at the job's committed position, for direct business commands."""
    position = store.simulation_position(owner_id=job_id)
    parsed = definition.parse_config(config)
    _, engine = definition.build_runtime(store, parsed, position.logical_time, position.logical_tick,
                                         job_id)
    engine.rebuild_backend(SimPyBackend(origin=position.logical_time))
    return engine, parsed


def advance(current, start: int, count: int) -> None:
    for index in range(start, start + count):
        current.run_trigger(trigger_id=f"t{index}")
