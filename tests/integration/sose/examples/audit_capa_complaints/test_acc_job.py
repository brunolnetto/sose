"""The canonical Audit, CAPA and complaints run as a recurring job, on every OLTP adapter (#738).

Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL:
terminal outcomes, step timing, engineer contention, invariants, replay, restart and
crash equivalence.
"""

from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.audit_capa_complaints import identity, lifecycle
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import ORIGIN, AuditCapaComplaintsConfig
from sose.examples.audit_capa_complaints.invariants import check_invariants, check_job
from sose.examples.audit_capa_complaints.reconcile import reconcile
from sose.examples.catalog import metric_domain_catalog
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
JOB = "acc-reference"
TICKS = 40  # forty daily ticks: every configured step has happened
D = timedelta(days=1)
CONFIG = AuditCapaComplaintsConfig()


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
    persistence = request.param(tmp_path, f"acc_{uuid4().hex[:12]}")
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
        job.run_tick(trigger_id=f"acc-{index}")
    return job


def _audit(n: int) -> str:
    return identity.audit_id(JOB, n)


def _finding(audit: int, n: int) -> str:
    return identity.finding_id(_audit(audit), n)


def _complaint(n: int) -> str:
    return identity.complaint_id(JOB, n)


def _state(store, entity_type: str, entity_id: str) -> str:
    return store.entity(entity_type, entity_id).state


def _triggers(store, entity_id: str) -> list[tuple[str, object]]:
    return [(event.payload["trigger"], event.occurred_at) for event in sorted(
        (e for e in store.events() if e.name == "entity.state_transition"
         and e.entity_id == entity_id), key=lambda e: e.occurred_at)]


def test_the_reference_run_reaches_every_terminal_outcome(store) -> None:
    job = _run(store)
    assert [_state(store, v.AUDIT, _audit(n)) for n in range(4)] == [
        "closed", "closed", "closed", "cancelled"]
    assert [_state(store, v.FINDING, _finding(0, n)) for n in range(3)] == [
        "closed", "closed", "observation"]
    assert [_state(store, v.FINDING, _finding(1, n)) for n in range(2)] == [
        "withdrawn", "observation"]
    complaints = [store.entity(v.COMPLAINT, _complaint(n)) for n in range(5)]
    assert [(c.state, c.attributes.get("resolution")) for c in complaints] == [
        ("closed", "capa_closed"), ("closed", "response_sent"), ("closed", "corrected"),
        ("merged", None), ("closed", "capa_closed")]
    assert complaints[3].attributes["duplicate_of"] == _complaint(0)
    capas = {source: store.entity(v.CAPA, identity.capa_id(source)) for source in (
        _finding(0, 0), _finding(0, 1), _finding(1, 0), _complaint(0), _complaint(4))}
    assert [(c.state, c.attributes["rounds"]) for c in capas.values()] == [
        ("closed", 1), ("closed", 1), ("cancelled", 0), ("closed", 0), ("closed", 2)]
    assert store.entity(v.CAPA, identity.capa_id(_complaint(2))) is None  # corrected only
    assert store.entity(v.CAPA, identity.capa_id(_finding(0, 2))) is None  # an observation
    assert list(store.resource_reservations()) == [] and list(store.resource_demands()) == []
    assert [item.name for item in store.resource_definitions()] == [v.ENGINEER_RESOURCE]
    assert check_invariants(store, JOB, CONFIG) == () and check_job(job) == ()


def test_each_step_happens_after_its_configured_delay(store) -> None:
    _run(store)
    assert _triggers(store, _audit(0)) == [
        ("start", ORIGIN + D), ("report", ORIGIN + 3 * D), ("close", ORIGIN + 20 * D)]
    finding = store.entity(v.FINDING, _finding(0, 1))
    assert finding.created_at == ORIGIN + 2 * D  # raised one day into the fieldwork
    capa = store.entity(v.CAPA, identity.capa_id(_finding(0, 0)))
    assert (capa.created_at, capa.attributes["due_at"]) == (
        ORIGIN + 3 * D, (ORIGIN + 15 * D).isoformat())
    assert _triggers(store, capa.id) == [
        ("approve_plan", ORIGIN + 6 * D), ("submit", ORIGIN + 10 * D), ("reopen", ORIGIN + 13 * D),
        ("submit", ORIGIN + 17 * D), ("confirm_effective", ORIGIN + 20 * D)]
    assert _triggers(store, _finding(1, 0)) == [("confirm", ORIGIN + 6 * D),
                                                ("withdraw", ORIGIN + 8 * D)]
    assert _triggers(store, identity.capa_id(_finding(1, 0))) == [("cancel", ORIGIN + 8 * D)]
    assert _triggers(store, _complaint(0)) == [
        ("assign", ORIGIN + 3 * D), ("substantiate", ORIGIN + 5 * D), ("close", ORIGIN + 15 * D)]
    assert _triggers(store, _complaint(1)) == [
        ("assign", ORIGIN + 3 * D), ("dismiss", ORIGIN + 5 * D), ("close", ORIGIN + 6 * D)]
    assert _triggers(store, _complaint(3)) == [("merge", ORIGIN + 5 * D)]


def test_a_busy_engineer_pool_delays_the_next_investigation(store) -> None:
    job = _run(store, ticks=4)  # day 4: both engineers investigate complaints 0 and 1
    waiting = store.entity(v.COMPLAINT, _complaint(2))
    assert waiting.state == "received" and waiting.created_at == ORIGIN + 3 * D
    assert [d.request_id for d in store.resource_demands()] == [
        identity.engineer_request_id(waiting.id)]
    assert len(list(store.resource_reservations())) == CONFIG.engineers
    job.run_tick(trigger_id="acc-4")
    # Day 5: the verdicts of complaints 0 and 1 free both engineers; complaint 2 takes one.
    assert _triggers(store, waiting.id) == [("assign", ORIGIN + 5 * D)]
    assert [r.request_id for r in store.resource_reservations()] == [
        identity.engineer_request_id(waiting.id)]
    assert check_invariants(store, JOB, CONFIG) == ()


def _snapshot(store) -> tuple[list[str], list[str]]:
    entities = sorted(dumps(entity) for entity in store.entities()
                      if entity.entity_type in v.ENTITY_TYPES)
    events = sorted(dumps(event) for event in store.events()
                    if event.entity_type in v.ENTITY_TYPES)
    return entities, events


@pytest.mark.parametrize("factory", DURABLE)
def test_a_restarted_job_ends_as_an_uninterrupted_one(factory, tmp_path) -> None:
    namespace = f"acc_{uuid4().hex[:12]}"
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(continuous)
        expected = _snapshot(continuous)
    finally:
        _close(continuous)
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(first, ticks=12)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        _run(restarted, ticks=TICKS - 12, start=12)
        assert _snapshot(restarted) == expected
        assert check_invariants(restarted, JOB, CONFIG) == ()
    finally:
        _close(restarted)


def test_a_replayed_reconciliation_writes_nothing(store) -> None:
    job = _run(store, ticks=14)
    before = _snapshot(store)
    position = store.simulation_position(owner_id=JOB)
    definition = metric_domain_catalog().get(v.DOMAIN_NAME)
    _, engine = definition.build_runtime(store, CONFIG, position.logical_time,
                                         position.logical_tick, owner_id=JOB)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    reconcile(store, engine, backend, CONFIG, job.state().bootstrap_state)
    assert _snapshot(store) == before
    assert job.run_tick(trigger_id="acc-13").logical_tick == 14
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
            _job(store).run_tick(trigger_id=f"acc-{index}")
        except RuntimeError:
            _job(store).run_tick(trigger_id=f"acc-{index}", recover=True)


@pytest.mark.parametrize("event", ["start", "report", "close", "cancel", "confirm", "note",
                                   "withdraw", "merge", "assign", "substantiate", "dismiss",
                                   "approve_plan", "submit", "reopen", "confirm_effective"])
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


@pytest.mark.parametrize("step", ["open_capa", "raise_finding", "record_complaint",
                                  "release_engineer"])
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


def test_an_interrupted_withdrawal_is_completed_by_the_recovered_tick(store, monkeypatch) -> None:
    job = _run(store, ticks=7)
    finding, capa = _finding(1, 0), identity.capa_id(_finding(1, 0))
    original = lifecycle.dispatch

    def crash(engine, entity, event, **payload):
        if entity.entity_type == v.CAPA and event == "cancel":
            raise RuntimeError("worker lost after the finding was withdrawn")
        return original(engine, entity, event, **payload)

    monkeypatch.setattr(lifecycle, "dispatch", crash)
    with pytest.raises(RuntimeError, match="worker lost"):
        job.run_tick(trigger_id="acc-7")
    assert _state(store, v.FINDING, finding) == "withdrawn"
    assert _state(store, v.CAPA, capa) == "investigating"
    assert any(code.startswith("ACC-R6") for code in check_invariants(store, JOB, CONFIG))
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="unresolved trigger"):
        job.run_tick(trigger_id="acc-8")
    job.run_tick(trigger_id="acc-7", recover=True)
    assert _state(store, v.CAPA, capa) == "cancelled"
    assert _state(store, v.AUDIT, _audit(1)) == "closed"
    assert check_invariants(store, JOB, CONFIG) == ()
