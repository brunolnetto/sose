"""#734: opt-in, seeded workload mode of workforce recruiting and its ground truth."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from functools import lru_cache

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.workload import (
    CASE_TYPE,
    DECISIONS,
    FINAL_STATES,
    WEIGHTS,
    WorkloadApplicationChart,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.statecharts.topology import policy_from_statechart
from sose.workload.ground_truth import assess_job, pool_results

DEFINITION = metric_domain_catalog().get("workforce_recruiting")
WORKLOAD = {"arrival": {"kind": "poisson", "rate": 4.0}, "horizon": {"until": "P4D"}}


def _job(workload=WORKLOAD, *, seed=734, triggers=24):
    job = SimulationJob(job_id="workforce-workload", definition=DEFINITION,
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"random_seed": seed, "tick_step": timedelta(hours=6)}, workload=workload)
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


@lru_cache(maxsize=1)
def _default():
    return _job()


def _cases(job):
    return sorted((e.id, e.state, e.attributes["workload_index"]) for e in
                  job.persistence.entities() if e.entity_type == CASE_TYPE)


def _transitions(job):
    return [(e.entity_id, e.payload["trigger"], e.occurred_at) for e in job.persistence.events()
            if e.name == "entity.state_transition"]


def test_workload_is_opt_in_and_canonical_jobs_never_create_cases():
    job = SimulationJob(job_id="canonical", definition=DEFINITION, persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(10):
        job.run_trigger(trigger_id=f"t{index}")
    assert not [e for e in job.persistence.entities() if e.entity_type == CASE_TYPE]
    assert "workload" not in DEFINITION.config_model.model_fields


def test_every_case_ends_and_the_run_replays_from_its_seed():
    job = _default()
    cases = _cases(job)
    assert len(cases) > 100
    assert {state for _, state, _ in cases} <= FINAL_STATES
    again = _job()
    assert (_cases(again), _transitions(again)) == (cases, _transitions(job))
    other = _job(seed=735)
    assert _transitions(other) != _transitions(job)


def test_every_declared_claim_holds_and_offer_acceptance_is_ground_truth():
    pooled = pool_results(assess_job(_job(seed=seed)) for seed in (1, 2, 3))
    failed = {claim: result for claim, result in pooled.items() if result.failed}
    assert not failed
    for decision, point in DECISIONS.items():
        for event in point.candidates:
            claim = f"workload.mechanistic.decision.{point.name}.{event}"
            assert pooled[claim].passed == 3, (decision, claim)
    assert pooled["workload.mechanistic.arrival_count"].passed == 3
    assert pooled["workload.mechanistic.offered_load"].ineligible == 3


def test_observed_shares_follow_the_declared_weights():
    job = _job(seed=11, workload={**WORKLOAD, "horizon": {"until": "P10D"}}, triggers=48)
    states = Counter(state for _, state, _ in _cases(job))
    resolved = states["hired"] + states["offer_declined"] + states["offer_expired"]
    assert states["hired"] / resolved == pytest.approx(WEIGHTS["accept_offer"], abs=0.08)


def test_only_the_three_recruiting_decisions_are_sampled():
    policy = policy_from_statechart(WorkloadApplicationChart())
    assert set(policy.events) == set(WEIGHTS)
    assert set().union(*(point.candidates for point in DECISIONS.values())) == set(WEIGHTS)
    described = DEFINITION.workload.describe()
    assert described["case_entity_type"] == CASE_TYPE
    assert described["decision_points"]["offer_response"]["weights"]["accept_offer"] == 0.7


def test_decision_overrides_are_accepted_and_unknown_attributes_rejected():
    forced = {**WORKLOAD, "decisions": {"offer_response": {"accept_offer": 1.0,
                                                          "decline_offer": 0.0,
                                                          "expire_offer": 0.0}}}
    states = Counter(state for _, state, _ in _cases(_job(forced)))
    assert states["offer_declined"] == states["offer_expired"] == 0 and states["hired"] > 0
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        _job({**WORKLOAD, "attributes": {"salary": {"kind": "constant", "value": 1}}},
             triggers=0)
