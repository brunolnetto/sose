"""#732: workload mode on the Sales Pipeline reference (deals contending for rep capacity)."""
from __future__ import annotations

import dataclasses
import os
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.sales_pipeline import identity, lifecycle
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import SalesPipelineConfig
from sose.examples.sales_pipeline.workload_chart import CASE_TYPE, TERMINAL_STATES
from sose.examples.sales_pipeline.workload_invariants import (
    check_job,
    delays_respected,
    tick_checks,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload import support as support_module
from sose.workload.ground_truth import assess_job
from sose.workload.observation import observe_job

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get(v.DOMAIN_NAME)
CONFIG = {"rep_capacity": 8}
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6, "per": "P1D"},
    "horizon": {"until": "P20D"},
    "attributes": {
        "amount_minor": {"kind": "uniform", "low": 500_000, "high": 5_000_000},
        "discount_bp": {"kind": "categorical", "weights": {"0": 0.5, "500": 0.3, "1500": 0.2}},
        "loss_reason": {"kind": "categorical",
                        "weights": {"competitor": 0.4, "price": 0.3, "no_decision": 0.3}},
    },
}
SMALL = {**WORKLOAD, "horizon": {"max_cases": 30}}
TRIGGERS = 70
POINTS = ("qualification", "proposal", "negotiation", "close")


def _job(store, job_id="sales-wl", definition=DEFINITION):
    return SimulationJob(job_id=job_id, definition=definition, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(*, workload=WORKLOAD, config=CONFIG, triggers=TRIGGERS, restart=False, each_tick=None,
         store=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config, workload=workload)
    for index in range(triggers):
        if restart:
            job = _job(store)
        job.run_trigger(trigger_id=f"t{index}")
        if each_tick is not None:
            each_tick(store)
    return store, job


@lru_cache(maxsize=1)
def _default():
    snapshots = []

    def snapshot(store):
        snapshots.append((tick_checks(store),
                          Counter(r.resource_name for r in store.resource_reservations())))

    store, job = _run(each_tick=snapshot)
    return store, job, snapshots


def _cases(store):
    return [e for e in store.entities() if e.entity_type == CASE_TYPE]


def _transitions(store, entity_type=CASE_TYPE):
    return sorted((e for e in store.events() if e.entity_type == entity_type
                   and e.name == "entity.state_transition"), key=lambda e: e.occurred_at)


def _triggers(store) -> Counter:
    return Counter(e.payload["trigger"] for e in _transitions(store))


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def test_every_deal_arrives_at_its_time_and_ends_once():
    store, _, _ = _default()
    cases = _cases(store)
    assert len(cases) > 100 and {c.state for c in cases} == set(TERMINAL_STATES)
    by_id = {c.id: c for c in cases}
    arrivals = [e for e in _transitions(store) if e.payload["trigger"] == "arrive"]
    assert len(arrivals) == len(cases)
    assert all(e.occurred_at == datetime.fromisoformat(by_id[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    triggers = _triggers(store)
    assert triggers["win"] + triggers["lose"] + triggers["disqualify"] == len(cases)
    # Workload mode records no configured case: no canonical lead or opportunity.
    types = Counter(e.entity_type for e in store.entities())
    assert types[v.LEAD] == types[v.OPPORTUNITY] == 0
    assert types[v.REP] == 2 and types[v.QUOTA] == 2
    assert types[v.CONTRACT] == types[v.ACCOUNT] == triggers["negotiate"]


def test_paths_vary_through_every_decision_and_outcome():
    store, _, _ = _default()
    lost_from = Counter(e.payload["from_state"] for e in _transitions(store)
                        if e.payload["trigger"] == "lose")
    assert set(lost_from) == {"qualification", "proposal", "negotiation"}
    contracts = Counter(e.state for e in store.entities() if e.entity_type == v.CONTRACT)
    triggers = _triggers(store)
    assert contracts == {"signed": triggers["win"], "withdrawn": lost_from["negotiation"]}
    reasons = {c.attributes.get("loss_reason") for c in _cases(store) if c.state == "closed_lost"}
    assert reasons == {"competitor", "price", "no_decision"}
    assert {c.attributes["rep"] for c in _cases(store)} == {"rep-1", "rep-2"}


def test_contracts_carry_the_drawn_amount_less_its_discount():
    store, _, _ = _default()
    cases = {c.id: c for c in _cases(store)}
    discounts = set()
    for contract in (e for e in store.entities() if e.entity_type == v.CONTRACT):
        deal = cases[contract.attributes["opportunity_id"]].attributes
        discounts.add(deal["discount_bp"])
        assert 500_000 <= deal["amount_minor"] < 5_000_000
        assert contract.attributes["contract_amount_minor"] == (
            deal["amount_minor"] * (10_000 - deal["discount_bp"]) // 10_000)
    assert discounts == {0, 500, 1500}


def test_rep_capacity_is_finite_never_exceeded_and_deals_really_wait():
    store, _, snapshots = _default()
    for checks, _ in snapshots:
        assert all(ok for ok, _ in checks.values()), checks
    assert max(s[1][v.rep_resource("rep-1")] for s in snapshots) == CONFIG["rep_capacity"]
    qualified, waits = {}, []
    for event in _transitions(store):
        if event.payload["trigger"] == "qualify":
            qualified[event.entity_id] = event.occurred_at
        elif event.payload["trigger"] == "convert":
            waits.append(event.occurred_at - qualified.pop(event.entity_id))
    assert min(waits) == timedelta(0) < max(waits)
    assert not list(store.resource_reservations()) and not list(store.resource_demands())


def test_domain_invariants_hold():
    _, job, _ = _default()
    assert check_job(job) == dict.fromkeys(check_job(job), (True, None))


def test_invariants_and_eligible_claims_hold():
    _, job, _ = _default()
    results = {r.claim.claim.claim_id: r for r in assess_job(job)}
    assert all(r.passed is not False for r in results.values())
    eligible = {claim for claim, r in results.items() if r.eligible}
    for point in POINTS:
        assert {c for c in eligible if c.startswith(f"workload.mechanistic.decision.{point}.")}
    assert "workload.mechanistic.arrival_count" in eligible
    offered = results["workload.mechanistic.offered_load"]
    assert not offered.eligible and "no service mechanics" in offered.claim.claim.ineligibility_reason
    assert results["workload.mechanistic.decision.close.win"].claim.claim.expected == 0.5


def test_a_run_is_deterministic_by_seed():
    store, _, _ = _default()
    again, _ = _run()
    assert _data(store) == _data(again)
    other, _ = _run(config={**CONFIG, "random_seed": 7})
    assert _data(other) != _data(store)


def test_a_restarted_job_ends_as_an_uninterrupted_one_in_memory():
    store, _, _ = _default()
    restarted, _ = _run(restart=True)
    assert _data(store) == _data(restarted)


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


DURABLE = [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


@pytest.mark.parametrize("factory", DURABLE)
def test_restart_and_replay_on_a_durable_store(factory, tmp_path):
    namespace = f"sales_wl_{uuid4().hex[:12]}"
    triggers = 50
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(workload=SMALL, triggers=triggers, store=continuous)
        expected = _data(continuous)
    finally:
        _close(continuous)
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(workload=SMALL, triggers=17, store=first)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        job = _job(restarted)
        for index in range(17, triggers):
            job.run_trigger(trigger_id=f"t{index}")
        assert _data(restarted) == expected
        assert all(ok for ok, _ in check_job(job).values()), check_job(job)
        # Replaying a trigger that already ran writes nothing.
        replayed = _job(restarted).run_trigger(trigger_id=f"t{triggers - 1}")
        assert replayed.end_tick == triggers
        assert _data(restarted) == expected
    finally:
        _close(restarted)


def _crashing(original, event, crashed):
    def wrapper(engine, entity, *args, **kwargs):
        result = original(engine, entity, *args, **kwargs)
        name = args[0] if args else getattr(result, "event", None)
        if name == event and not crashed:
            crashed.append(entity.id)
            raise RuntimeError("injected crash")
        return result
    return wrapper


@pytest.mark.parametrize("event", ["work", "convert", "issue", "sign", "withdraw", "win", "lose",
                                   "disqualify"])
def test_a_crash_after_a_transition_recovers_to_the_same_run(monkeypatch, event):
    clean, _ = _run(workload=SMALL, triggers=50)
    crashed: list[str] = []
    monkeypatch.setattr(lifecycle, "dispatch", _crashing(lifecycle.dispatch, event, crashed))
    monkeypatch.setattr(support_module, "dispatch_decision",
                        _crashing(support_module.dispatch_decision, event, crashed))
    store = MemoryPersistence()
    _job(store).initialize(CONFIG, workload=SMALL)
    for index in range(50):
        try:
            _job(store).run_trigger(trigger_id=f"t{index}")
        except RuntimeError:
            _job(store).run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed
    assert _data(store) == _data(clean)


def test_a_crash_between_release_and_settlement_recovers(monkeypatch):
    clean, _ = _run(workload=SMALL, triggers=50)
    crashed: list[str] = []
    original = lifecycle.release_rep

    def release(engine, backend, rep, opportunity):
        released = original(engine, backend, rep, opportunity)
        if not crashed:
            crashed.append(opportunity)
            raise RuntimeError("injected crash")
        return released

    monkeypatch.setattr(lifecycle, "release_rep", release)
    store = MemoryPersistence()
    _job(store).initialize(CONFIG, workload=SMALL)
    for index in range(50):
        try:
            _job(store).run_trigger(trigger_id=f"t{index}")
        except RuntimeError:
            _job(store).run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("seed", [1, 7, 2026])
def test_invariants_hold_across_a_seed_matrix(seed):
    _, job = _run(workload=SMALL, config={**CONFIG, "random_seed": seed}, triggers=50)
    assert all(ok for ok, _ in check_job(job).values()), check_job(job)
    assert all(r.passed is not False for r in assess_job(job))


@pytest.mark.parametrize(("decisions", "absent"), [
    ({"close": {"win": 0.0}}, "win"),
    ({"qualification": {"disqualify": 0.0}}, "disqualify"),
    ({"proposal": {"lose": 0.0}, "negotiation": {"lose": 0.0}, "close": {"lose": 0.0}}, "lose"),
])
def test_weight_overrides_force_a_path(decisions, absent):
    store, job = _run(workload={**SMALL, "decisions": decisions}, triggers=50)
    triggers = _triggers(store)
    assert triggers[absent] == 0 and triggers["arrive"] == 30
    assert all(r.passed is not False for r in assess_job(job))
    assert all(ok for ok, _ in check_job(job).values())


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert "workload.mechanistic.decision.qualification.qualify" in failed


@pytest.mark.parametrize(("state", "change", "detail"), [
    ("closed_won", {"state": "withdrawn"}, "contract signed=False"),
    ("closed_lost", {"state": "sent"}, "with a sent contract"),
    ("closed_won", {"attributes": {"contract_amount_minor": 1}}, "other terms"),
])
def test_a_tampered_contract_breaks_the_outcome_invariant(state, change, detail):
    store, job = _run(workload=SMALL, triggers=50)
    deal = next(c for c in _cases(store) if c.state == state
                and store.entity(v.CONTRACT, identity.contract_id(c.id)) is not None)
    contract = store.entity(v.CONTRACT, identity.contract_id(deal.id))
    contract.state = change.get("state", contract.state)
    contract.attributes.update(change.get("attributes", {}))
    with store.transaction() as uow:
        uow.save_entity(contract)
    ok, found = check_job(job)["outcomes_follow_contracts"]
    assert ok is False and detail in found


def test_a_kept_reservation_breaks_the_release_invariant(monkeypatch):
    monkeypatch.setattr(lifecycle, "release_rep", lambda *args: False)
    _, job = _run(workload=SMALL, triggers=50)
    checks = check_job(job)
    assert checks["released_when_terminal"][0] is False
    assert "still holds rep capacity" in checks["released_when_terminal"][1]


def test_an_early_step_breaks_the_delay_invariant():
    # The run works each deal one day after arrival; checked against a three-day delay.
    _, job = _run(workload=SMALL, triggers=50)
    assert all(ok for ok, _ in check_job(job).values())
    config = SalesPipelineConfig(delays={"work": timedelta(days=3)})
    ok, detail = delays_respected(observe_job(job), config)
    assert ok is False and "work delay" in detail


def test_the_canonical_job_is_byte_identical_with_or_without_workload_support():
    def canonical(definition):
        store = MemoryPersistence()
        job = _job(store, "sales-canonical", definition)
        job.initialize({})
        for index in range(30):
            job.run_tick(trigger_id=f"sales-{index}")
        assert job.state().workload_json is None
        return store

    with_support = canonical(DEFINITION)
    without = canonical(dataclasses.replace(DEFINITION, workload=None))
    assert _data(with_support) == _data(without)
    types = {e.entity_type for e in with_support.entities()}
    assert {v.LEAD, v.OPPORTUNITY, v.CONTRACT} <= types and CASE_TYPE not in types


def test_the_domain_stays_out_of_the_builtin_catalog():
    assert v.DOMAIN_NAME in metric_domain_catalog().names()
    assert v.DOMAIN_NAME not in builtin_catalog().names()
    assert SalesPipelineConfig().cases  # the canonical reference keeps its configured cases
