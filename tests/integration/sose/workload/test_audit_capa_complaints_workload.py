"""#738: workload mode on the Audit, CAPA and complaints reference (complaints contending for engineers)."""
from __future__ import annotations

import dataclasses
import os
from collections import Counter
from datetime import datetime, timedelta
from functools import lru_cache
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.audit_capa_complaints import lifecycle, workload
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import AuditCapaComplaintsConfig
from sose.examples.audit_capa_complaints.ground_truth import (
    assess_quality_job,
    checks_allowed,
    quality_claims,
)
from sose.examples.audit_capa_complaints.invariants import check_job
from sose.examples.audit_capa_complaints.workload import complaint_attributes
from sose.examples.audit_capa_complaints.workload_chart import CASE_TYPE
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload.ground_truth import assess_job
from sose.workload.observation import observe_job

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get(v.DOMAIN_NAME)
CONFIG = {"engineers": 3, "audits": [], "complaints": []}  # canonical cases are unused
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 1.2, "per": "P1D"},
    "horizon": {"until": "P100D"},
    "attributes": {
        "product": {"kind": "categorical", "weights": {"valve-a": 0.6, "pump-b": 0.4}},
        "channel": {"kind": "constant", "value": "portal"},
    },
}
SMALL = {**WORKLOAD, "horizon": {"max_cases": 30}}
TRIGGERS = 130  # daily ticks: the horizon plus time for the last CAPAs to close
SHORT = 50
POINTS = ("verdict", "action", "effectiveness")
ON_TIME = "quality.corrective_action_on_time_rate"
COMPLAINTS = "quality.customer_complaint_rate"
NONCONFORMITY = "quality.audit_nonconformity_rate"


def _job(store, job_id="acc-wl", definition=DEFINITION):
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
    held = []

    def snapshot(store):
        held.append(sum(1 for r in store.resource_reservations()
                        if r.resource_name == v.ENGINEER_RESOURCE))

    store, job = _run(each_tick=snapshot)
    return store, job, held


def _of(store, entity_type):
    return [e for e in store.entities() if e.entity_type == entity_type]


def _transitions(store, entity_type=None):
    return sorted((e for e in store.events() if e.name == "entity.state_transition"
                   and entity_type in (None, e.entity_type)), key=lambda e: e.occurred_at)


def _triggers(store, entity_type) -> Counter:
    return Counter(e.payload["trigger"] for e in _transitions(store, entity_type))


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def test_every_complaint_is_received_at_its_arrival_and_its_capa_answers_it():
    store, _, _ = _default()
    cases = {c.id: c for c in _of(store, CASE_TYPE)}
    assert len(cases) > 50
    arrivals = [e for e in _transitions(store, CASE_TYPE) if e.payload["trigger"] == "arrive"]
    assert len(arrivals) == len(cases)
    assert all(e.occurred_at == datetime.fromisoformat(cases[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    assert all(c.attributes["owner_id"] == "acc-wl" for c in cases.values())
    capas = _of(store, v.CAPA)
    assert {c.attributes["source_id"] for c in capas} <= set(cases)
    assert all(cases[c.attributes["source_id"]].attributes["capa_id"] == c.id for c in capas)
    # Workload mode records no audit, finding or configured complaint.
    types = Counter(e.entity_type for e in store.entities())
    assert types[v.AUDIT] == types[v.FINDING] == types[v.COMPLAINT] == 0


def test_paths_vary_through_every_decision_and_outcome():
    store, _, _ = _default()
    cases = _of(store, CASE_TYPE)
    assert Counter(c.attributes.get("resolution") for c in cases if c.state == "closed").keys() >= {
        "response_sent", "corrected", "capa_closed"}
    assert {c.attributes["product"] for c in cases} == {"valve-a", "pump-b"}
    assert {c.attributes["channel"] for c in cases} == {"portal"}
    triggers = _triggers(store, CASE_TYPE)
    assert all(triggers[event] > 0 for event in ("uphold", "reject", "raise_capa", "correct",
                                                 "effective", "ineffective"))
    assert triggers["uphold"] == triggers["substantiate"] and triggers["reject"] == triggers["dismiss"]
    assert triggers["raise_capa"] == len(_of(store, v.CAPA))
    assert triggers["ineffective"] == _triggers(store, v.CAPA)["reopen"] > 0


def test_the_engineer_pool_is_finite_never_exceeded_and_complaints_really_wait():
    store, _, held = _default()
    assert max(held) == CONFIG["engineers"]
    arrived = {e.entity_id: e.occurred_at for e in _transitions(store, CASE_TYPE)
               if e.payload["trigger"] == "arrive"}
    waits = [e.occurred_at - arrived[e.entity_id] for e in _transitions(store, CASE_TYPE)
             if e.payload["trigger"] == "assign"]
    # Screening takes one day and steps fall on daily boundaries: without contention a
    # complaint is assigned within two days of its arrival.
    assert min(waits) >= timedelta(days=1)
    assert max(waits) > timedelta(days=2)


def test_domain_invariants_hold():
    _, job, _ = _default()
    assert check_job(job) == ()


def test_eligible_claims_hold():
    _, job, _ = _default()
    results = {r.claim.claim.claim_id: r for r in assess_job(job)}
    assert all(r.passed is not False for r in results.values())
    eligible = {claim for claim, r in results.items() if r.eligible}
    for point in POINTS:
        assert {c for c in eligible if c.startswith(f"workload.mechanistic.decision.{point}.")}
    assert "workload.mechanistic.arrival_count" in eligible
    assert results["workload.mechanistic.decision.verdict.uphold"].claim.claim.expected == 0.6


def test_the_metric_claims_state_what_is_and_is_not_derivable():
    _, job, _ = _default()
    claims = {r.claim.claim.target_name: r for r in assess_quality_job(job)}
    assert set(claims) == {ON_TIME, COMPLAINTS, NONCONFORMITY}
    for name in (ON_TIME, COMPLAINTS):
        assert claims[name].eligible and claims[name].passed is True, claims[name].detail
    assert 0 < claims[ON_TIME].observed < 1  # some CAPAs fail a check and are late
    assert claims[COMPLAINTS].observed > 0
    nonconformity = claims[NONCONFORMITY]
    assert not nonconformity.eligible and nonconformity.passed is None
    assert nonconformity.observed is None and "no audit" in nonconformity.detail


def test_a_claim_from_another_mechanism_fails():
    store, job, _ = _default()
    observation = observe_job(job)
    config = AuditCapaComplaintsConfig.model_validate(CONFIG)
    assert checks_allowed(config) == 1  # (15 - 3) // (4 + 3): no failed check is affordable
    generous = config.model_copy(update={"allowance": config.allowance.model_copy(
        update={"complaint": timedelta(days=30)})})
    assert checks_allowed(generous) == 3
    by_name = {r.claim.claim.target_name: r for r in quality_claims(observation, store, generous)}
    assert by_name[ON_TIME].passed is False and "expected" in by_name[ON_TIME].detail
    # An arrival the metric did not count as a complaint (here: one dropped from the
    # driver's record) makes the exact complaint-rate claim fail.
    fewer = dataclasses.replace(observation, cases=observation.cases[:-1])
    by_name = {r.claim.claim.target_name: r for r in quality_claims(fewer, store, config)}
    assert by_name[COMPLAINTS].passed is False
    tight = config.model_copy(update={"allowance": config.allowance.model_copy(
        update={"complaint": timedelta(days=2)})})
    assert checks_allowed(tight) == 0


def test_claims_without_a_population_or_an_input_are_ineligible():
    store, job, _ = _default()
    observation = observe_job(job)
    config = AuditCapaComplaintsConfig.model_validate({**CONFIG, "delivered_units_per_day": None})
    early = dataclasses.replace(observation, observed_until=observation.start_at + timedelta(days=3))
    by_name = {r.claim.claim.target_name: r for r in quality_claims(early, store, config)}
    assert not by_name[ON_TIME].eligible and by_name[ON_TIME].passed is None
    assert not by_name[COMPLAINTS].eligible and "delivered_units_per_day" in by_name[COMPLAINTS].detail


def test_a_run_is_deterministic_by_seed():
    store, _, _ = _default()
    again, _ = _run()
    assert _data(store) == _data(again)
    small, _ = _run(workload=SMALL, triggers=SHORT)
    other, _ = _run(workload={**SMALL, "seed": 7}, triggers=SHORT)
    assert _data(other) != _data(small)


def test_a_restarted_job_ends_as_an_uninterrupted_one_in_memory():
    store, _ = _run(workload=SMALL, triggers=SHORT)
    restarted, _ = _run(workload=SMALL, triggers=SHORT, restart=True)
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
    namespace = f"acc_wl_{uuid4().hex[:12]}"
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(workload=SMALL, triggers=SHORT, store=continuous)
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
        for index in range(17, SHORT):
            job.run_trigger(trigger_id=f"t{index}")
        assert _data(restarted) == expected
        assert check_job(job) == ()
        replayed = _job(restarted).run_trigger(trigger_id=f"t{SHORT - 1}")
        assert replayed.end_tick == SHORT
        assert _data(restarted) == expected
    finally:
        _close(restarted)


def _recovered(store, crashed, workload=SMALL):
    _job(store).initialize(CONFIG, workload=workload)
    for index in range(SHORT):
        try:
            _job(store).run_trigger(trigger_id=f"t{index}")
        except RuntimeError:
            _job(store).run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed


@pytest.mark.parametrize("event", ["assign", "substantiate", "dismiss", "close", "approve_plan",
                                   "submit", "reopen", "confirm_effective"])
def test_a_crash_after_a_transition_recovers_to_the_same_run(monkeypatch, event):
    clean, _ = _run(workload=SMALL, triggers=SHORT)
    crashed: list[str] = []
    original = lifecycle.dispatch

    def crash(engine, entity, name, **payload):
        result = original(engine, entity, name, **payload)
        if name == event and not crashed:
            crashed.append(entity.id)
            raise RuntimeError("injected crash")
        return result

    monkeypatch.setattr(lifecycle, "dispatch", crash)
    store = MemoryPersistence()
    _recovered(store, crashed)
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("point", POINTS)
def test_a_crash_after_a_decision_recovers_to_the_same_run(monkeypatch, point):
    clean, _ = _run(workload=SMALL, triggers=SHORT)
    crashed: list[str] = []
    original = workload.ComplaintRun.decide

    def crash(self, case, decision, **kwargs):
        chosen = original(self, case, decision, **kwargs)
        if decision.name == point and not crashed:
            crashed.append(case.id)
            raise RuntimeError("injected crash")
        return chosen

    monkeypatch.setattr(workload.ComplaintRun, "decide", crash)
    store = MemoryPersistence()
    _recovered(store, crashed)
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("seed", [1, 7, 2026])
def test_invariants_and_claims_hold_across_a_seed_matrix(seed):
    _, job = _run(workload={**SMALL, "seed": seed}, config={**CONFIG, "random_seed": seed},
                  triggers=SHORT)
    assert check_job(job) == ()
    assert all(r.passed is not False for r in assess_job(job))
    assert all(r.passed is not False for r in assess_quality_job(job))


@pytest.mark.parametrize(("decisions", "check"), [
    ({"verdict": {"uphold": 0.0}}, lambda s: _of(s, v.CAPA) == []
     and {c.attributes.get("resolution") for c in _of(s, CASE_TYPE)} <= {"response_sent", None}),
    ({"action": {"raise_capa": 0.0}}, lambda s: _of(s, v.CAPA) == []),
    ({"effectiveness": {"ineffective": 0.0}},
     lambda s: _of(s, v.CAPA) and all(c.attributes["rounds"] == 0 for c in _of(s, v.CAPA))),
])
def test_weight_overrides_force_a_path(decisions, check):
    store, job = _run(workload={**SMALL, "decisions": decisions}, triggers=SHORT)
    assert check(store)
    assert _triggers(store, CASE_TYPE)["arrive"] == 30
    assert all(r.passed is not False for r in assess_job(job))
    assert all(r.passed is not False for r in assess_quality_job(job))
    assert check_job(job) == ()


def test_with_every_check_passing_every_capa_is_on_time():
    _, job = _run(workload={**SMALL, "decisions": {"effectiveness": {"ineffective": 0.0}}},
                  triggers=SHORT)
    claims = {r.claim.claim.target_name: r for r in assess_quality_job(job)}
    assert claims[ON_TIME].observed == 1.0 and claims[ON_TIME].passed is True


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert failed & {"workload.mechanistic.decision.verdict.uphold",
                     "workload.mechanistic.decision.verdict.reject"}


@pytest.mark.parametrize(("attributes", "message"), [
    ({"product": ""}, "label"),
    ({"channel": 3}, "label"),
])
def test_a_bad_drawn_attribute_is_refused(attributes, message):
    with pytest.raises(ValueError, match=message):
        complaint_attributes(attributes)


def test_the_canonical_job_is_byte_identical_with_or_without_workload_support():
    def canonical(definition):
        store = MemoryPersistence()
        job = _job(store, "acc-canonical", definition)
        job.initialize({})
        for index in range(40):
            job.run_tick(trigger_id=f"acc-{index}")
        assert job.state().workload_json is None
        return store

    with_support = canonical(DEFINITION)
    without = canonical(dataclasses.replace(DEFINITION, workload=None))
    assert _data(with_support) == _data(without)
    types = {e.entity_type for e in with_support.entities()}
    assert set(v.ENTITY_TYPES) <= types and CASE_TYPE not in types


def test_the_domain_stays_out_of_the_builtin_catalog():
    assert v.DOMAIN_NAME in metric_domain_catalog().names()
    assert v.DOMAIN_NAME not in builtin_catalog().names()
    assert AuditCapaComplaintsConfig().audits  # the canonical reference keeps its configured audits
