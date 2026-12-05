"""#700: workload mode on the ITSM reference (incident population, agent contention)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from functools import lru_cache

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.itsm.workload import CASE_TYPE, ITSMWorkloadIncidentChart
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload.ground_truth import assess_job

DEFINITION = builtin_catalog().get("itsm")
CONFIG = {"tick_step": "PT15M", "support_agent_capacity": 2}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 4.0},
    "horizon": {"max_cases": 60},
    "attributes": {
        "handle_minutes": {"kind": "uniform", "low": 10, "high": 40},
        "escalation_minutes": {"kind": "constant", "value": 45},
        "severity": {"kind": "categorical", "weights": {"10": 0.2, "50": 0.8}},
    },
}
TRIGGERS = 120


def _job(store, job_id="itsm-wl"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store=None, *, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, restart=False):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
    return store, job


@lru_cache(maxsize=1)
def _default():
    return _run()


def _cases(store):
    return [e for e in store.entities() if e.entity_type == CASE_TYPE]


def _transitions(store):
    return sorted((e for e in store.events() if e.entity_type == CASE_TYPE), key=lambda e: e.occurred_at)


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def test_every_incident_arrives_at_its_time_and_is_closed():
    store, _ = _default()
    cases = _cases(store)
    assert len(cases) == 60 and {c.state for c in cases} == {"closed"}
    arrivals = [e for e in _transitions(store) if e.payload["trigger"] == "arrive"]
    by_id = {c.id: c for c in cases}
    assert all(e.occurred_at == datetime.fromisoformat(by_id[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    assert {c.attributes["severity"] for c in cases} == {"10", "50"}
    # No canonical incident is seeded in workload mode.
    assert not [e for e in store.entities() if e.entity_type == "itsm_incident"]


def test_paths_vary_through_sampled_escalation_and_reopen():
    store, _ = _default()
    triggers = Counter(e.payload["trigger"] for e in _transitions(store))
    assert triggers["escalate"] > 0 and triggers["reopen"] > 0
    # A reopened incident is triaged once but queues for an agent once per round.
    assert triggers["assign"] == triggers["arrive"] + triggers["reopen"]
    assert triggers["resolve"] == triggers["assign"]


def test_agents_are_a_finite_resource_and_incidents_wait_for_them():
    store, _ = _default()
    busy, peak, queued_at, waits = 0, 0, {}, []
    for event in _transitions(store):
        trigger = event.payload["trigger"]
        if trigger in {"triage", "reopen"}:
            queued_at[event.entity_id] = event.occurred_at
        elif trigger == "assign":
            busy += 1
            peak = max(peak, busy)
            waits.append(event.occurred_at - queued_at[event.entity_id])
        elif trigger == "work":
            busy -= 1
    assert peak == CONFIG["support_agent_capacity"]
    assert max(waits).total_seconds() > 0


def test_work_ends_exactly_handle_minutes_after_start():
    store, _ = _default()
    cases = {c.id: c for c in _cases(store)}
    started = {}
    for event in _transitions(store):
        if event.payload["trigger"] == "start":
            started[event.entity_id] = event.occurred_at
        elif event.payload["trigger"] == "work":
            minutes = (event.occurred_at - started[event.entity_id]).total_seconds() / 60
            assert abs(minutes - float(cases[event.entity_id].attributes["handle_minutes"])) < 1e-3


def test_a_run_is_reproducible_and_restart_equivalent():
    store, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(store) == _data(restarted)


def test_invariants_and_eligible_branch_claims_hold():
    _, job = _default()
    results = assess_job(job)
    assert all(r.passed is not False for r in results)
    eligible = {r.claim.claim.claim_id for r in results if r.eligible}
    assert "workload.mechanistic.decision.outcome.escalate" in eligible


def test_weight_overrides_force_a_path():
    workload = {**WORKLOAD, "decisions": {"outcome": {"escalate": 0.0}, "closure": {"reopen": 0.0}}}
    store, job = _run(workload=workload)
    triggers = Counter(e.payload["trigger"] for e in _transitions(store))
    assert triggers["escalate"] == 0 and triggers["reopen"] == 0
    assert all(r.passed is not False for r in assess_job(job))


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert "workload.mechanistic.decision.outcome.escalate" in failed


def test_the_canonical_chart_is_untouched():
    from sose.examples.itsm.statecharts import IncidentChart

    assert "pending" not in {s.id for s in IncidentChart.states}
    assert "pending" in {s.id for s in ITSMWorkloadIncidentChart.states}
    store = MemoryPersistence()
    job = _job(store, "itsm-canonical")
    job.initialize({})
    job.run_trigger(trigger_id="t0")
    assert {e.entity_type for e in store.entities()} >= {"itsm_incident"}
    assert not [e for e in store.entities() if e.entity_type == CASE_TYPE]
