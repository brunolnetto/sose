"""#699: ground truth for workload runs (ADR-0003 kinds, ADR-0012 §5)."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from functools import lru_cache

import pytest

import sose.workload.decisions as decisions_module
from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.jobs.runner import SimulationJob
from sose.organizational.domain_reference_ground_truth import GroundTruthKind
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import (
    ClaimResult,
    PopulationClaim,
    StatisticalRule,
    assess_job,
    assess_observation,
    pool_results,
)
from sose.workload.observation import observe_workload
from sose.workload.spec import WorkloadSpec

DEFINITION = builtin_catalog().get("tutorial_job")
POISSON = {"arrival": {"kind": "poisson", "rate": 10.0}, "horizon": {"until": "PT48H"}}
RULE = StatisticalRule()  # z = 4, min_expected = 10, fixed before any run


def _job(workload=POISSON, *, seed=1701, triggers=8, store=None):
    store = store or MemoryPersistence()
    job = SimulationJob(job_id="wl", definition=DEFINITION, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"random_seed": seed, "tick_step": timedelta(hours=6)}, workload=workload)
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


@lru_cache(maxsize=1)
def _default_job():
    """One shared run for the tests that only read it."""
    return _job()


def _observation(job):
    state = job.state()
    config = DEFINITION.config_model.model_validate_json(state.config_json)
    return observe_workload(job.persistence, owner_id=job.job_id, domain="tutorial_job",
                            spec=WorkloadSpec.model_validate_json(state.workload_json),
                            support=DEFINITION.workload, start_at=config.start_at,
                            observed_until=state.logical_time)


def _by_id(results):
    return {r.claim.claim.claim_id: r for r in results}


def _failed(results):
    return sorted(r.claim.claim.claim_id for r in results if r.passed is False)


def test_every_eligible_claim_holds_across_a_seed_sample():
    runs = [assess_job(_job(seed=seed)) for seed in range(10)]
    pooled = pool_results(runs)
    assert {claim_id: p.failed for claim_id, p in pooled.items() if p.failed} == {}
    assert pooled["workload.invariant.arrival_replay"].passed == 10
    assert pooled["workload.mechanistic.arrival_count"].passed == 10
    assert pooled["workload.mechanistic.decision.admission.cancel"].passed == 10
    assert pooled["workload.mechanistic.offered_load"].ineligible == 10


def test_claims_carry_kind_target_expectation_rule_and_provenance():
    results = _by_id(assess_job(_default_job()))
    count = results["workload.mechanistic.arrival_count"].claim
    assert count.claim.kind is GroundTruthKind.MECHANISTIC and count.unit == "cases"
    assert count.claim.expected == pytest.approx(480.0)
    assert count.claim.comparison_rule.tolerance == pytest.approx(4 * 480 ** 0.5)
    assert any("workload seed" in entry for entry in count.claim.provenance)
    invariant = results["workload.invariant.transition_precedence"].claim.claim
    assert invariant.kind is GroundTruthKind.INVARIANT and invariant.expected is True


def test_the_tolerance_depends_on_the_sample_size_not_on_the_observed_share():
    observation = _observation(_default_job())
    shifted = replace(observation, decisions={"admission": {
        "cancel": observation.decisions["admission"]["cancel"] + 40,
        "start": observation.decisions["admission"]["start"] - 40,
    }})
    first = _by_id(assess_observation(observation))["workload.mechanistic.decision.admission.cancel"]
    second = _by_id(assess_observation(shifted))["workload.mechanistic.decision.admission.cancel"]
    assert first.claim.claim.claim_hash == second.claim.claim.claim_hash
    assert first.passed and second.passed is False


def test_deterministic_arrivals_and_forced_paths_are_exact_claims():
    job = _job({"arrival": {"kind": "deterministic", "interval": "PT30M"}, "horizon": {"max_cases": 60},
                "decisions": {"admission": {"cancel": 0.0}}})
    results = _by_id(assess_job(job))
    assert results["workload.mechanistic.arrival_count"].claim.claim.expected == 60
    assert results["workload.mechanistic.arrival_count"].passed
    cancel = results["workload.mechanistic.decision.admission.cancel"]
    assert (cancel.claim.claim.expected, cancel.observed, cancel.passed) == (0.0, 0.0, True)
    assert results["workload.mechanistic.decision.admission.start"].observed == 1.0


@pytest.mark.parametrize("workload, claim_id, reason", [
    ({"arrival": {"kind": "poisson", "rate": 1.0}, "horizon": {"until": "PT4H"}},
     "workload.mechanistic.arrival_count", "below the minimum"),
    ({"arrival": {"kind": "poisson", "rate": 20.0}, "horizon": {"max_cases": 100}},
     "workload.mechanistic.arrival_count", "max_cases 100 can bind"),
    ({"arrival": {"kind": "deterministic", "interval": "PT1H"}, "horizon": {"max_cases": 20}},
     "workload.mechanistic.decision.admission.cancel", "below the minimum"),
])
def test_claims_without_enough_evidence_are_ineligible_not_failed(workload, claim_id, reason):
    result = _by_id(assess_job(_job(workload)))[claim_id]
    assert result.eligible is False and result.passed is None and reason in result.detail


def test_a_point_whose_candidates_may_be_disabled_has_no_frequency_ground_truth(monkeypatch):
    point = DEFINITION.workload.decision_points["admission"]
    support = replace(DEFINITION.workload,
                      decision_points={"admission": replace(point, always_enabled=False)})
    observation = replace(_observation(_default_job()), support=support)
    result = _by_id(assess_observation(observation))["workload.mechanistic.decision.admission.cancel"]
    assert result.passed is None and "may be disabled" in result.detail


# -- mutants -------------------------------------------------------------------

def _mutate_case(observation, index, **changes):
    cases = list(observation.cases)
    cases[index] = replace(cases[index], **changes)
    return replace(observation, cases=tuple(cases))


def test_a_lost_arrival_breaks_conservation_and_precedence():
    observation = _observation(_default_job())
    mutant = _mutate_case(observation, 3, transitions=observation.cases[3].transitions[1:])
    assert _failed(assess_observation(mutant)) == [
        "workload.invariant.arrival_conservation", "workload.invariant.transition_precedence",
    ]


def test_a_wrong_predecessor_breaks_precedence():
    observation = _observation(_default_job())
    first, *rest = observation.cases[5].transitions
    forged = replace(first, payload={**first.payload, "from_state": "queued"})
    assert _failed(assess_observation(_mutate_case(observation, 5, transitions=(forged, *rest)))) == [
        "workload.invariant.transition_precedence",
    ]


def test_a_shifted_arrival_or_a_missing_case_breaks_replay_and_continuity():
    observation = _observation(_default_job())
    entity = observation.cases[7].entity
    moved = replace(entity, attributes={**entity.attributes, "arrived_at": "2000-01-01T00:00:00+00:00"})
    assert "workload.invariant.arrival_replay" in _failed(
        assess_observation(_mutate_case(observation, 7, entity=moved)))
    assert "workload.invariant.index_continuity" in _failed(
        assess_observation(_mutate_case(observation, 7, entity=None)))


def test_cases_beyond_the_horizon_break_it():
    observation = _observation(_default_job())
    tight = observation.spec.model_copy(update={"horizon": observation.spec.horizon.model_copy(
        update={"max_cases": 10})})
    assert "workload.invariant.horizon" in _failed(assess_observation(replace(observation, spec=tight)))


def test_a_biased_decision_draw_is_detected(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    assert _failed(assess_job(_job())) == [
        "workload.mechanistic.decision.admission.cancel", "workload.mechanistic.decision.admission.start",
    ]


# -- reporting rules ------------------------------------------------------------

def test_pooling_refuses_incomparable_claims():
    (result, *_) = assess_job(_default_job())
    other = ClaimResult(PopulationClaim(result.claim.claim, unit="seconds"), observed=True, passed=True)
    with pytest.raises(ValueError, match="not comparable"):
        pool_results([[result], [other]])


@pytest.mark.parametrize("kwargs", [{"z": 0}, {"z": float("inf")}, {"min_expected": 0}])
def test_a_statistical_rule_must_be_positive_and_finite(kwargs):
    with pytest.raises(ValueError):
        StatisticalRule(**kwargs)


def test_only_workload_jobs_are_assessed():
    store = MemoryPersistence()
    job = SimulationJob(job_id="canonical", definition=DEFINITION, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    with pytest.raises(ValueError, match="not a workload job"):
        assess_job(job)


def test_dynamic_weights_and_unobserved_forced_paths_are_ineligible(monkeypatch):
    from sose.examples.tutorial_job.workload import TutorialWorkloadJobChart
    from sose.probability.policy import TransitionPolicy

    observation = _observation(_default_job())
    monkeypatch.setattr(TutorialWorkloadJobChart, "sose_transition_policy",
                        TransitionPolicy({"start": lambda evaluation: 0.9, "cancel": 0.1}))
    result = _by_id(assess_observation(observation))["workload.mechanistic.decision.admission.cancel"]
    assert result.passed is None and "dynamic" in result.detail
    monkeypatch.undo()
    forced = replace(observation, spec=observation.spec.model_copy(update={"decisions": {"admission": {"cancel": 0.0}}}),
                     decisions={"admission": {"cancel": 0, "start": 0}})
    result = _by_id(assess_observation(forced))["workload.mechanistic.decision.admission.cancel"]
    assert result.passed is None and "no decision observed" in result.detail


def test_index_illegal_edge_stored_state_and_late_arrival_mutants_are_detected():
    observation = _observation(_default_job())
    case = observation.cases[2]
    renumbered = replace(case.entity, attributes={**case.entity.attributes, "workload_index": 99})
    assert "workload.invariant.index_continuity" in _failed(
        assess_observation(_mutate_case(observation, 2, entity=renumbered)))
    first, *rest = case.transitions
    illegal = replace(first, payload={**first.payload, "to_state": "completed"})
    assert "workload.invariant.transition_precedence" in _failed(
        assess_observation(_mutate_case(observation, 2, transitions=(illegal, *rest))))
    restored = replace(case.entity, state="pending")
    assert "workload.invariant.transition_precedence" in _failed(
        assess_observation(_mutate_case(observation, 2, entity=restored)))
    early = observation.spec.model_copy(update={"horizon": observation.spec.horizon.model_copy(
        update={"until": timedelta(hours=1)})})
    assert "workload.invariant.horizon" in _failed(assess_observation(replace(observation, spec=early)))
    arrival = next(e for e in case.transitions if e.payload["trigger"] == "arrive")
    moved = replace(arrival, occurred_at=arrival.occurred_at + timedelta(seconds=1))
    transitions = tuple(moved if e is arrival else e for e in case.transitions)
    assert "workload.invariant.arrival_replay" in _failed(
        assess_observation(_mutate_case(observation, 2, transitions=transitions)))


def test_unbounded_horizon_holds_trivially():
    observation = _observation(_default_job())
    unbounded = replace(observation, spec=observation.spec.model_copy(update={"horizon": None}))
    from sose.workload.invariants import CHECKS

    horizon = next(check for check in CHECKS if check.name == "horizon")
    assert horizon.evaluate(unbounded) == (True, None)
