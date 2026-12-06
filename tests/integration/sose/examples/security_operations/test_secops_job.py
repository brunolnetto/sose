"""The canonical Security Operations run as a recurring job, on every OLTP adapter (#736).

Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL:
terminal outcomes, step timing, analyst contention, ground truth kept apart from
observation, invariants, replay, restart and crash equivalence.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.security_operations import identity, lifecycle
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import ORIGIN, SecurityOperationsConfig
from sose.examples.security_operations.history import read_facts
from sose.examples.security_operations.invariants import check_invariants, check_job
from sose.examples.security_operations.reconcile import reconcile
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
JOB = "secops-reference"
TICKS = 192  # eight days of hourly ticks: every configured step has happened
H = timedelta(hours=1)
CONFIG = SecurityOperationsConfig()


def _memory(tmp_path, namespace):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


POSTGRES = pytest.param(_postgres, id="postgres",
                        marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required"))
ALL = [pytest.param(_memory, id="memory"), pytest.param(_sqlite, id="sqlite"), POSTGRES]
DURABLE = [pytest.param(_sqlite, id="sqlite"), POSTGRES]


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


@pytest.fixture(params=ALL)
def store(request, tmp_path):
    persistence = request.param(tmp_path, f"secops_{uuid4().hex[:12]}")
    try:
        yield persistence
    finally:
        _close(persistence)


def _job(store) -> SimulationJob:
    return SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                         persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store, ticks: int = TICKS, start: int = 0) -> SimulationJob:
    job = _job(store)
    job.initialize({})
    for index in range(start, start + ticks):
        job.run_tick(trigger_id=f"secops-{index}")
    return job


def _threat(n: int) -> str:
    return identity.threat_id(JOB, n)


def _detection(n: int, ordinal: int = 0) -> str:
    return identity.detection_id(_threat(n), ordinal)


def _triggers(store, entity_id: str) -> list[tuple[str, object]]:
    return [(event.payload["trigger"], event.occurred_at) for event in sorted(
        (e for e in store.events() if e.name == "entity.state_transition"
         and e.entity_id == entity_id), key=lambda e: e.occurred_at)]


def test_the_reference_run_reaches_every_terminal_outcome(store) -> None:
    job = _run(store)
    threats = [store.entity(v.THREAT, _threat(n)).state for n in range(4)]
    assert threats == ["eradicated", "eradicated", "eradicated", "active"]
    benign = store.entity(v.DETECTION, identity.benign_detection_id(JOB, 0))
    assert (benign.state, benign.attributes["dismissal_reason"]) == ("dismissed", "benign_activity")
    assert store.entity(v.INCIDENT, identity.incident_id(benign.id)) is None
    incidents = [store.entity(v.INCIDENT, identity.incident_id(d))
                 for d in (_detection(0), _detection(1), _detection(2, 1))]
    assert [(i.state, i.attributes["containment_action"]) for i in incidents] == [
        ("closed", "isolate_host"), ("closed", "disable_account"), ("closed", "isolate_host")]
    vulnerabilities = [store.entity(v.VULNERABILITY, identity.vulnerability_id(JOB, n)).state
                       for n in range(4)]
    assert vulnerabilities == ["remediated", "open", "remediated", "risk_accepted"]
    tests = [store.entity(v.CONTROL_TEST, identity.control_test_id(JOB, n)).state for n in range(4)]
    assert tests == ["passed", "failed", "passed", "passed"]
    assert list(store.resource_reservations()) == [] and list(store.resource_demands()) == []
    assert [item.name for item in store.resource_definitions()] == [v.ANALYST_RESOURCE]
    assert check_invariants(store, JOB, CONFIG) == () and check_job(job) == ()


def test_each_step_happens_after_its_configured_delay(store) -> None:
    _run(store)
    assert _triggers(store, _threat(0)) == [
        ("onset", ORIGIN + 3 * H), ("contain", ORIGIN + 15 * H), ("eradicate", ORIGIN + 39 * H)]
    detection = store.entity(v.DETECTION, _detection(0))
    assert (detection.attributes["source"], detection.created_at) == ("alert", ORIGIN + 9 * H)
    assert _triggers(store, detection.id) == [("assign", ORIGIN + 9 * H),
                                              ("confirm", ORIGIN + 11 * H)]
    incident = store.entity(v.INCIDENT, identity.incident_id(detection.id))
    assert incident.created_at == ORIGIN + 11 * H
    assert _triggers(store, incident.id) == [
        ("contain", ORIGIN + 15 * H), ("eradicate", ORIGIN + 39 * H), ("close", ORIGIN + 87 * H)]
    vulnerability = store.entity(v.VULNERABILITY, identity.vulnerability_id(JOB, 0))
    assert vulnerability.created_at == ORIGIN + 12 * H
    assert vulnerability.attributes["sla_due_at"] == (ORIGIN + 60 * H).isoformat()
    assert _triggers(store, vulnerability.id) == [("start_remediation", ORIGIN + 24 * H),
                                                  ("remediate", ORIGIN + 48 * H)]


def test_a_busy_analyst_pool_delays_the_next_triage(store) -> None:
    job = _run(store, ticks=11)  # 20:00: two analysts hold web-01 and the benign alert
    waiting = store.entity(v.DETECTION, _detection(1))
    assert waiting.state == "new" and waiting.created_at == ORIGIN + 11 * H
    assert [d.request_id for d in store.resource_demands()] == [
        identity.analyst_request_id(waiting.id)]
    assert len(list(store.resource_reservations())) == CONFIG.analysts
    for index in range(11, 24):
        job.run_tick(trigger_id=f"secops-{index}")
    freed = _triggers(store, identity.benign_detection_id(JOB, 0))[-1]
    assert freed == ("dismiss", ORIGIN + 12 * H)
    assert _triggers(store, waiting.id)[0] == ("assign", ORIGIN + 12 * H)
    facts = read_facts(store, JOB)
    incident = next(item for item in facts.incidents if item.detection_id == waiting.id)
    # Time to contain includes the hour the detection waited for an analyst.
    assert incident.contained_at - facts.detection(waiting.id).detected_at == 7 * H
    assert check_invariants(store, JOB, CONFIG) == ()


def test_ground_truth_stays_apart_from_what_defenders_observe(store) -> None:
    _run(store)
    # The undetected threat is active from its onset, and nothing observed it.
    assert _triggers(store, _threat(3)) == [("onset", ORIGIN + 30 * H)]
    assert store.entity(v.DETECTION, _detection(3)) is None
    # The hunted threat was dismissed once, then found again by the next sweep.
    first, second = (store.entity(v.DETECTION, _detection(2, n)) for n in (0, 1))
    assert (first.attributes["source"], first.state, first.created_at) == (
        "hunt", "dismissed", ORIGIN + 48 * H)
    assert (second.state, second.created_at) == ("confirmed", ORIGIN + 96 * H)
    facts = read_facts(store, JOB)
    assert facts.onsets[_threat(2)] == ORIGIN + 20 * H
    observed = [e for e in store.entities() if e.entity_type in {v.DETECTION, v.INCIDENT}]
    assert all("onset" not in name for e in observed for name in e.attributes)


def _snapshot(store) -> tuple[list[str], list[str]]:
    entities = sorted(dumps(entity) for entity in store.entities()
                      if entity.entity_type in v.ENTITY_TYPES)
    events = sorted(dumps(event) for event in store.events()
                    if event.entity_type in v.ENTITY_TYPES)
    return entities, events


@pytest.mark.parametrize("factory", DURABLE)
def test_a_restarted_job_ends_as_an_uninterrupted_one(factory, tmp_path) -> None:
    namespace = f"secops_{uuid4().hex[:12]}"
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(continuous)
        expected = _snapshot(continuous)
    finally:
        _close(continuous)
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(first, ticks=50)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        _run(restarted, ticks=TICKS - 50, start=50)
        assert _snapshot(restarted) == expected
        assert check_invariants(restarted, JOB, CONFIG) == ()
    finally:
        _close(restarted)


def test_a_replayed_reconciliation_writes_nothing(store) -> None:
    job = _run(store, ticks=40)
    before = _snapshot(store)
    position = store.simulation_position(owner_id=JOB)
    definition = metric_domain_catalog().get(v.DOMAIN_NAME)
    _, engine = definition.build_runtime(store, CONFIG, position.logical_time,
                                         position.logical_tick, owner_id=JOB)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    reconcile(store, engine, backend, CONFIG, job.state().bootstrap_state)
    assert _snapshot(store) == before
    assert job.run_tick(trigger_id="secops-39").logical_tick == 40
    assert _snapshot(store) == before


def _crashing(original, event, crashed):
    def wrapper(engine, entity, name, **payload):
        result = original(engine, entity, name, **payload)
        if name == event and not crashed:
            crashed.append(entity.id)
            raise RuntimeError("injected crash")
        return result
    return wrapper


def _recovered_run(store) -> None:
    _job(store).initialize({})
    for index in range(TICKS):
        try:
            _job(store).run_tick(trigger_id=f"secops-{index}")
        except RuntimeError:
            _job(store).run_tick(trigger_id=f"secops-{index}", recover=True)


@pytest.mark.parametrize("event", ["onset", "assign", "confirm", "dismiss", "contain", "eradicate",
                                   "close", "start_remediation", "remediate", "accept_risk",
                                   "fail_test"])
def test_a_crash_after_a_transition_recovers_to_the_same_run(monkeypatch, event, tmp_path) -> None:
    clean = _memory(tmp_path, "clean")
    _run(clean)
    crashed: list[str] = []
    monkeypatch.setattr(lifecycle, "dispatch", _crashing(lifecycle.dispatch, event, crashed))
    store = _sqlite(tmp_path, f"crash_{event}")
    try:
        _recovered_run(store)
        assert crashed
        assert _snapshot(store) == _snapshot(clean)
        assert check_invariants(store, JOB, CONFIG) == ()
    finally:
        _close(store)


@pytest.mark.parametrize("step", ["open_incident", "release_analyst", "record_detection"])
def test_a_crash_inside_a_two_record_step_recovers(monkeypatch, step, tmp_path) -> None:
    clean = _memory(tmp_path, "clean")
    _run(clean)
    crashed: list[str] = []
    original = getattr(lifecycle, step)

    def crash(*args, **kwargs):
        result = original(*args, **kwargs)
        if not crashed:
            crashed.append(step)
            raise RuntimeError("injected crash")
        return result

    monkeypatch.setattr(lifecycle, step, crash)
    store = _memory(tmp_path, "crash")
    _recovered_run(store)
    assert crashed and _snapshot(store) == _snapshot(clean)


def test_an_interrupted_containment_is_completed_by_the_recovered_tick(store, monkeypatch) -> None:
    job = _run(store, ticks=14)
    incident = identity.incident_id(_detection(0))
    original = lifecycle.dispatch

    def crash(engine, entity, event, **payload):
        if entity.entity_type == v.THREAT and event == "contain":
            raise RuntimeError("worker lost after the incident was contained")
        return original(engine, entity, event, **payload)

    monkeypatch.setattr(lifecycle, "dispatch", crash)
    with pytest.raises(RuntimeError, match="worker lost"):
        job.run_tick(trigger_id="secops-14")
    assert store.entity(v.INCIDENT, incident).state == "contained"
    assert store.entity(v.THREAT, _threat(0)).state == "active"
    assert any(code.startswith("SECOPS-R3") for code in check_invariants(store, JOB, CONFIG))
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="unresolved trigger"):
        job.run_tick(trigger_id="secops-15")
    job.run_tick(trigger_id="secops-14", recover=True)
    assert store.entity(v.THREAT, _threat(0)).state == "contained"
    assert check_invariants(store, JOB, CONFIG) == ()
