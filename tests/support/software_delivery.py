"""Shared helpers of the Software delivery tests (#735)."""

from __future__ import annotations

from sose.backends.simpy import SimPyBackend
from sose.examples.software_delivery.definition import definition
from sose.examples.software_delivery.invariants import check_all
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 16.0, "per": "P1D"},
    "horizon": {"until": "P2D"},
    "decisions": {"bake": {"pass_bake": 0.6, "fail_bake": 0.4},
                  "rollout": {"complete_rollout": 0.8, "abort_rollout": 0.2},
                  "recovery": {"roll_back": 0.5, "hotfix": 0.5}},
}
WORKLOAD_CONFIG = {"tick_step": "PT1H", "ci_runners": 2, "deploy_slots": 2, "responders": 1,
                   "bake_time": "PT1H"}


def job(store, job_id: str = "software-delivery") -> SimulationJob:
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def run(store, *, config=None, ticks=64, workload=None, restart=False, check=False,
        job_id="software-delivery"):
    """Run ``ticks`` boundaries; with ``check``, every invariant must hold after each one."""
    config = {} if config is None else config
    current = job(store, job_id)
    state = current.initialize(config, workload=workload)
    for index in range(ticks):
        if restart:
            current = job(store, job_id)
        current.run_trigger(trigger_id=f"t{index}")
        if check:
            failures = {name: detail for name, (ok, detail) in check_all(store).items() if not ok}
            assert not failures, (index, failures)
    return current, state.bootstrap_state


def data(store) -> list[str]:
    """Every entity, event and resource record, in a stable order."""
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    reservations = sorted(store.resource_reservations(), key=lambda r: r.request_id)
    demands = sorted(store.resource_demands(), key=lambda d: d.request_id)
    return [dumps(item) for item in (*entities, *events, *reservations, *demands)]


def transitions(store, entity_id: str) -> list[tuple[str, object]]:
    return sorted(((e.payload["trigger"], e.occurred_at) for e in store.events()
                   if e.name == "entity.state_transition" and e.entity_id == entity_id),
                  key=lambda item: item[1])


def states(store, entity_type: str) -> list[str]:
    return sorted(e.state for e in store.entities() if e.entity_type == entity_type)


def by_type(store, entity_type: str):
    return sorted((e for e in store.entities() if e.entity_type == entity_type),
                  key=lambda e: (e.created_at, e.id))


def advance(current, start: int, count: int) -> None:
    for index in range(start, start + count):
        current.run_trigger(trigger_id=f"t{index}")
