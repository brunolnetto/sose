"""#736: workload mode on the Security Operations reference (threats contending for analysts)."""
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
from sose.examples.security_operations import lifecycle, workload
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import SecurityOperationsConfig
from sose.examples.security_operations.ground_truth import assess_security_job, security_claims
from sose.examples.security_operations.invariants import check_job
from sose.examples.security_operations.workload import threat_attributes
from sose.examples.security_operations.workload_chart import CASE_TYPE
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.workload import decisions as decisions_module
from sose.workload.ground_truth import assess_job
from sose.workload.observation import observe_job

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get(v.DOMAIN_NAME)
CONFIG = {"analysts": 2, "tick_step": "PT2H", "threats": []}  # canonical cases are unused
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 6, "per": "P1D"},
    "horizon": {"until": "P16D"},
    "attributes": {
        "asset": {"kind": "categorical", "weights": {"laptop": 0.6, "server": 0.3, "cloud": 0.1}},
        "containment_action": {"kind": "categorical", "weights": {
            "isolate_host": 0.5, "disable_account": 0.3, "block_indicator": 0.2}},
    },
}
SMALL = {**WORKLOAD, "horizon": {"max_cases": 30}}
TRIGGERS = 12 * 18  # two-hour ticks: eighteen days
SHORT = 12 * 8
POINTS = ("alerting", "hunt", "triage")


def _job(store, job_id="secops-wl", definition=DEFINITION):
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
                        if r.resource_name == v.ANALYST_RESOURCE))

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


def test_every_threat_begins_at_its_arrival_and_is_observed_only_through_detections():
    store, _, _ = _default()
    cases = {c.id: c for c in _of(store, CASE_TYPE)}
    assert len(cases) > 70
    arrivals = [e for e in _transitions(store, CASE_TYPE) if e.payload["trigger"] == "arrive"]
    assert len(arrivals) == len(cases)
    assert all(e.occurred_at == datetime.fromisoformat(cases[e.entity_id].attributes["arrived_at"])
               for e in arrivals)
    detections = _of(store, v.DETECTION)
    assert {d.attributes["threat_id"] for d in detections} <= set(cases)
    onset = {e.entity_id: e.occurred_at for e in arrivals}
    assert all(d.created_at > onset[d.attributes["threat_id"]] for d in detections)
    # Workload mode records no configured threat, vulnerability or control.
    types = Counter(e.entity_type for e in store.entities())
    assert types[v.THREAT] == types[v.VULNERABILITY] == types[v.CONTROL] == 0


def test_paths_vary_through_every_decision_and_outcome():
    store, _, _ = _default()
    detections = _of(store, v.DETECTION)
    assert {(d.attributes["source"], d.state) for d in detections} >= {
        ("alert", "confirmed"), ("alert", "dismissed"), ("hunt", "confirmed"), ("hunt", "dismissed")}
    assert max(d.attributes["ordinal"] for d in detections) >= 1  # re-found after a dismissal
    cases = _of(store, CASE_TYPE)
    states = Counter(c.state for c in cases)
    assert states["eradicated"] > 40 and states["active"] > 0
    triggers = _triggers(store, CASE_TYPE)
    assert triggers["alert"] + triggers["evade"] == len(cases)
    assert all(triggers[event] > 0 for event in ("found", "missed", "escalate", "dismiss"))
    incidents = _of(store, v.INCIDENT)
    assert len(incidents) == triggers["escalate"]
    assert {i.attributes.get("containment_action") for i in incidents} == {
        "isolate_host", "disable_account", "block_indicator"}
    assert {c.attributes["asset"] for c in cases} == {"laptop", "server", "cloud"}


def test_the_analyst_pool_is_finite_never_exceeded_and_detections_really_wait():
    store, _, held = _default()
    assert max(held) == CONFIG["analysts"]
    created = {d.id: d.created_at for d in _of(store, v.DETECTION)}
    waits = [e.occurred_at - created[e.entity_id] for e in _transitions(store, v.DETECTION)
             if e.payload["trigger"] == "assign"]
    assert min(waits) == timedelta(0) < max(waits)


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
    assert results["workload.mechanistic.decision.triage.escalate"].claim.claim.expected == 0.85


def test_the_metric_claims_state_what_is_and_is_not_derivable():
    _, job, _ = _default()
    claims = {r.claim.claim.target_name: r for r in assess_security_job(job)}
    assert len(claims) == 8
    contain = claims["security.mean_time_to_contain"]
    assert contain.eligible and contain.passed is True
    assert contain.claim.claim.expected == 6.0 and contain.observed >= 6.0
    ineligible = {name for name, r in claims.items() if not r.eligible}
    assert ineligible == set(claims) - {"security.mean_time_to_contain"}
    assert all(r.passed is None and r.detail for name, r in claims.items() if name in ineligible)
    assert claims["security.mean_time_to_detect"].observed > 0
    assert claims["security.critical_vulnerability_count"].observed == 0


def test_a_contain_bound_above_the_mechanism_fails_its_claim():
    store, job, _ = _default()
    observation = observe_job(job)
    slower = SecurityOperationsConfig(delays={"contain": timedelta(days=3)})
    contain = next(r for r in security_claims(observation, store, slower)
                   if r.claim.claim.target_name == "security.mean_time_to_contain")
    assert contain.passed is False and "below" in contain.detail
    empty = dataclasses.replace(observation, observed_until=observation.start_at + timedelta(hours=1))
    contain = next(r for r in security_claims(empty, store, slower)
                   if r.claim.claim.target_name == "security.mean_time_to_contain")
    assert not contain.eligible and contain.passed is None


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
    namespace = f"secops_wl_{uuid4().hex[:12]}"
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(workload=SMALL, triggers=SHORT, store=continuous)
        expected = _data(continuous)
    finally:
        _close(continuous)
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(workload=SMALL, triggers=31, store=first)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        job = _job(restarted)
        for index in range(31, SHORT):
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


@pytest.mark.parametrize("event", ["assign", "confirm", "dismiss", "contain", "eradicate", "close"])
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
    original = workload.ThreatRun.decide

    def crash(self, case, decision, **kwargs):
        chosen = original(self, case, decision, **kwargs)
        if decision.name == point and not crashed:
            crashed.append(case.id)
            raise RuntimeError("injected crash")
        return chosen

    monkeypatch.setattr(workload.ThreatRun, "decide", crash)
    store = MemoryPersistence()
    _recovered(store, crashed)
    assert _data(store) == _data(clean)


@pytest.mark.parametrize("seed", [1, 7, 2026])
def test_invariants_and_claims_hold_across_a_seed_matrix(seed):
    _, job = _run(workload={**SMALL, "seed": seed}, config={**CONFIG, "random_seed": seed},
                  triggers=SHORT)
    assert check_job(job) == ()
    assert all(r.passed is not False for r in assess_job(job))
    assert all(r.passed is not False for r in assess_security_job(job))


@pytest.mark.parametrize(("decisions", "check"), [
    ({"triage": {"dismiss": 0.0}}, lambda d: all(x.state != "dismissed" for x in d)),
    ({"alerting": {"alert": 0.0}}, lambda d: {x.attributes["source"] for x in d} == {"hunt"}),
    ({"alerting": {"alert": 0.0}, "hunt": {"found": 0.0}}, lambda d: d == []),
])
def test_weight_overrides_force_a_path(decisions, check):
    store, job = _run(workload={**SMALL, "decisions": decisions}, triggers=SHORT)
    assert check(_of(store, v.DETECTION))
    assert _triggers(store, CASE_TYPE)["arrive"] == 30
    assert all(r.passed is not False for r in assess_job(job))
    assert check_job(job) == ()


def test_a_biased_branch_draw_fails_its_frequency_claim(monkeypatch):
    original = decisions_module.draw
    monkeypatch.setattr(decisions_module, "draw", lambda *a, **k: original(*a, **k) * 0.3)
    _, job = _run()
    failed = {r.claim.claim.claim_id for r in assess_job(job) if r.passed is False}
    assert "workload.mechanistic.decision.alerting.alert" in failed


@pytest.mark.parametrize(("attributes", "message"), [
    ({"asset": ""}, "label"),
    ({"technique": 3}, "label"),
    ({"containment_action": "reboot"}, "containment_action"),
])
def test_a_bad_drawn_attribute_is_refused(attributes, message):
    with pytest.raises(ValueError, match=message):
        threat_attributes(attributes)


def test_the_canonical_job_is_byte_identical_with_or_without_workload_support():
    def canonical(definition):
        store = MemoryPersistence()
        job = _job(store, "secops-canonical", definition)
        job.initialize({})
        for index in range(100):
            job.run_tick(trigger_id=f"secops-{index}")
        assert job.state().workload_json is None
        return store

    with_support = canonical(DEFINITION)
    without = canonical(dataclasses.replace(DEFINITION, workload=None))
    assert _data(with_support) == _data(without)
    types = {e.entity_type for e in with_support.entities()}
    assert {v.THREAT, v.DETECTION, v.INCIDENT} <= types and CASE_TYPE not in types


def test_the_domain_stays_out_of_the_builtin_catalog():
    assert v.DOMAIN_NAME in metric_domain_catalog().names()
    assert v.DOMAIN_NAME not in builtin_catalog().names()
    assert SecurityOperationsConfig().threats  # the canonical reference keeps its configured threats


def test_a_sweep_hunts_only_strictly_after_the_onset():
    store, _, _ = _default()
    case = next(c for c in _of(store, CASE_TYPE) if c.attributes.get("alerting") == "evade")
    arrived = datetime.fromisoformat(case.attributes["arrived_at"])
    fresh = dataclasses.replace(case, attributes={**case.attributes, "owed_detections": 0})
    assert workload._huntable(fresh, [], arrived) is False
    assert workload._huntable(fresh, [], arrived + timedelta(hours=1)) is True
