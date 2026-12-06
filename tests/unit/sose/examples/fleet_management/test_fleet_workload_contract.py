"""#772: the Fleet job configuration, request chart, routing and claim derivation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from statemachine.exceptions import TransitionNotAllowed

from sose.domain.entity import Entity
from sose.examples.fleet_management import workload as fleet_workload
from sose.examples.fleet_management import workload_truth as truth
from sose.examples.fleet_management.config import DEFAULT_START_AT
from sose.examples.fleet_management.definition import ENTITY_TYPES, build_runtime, definition
from sose.examples.fleet_management.domain_config import FleetDomainConfig
from sose.examples.fleet_management.factories import fixture_population
from sose.examples.fleet_management.identity import DOMAIN_NAME
from sose.examples.fleet_management.workload_chart import CASE_TYPE, FleetTripRequestChart
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import StatisticalRule
from sose.workload.spec import WorkloadSpec
from sose.workload.support import require_workload_support

POISSON = {"arrival": {"kind": "poisson", "rate": 2, "per": "PT1H"}, "horizon": {"max_cases": 5}}


def test_the_job_config_maps_the_dataset_seed_and_start():
    config = FleetDomainConfig(random_seed=9, population={
        "tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 2, "drivers_per_fleet": 1})
    dataset = config.dataset()
    assert (dataset.seed, dataset.start_at, dataset.profile) == (9, DEFAULT_START_AT, "test")
    assert dataset.population.tenants == 2
    assert FleetDomainConfig().dataset().population.vehicles == 2


@pytest.mark.parametrize("change", [
    {"random_seed": -1}, {"start_at": datetime(2026, 1, 5)}, {"profile": "huge"},
    {"interruption_delay": timedelta(0)},
])
def test_an_invalid_job_config_is_refused(change):
    with pytest.raises(ValidationError):
        FleetDomainConfig(**change)


def test_the_definition_is_opt_in_and_frozen_after_initialization():
    assert definition.name == DOMAIN_NAME == "fleet_management"
    assert definition.runtime_mutable_fields == frozenset()
    assert definition.reconcile_tick is None and definition.workload is not None
    assert {entry.name for entry in ENTITY_TYPES} >= {"fleet_vehicle", "fleet_trip", "work_order"}
    with pytest.raises(ValueError, match="bootstrap-only.*random_seed"):
        definition.validate_runtime_config_change(FleetDomainConfig(),
                                                  FleetDomainConfig(random_seed=1))
    context, engine = build_runtime(MemoryPersistence(), FleetDomainConfig(), DEFAULT_START_AT,
                                    3, "owner")
    assert (context.clock.tick, engine.owner_id) == (3, "owner")
    assert engine.registry.supports("work_order")


def test_the_workload_accepts_no_weight_override_and_no_attribute():
    require_workload_support(definition, WorkloadSpec.model_validate(POISSON))
    assert definition.workload.decision_points == {}
    with pytest.raises(ValueError, match="no decision point"):
        require_workload_support(definition, WorkloadSpec.model_validate(
            {**POISSON, "decisions": {"trip_progress": {"complete": 1.0}}}))
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        require_workload_support(definition, WorkloadSpec.model_validate(
            {**POISSON, "attributes": {"tenant": {"kind": "constant", "value": "x"}}}))


def _request(state="pending"):
    now = datetime(2026, 1, 5, tzinfo=UTC)
    return Entity(id="r", entity_type=CASE_TYPE, state=state, attributes={},
                  created_at=now, updated_at=now)


def test_the_request_chart_records_its_trip_only_when_named():
    request = _request("waiting")
    chart = FleetTripRequestChart(model=request, state_field="state")
    with pytest.raises(TransitionNotAllowed):
        chart.send("dispatch", tenant_id="t", vehicle_id="v")
    chart.send("dispatch", tenant_id="t", vehicle_id="v", trip_id="trip")
    assert request.attributes == {"tenant_id": "t", "vehicle_id": "v", "trip_id": "trip"}
    policy = FleetTripRequestChart.sose_transition_policy
    assert not any(policy.is_probabilistically_eligible(e)
                   for e in ("arrive", "dispatch", "serve", "fail"))


def test_routing_follows_the_index_over_the_staffed_vehicles():
    config = FleetDomainConfig(population={
        "tenants": 2, "fleets_per_tenant": 1, "vehicles_per_fleet": 3, "drivers_per_fleet": 2})
    slots = fleet_workload.staffed_vehicles(config)
    _, population = fixture_population(42, tenants=2, vehicles_per_fleet=3, drivers_per_fleet=2)
    assert [s.vehicle_id for s in slots] == [
        v.entity_id for t in population.tenants for v in t.vehicles[:2]]
    assert len({s.assignment_id for s in slots}) == 4
    assert fleet_workload.route(slots, 0) == (slots[0], 0)
    assert fleet_workload.route(slots, 9) == (slots[1], 2)


def test_a_population_without_a_staffed_vehicle_cannot_serve_requests(monkeypatch):
    monkeypatch.setattr(fleet_workload, "staffed_vehicles", lambda config: ())
    with pytest.raises(ValueError, match="no staffed vehicle"):
        fleet_workload.reconcile_cases(None, None, None, FleetDomainConfig(), (), None)


def test_branch_shares_are_normalized_over_the_enabled_candidates():
    progress, interruption, triage = truth.BRANCHES
    assert truth.expected_shares(progress, progress.point.candidates) == {
        "complete": pytest.approx(0.9), "interrupt": pytest.approx(0.1)}
    assert truth.expected_shares(interruption, interruption.point.candidates) == {
        "abort": pytest.approx(0.2), "resume": pytest.approx(0.8)}
    enabled = triage.point.candidates - {"write_off"}
    assert truth.expected_shares(triage, enabled) == {
        "clear_fault": pytest.approx(0.55 / 0.95),
        "request_maintenance": pytest.approx(0.40 / 0.95), "write_off": 0.0}


def test_a_triage_without_an_open_assignment_has_no_eligible_share(monkeypatch):
    _, _, triage = truth.BRANCHES
    monkeypatch.setattr(truth, "_assignment_open", lambda persistence, event: False)
    assert truth.enabled_candidates(None, triage, ["decision"]) == (None, truth.UNGUARDED_TRIAGE)
    assert truth.enabled_candidates(None, triage, []) == (
        triage.point.candidates - {"write_off"}, None)


def test_claims_without_enough_decisions_are_ineligible_not_failed():
    results = truth.branch_results(MemoryPersistence(), StatisticalRule(), ("empty store",))
    assert len(results) == 7
    assert all(result.passed is None for result in results)
    reasons = {result.claim.claim.claim_id.rsplit(".", 2)[-2]: result.detail for result in results}
    assert reasons["fault_triage"] == "no decision observed"
    assert "below the minimum" in reasons["trip_progress"]
    assert truth.failed(results) == []


def test_a_pending_request_waits_for_its_arrival():
    assert fleet_workload.STEPS["pending"](None, _request()) is False


def test_an_unguarded_triage_makes_every_triage_share_ineligible(monkeypatch):
    class Decision:
        payload = {"trigger": "clear_fault"}

    _, _, triage = truth.BRANCHES
    monkeypatch.setattr(truth, "_decisions", lambda persistence, branch: (
        [Decision()] * 40 if branch is triage else []))
    monkeypatch.setattr(truth, "_assignment_open", lambda persistence, event: False)
    results = [r for r in truth.branch_results(None, StatisticalRule(), ("fake",))
               if ".fault_triage." in r.claim.claim.claim_id]
    assert {r.detail for r in results} == {truth.UNGUARDED_TRIAGE}
    assert all(r.passed is None and r.claim.sample_size == 40 for r in results)
