"""#735: workload mode of the Software delivery domain (ADR-0012, TRD-0007)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.examples.software_delivery import workload as delivery_workload
from sose.examples.software_delivery.config import ORIGIN
from sose.examples.software_delivery.ground_truth import (
    assess_delivery_job,
    expectations,
    rate_result,
)
from sose.examples.software_delivery.identity import (
    CHANGE,
    DEPLOYMENT,
    INCIDENT,
    RELEASE,
    change_id,
)
from sose.examples.software_delivery.workload import (
    CASE_TYPE,
    SoftwareDeliveryWorkloadChangeChart,
)
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import assess_job
from sose.workload.observation import observe_job
from sose.workload.spec import WorkloadSpec
from tests.support.software_delivery import (
    WORKLOAD,
    WORKLOAD_CONFIG,
    data,
    job,
    run,
    states,
    transitions,
)

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 72
HOUR = timedelta(hours=1)


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    current, _ = run(store, config=WORKLOAD_CONFIG, ticks=TICKS, workload=WORKLOAD, check=True)
    return store, current


def _cases(store):
    return sorted((e for e in store.entities() if e.entity_type == CASE_TYPE),
                  key=lambda e: e.attributes["workload_index"])


def test_every_case_submits_its_change_at_the_next_boundary_and_completes(reference):
    store, _ = reference
    cases = _cases(store)
    assert len(cases) > 20 and {case.state for case in cases} == {"completed"}
    for case in cases:
        arrived = datetime.fromisoformat(case.attributes["arrived_at"])
        assert transitions(store, case.id)[0] == ("arrive", arrived)
        submitted = transitions(store, change_id(case.id))[0]
        assert submitted[0] == "submit" and arrived <= submitted[1] < arrived + HOUR
        assert (submitted[1] - ORIGIN) % HOUR == timedelta(0)


def test_paths_vary_through_every_decision_and_reach_every_outcome(reference):
    store, _ = reference
    triggers = {t for case in _cases(store) for t, _ in transitions(store, case.id)}
    assert set(delivery_workload.OUTCOMES) <= triggers
    assert {"stable", "patched", "rolled_back"} <= set(states(store, RELEASE))
    assert {"deployed", "reverted", "abandoned"} <= set(states(store, CHANGE))
    assert {"aborted", "failed", "verified"} <= set(states(store, DEPLOYMENT))
    assert set(states(store, INCIDENT)) == {"restored"}


def test_a_run_is_reproducible_and_equal_when_restarted_at_every_trigger(reference):
    store, _ = reference
    again, restarted = MemoryPersistence(), MemoryPersistence()
    run(again, config=WORKLOAD_CONFIG, ticks=TICKS, workload=WORKLOAD)
    run(restarted, config=WORKLOAD_CONFIG, ticks=TICKS, workload=WORKLOAD, restart=True)
    assert data(again) == data(store)
    assert data(restarted) == data(store)


def test_a_crash_after_a_decision_recovers_without_a_second_decision(reference, monkeypatch):
    store, _ = reference
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(WORKLOAD_CONFIG, workload=WORKLOAD)
    original = delivery_workload.SampledPath._decide
    crashed = []

    def crash_after(self, point, visit):
        event = original(self, point, visit)
        if point.name in {"bake", "recovery"} and len(crashed) < 4 and self.case.id not in crashed:
            crashed.append(self.case.id)
            raise RuntimeError("process died after the decision")
        return event

    monkeypatch.setattr(delivery_workload.SampledPath, "_decide", crash_after)
    for index in range(TICKS):
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(recovered)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    assert len(crashed) == 4
    assert data(recovered) == data(store)


def test_invariants_and_eligible_decision_claims_hold(reference):
    _, current = reference
    results = assess_job(current)
    assert all(r.passed for r in results if r.claim.claim.claim_id.startswith("workload.invariant"))
    assert not [r for r in results if r.passed is False]


def test_change_fail_and_release_success_rates_match_their_mechanistic_expectations():
    store = MemoryPersistence()
    workload = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 40.0, "per": "P1D"},
                "horizon": {"until": "P3D"},
                "decisions": {**WORKLOAD["decisions"],
                              "rollout": {"complete_rollout": 0.7, "abort_rollout": 0.3}}}
    config = {**WORKLOAD_CONFIG, "ci_runners": 4, "deploy_slots": 4, "responders": 3}
    current, _ = run(store, config=config, ticks=5 * 24, workload=workload)
    claims = {r.claim.claim.target_name: r for r in assess_delivery_job(current)}
    expected = {"engineering.change_fail_rate": 0.4,
                "engineering.release_success_rate": (1 - 0.3 ** 2) * (1 - 0.4)}
    for target, p in expected.items():
        result = claims[target]
        assert result.claim.claim.expected == pytest.approx(p), target
        assert result.claim.claim.eligible and result.passed, (target, result.detail)
    others = [r for target, r in claims.items() if target not in expected]
    assert len(others) == 7 and all(r.passed is None and not r.claim.claim.eligible for r in others)
    assert "not derivable" in claims["engineering.error_rate"].detail


def test_a_biased_rate_fails_its_claim(reference):
    _, current = reference
    observation = observe_job(current)
    result = rate_result(observation, "engineering.change_fail_rate", 0.4, (0, 100))
    assert result.passed is False and "observed 0.0000" in result.detail


def test_small_populations_are_ineligible_not_zero(reference):
    _, current = reference
    observation = observe_job(current)
    assert rate_result(observation, "engineering.change_fail_rate", 0.4, (0, 0)).detail == (
        "no unit of this rate concluded in the window")
    small = rate_result(observation, "engineering.change_fail_rate", 0.4, (1, 3))
    assert small.passed is None and "below the minimum" in small.detail


def test_expectations_follow_the_overridden_weights():
    spec = WorkloadSpec.model_validate({**WORKLOAD, "decisions": {
        "bake": {"pass_bake": 1.0, "fail_bake": 3.0}, "rollout": {"complete_rollout": 1.0,
                                                                  "abort_rollout": 1.0}}})
    values = expectations(spec, SoftwareDeliveryWorkloadChangeChart, 3)
    assert values == {"engineering.change_fail_rate": pytest.approx(0.75),
                      "engineering.release_success_rate": pytest.approx((1 - 0.5 ** 3) * 0.25)}


def test_the_canonical_job_is_untouched_and_workload_cases_use_their_own_type(reference):
    store, _ = reference
    canonical = MemoryPersistence()
    run(canonical, ticks=4)
    assert CASE_TYPE not in {e.entity_type for e in canonical.entities()}
    assert {change_id("checkout-retry"), change_id("search-filters")}.isdisjoint(
        {e.id for e in store.entities()})


def test_an_unknown_attribute_or_decision_is_refused():
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        job(MemoryPersistence()).initialize(WORKLOAD_CONFIG, workload={**WORKLOAD, "attributes": {
            "severity": {"kind": "constant", "value": 3}}})
    with pytest.raises(ValueError, match="has no decision point"):
        job(MemoryPersistence()).initialize(WORKLOAD_CONFIG, workload={**WORKLOAD, "decisions": {
            "triage": {"approve_change": 1.0}}})


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "software_delivery_workload.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sdw_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_population_as_memory(tmp_path, factory):
    # Half the reference window keeps the PostgreSQL run short; resources are still contended.
    memory, durable = MemoryPersistence(), factory(tmp_path)
    try:
        run(memory, config=WORKLOAD_CONFIG, ticks=TICKS // 2, workload=WORKLOAD)
        run(durable, config=WORKLOAD_CONFIG, ticks=TICKS // 2, workload=WORKLOAD, restart=True)
        assert len(memory.entities()) > 40
        assert data(durable) == data(memory)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()
