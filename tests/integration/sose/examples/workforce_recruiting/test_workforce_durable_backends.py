"""#734: durable workforce runs on memory, SQLite and PostgreSQL.

The recurring job is stopped and reopened on the same store, completed triggers
are replayed, and ticks are crashed after a committed transition and recovered.
Every variant must end with the same entities and the same transition log as one
uninterrupted in-memory run. PostgreSQL runs with ``SOSE_TEST_POSTGRES_DSN``.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.engine import Engine
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.metrics import derive_hr_metrics
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import FaultInjector, InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get("workforce_recruiting")
JOB_ID = "workforce-durable"
TRIGGERS = 45


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "workforce.sqlite"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"workforce_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


@pytest.fixture(params=[
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def opener(request, tmp_path):
    opened = []
    factory = request.param(tmp_path)   # one database for every reopen of the test

    def open_store():
        store = factory()
        opened.append(store)
        return store

    yield open_store
    for store in opened:
        store.close()


def _job(store) -> SimulationJob:
    return SimulationJob(job_id=JOB_ID, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _snapshot(store):
    entities = sorted((e.entity_type, e.id, e.state, e.version, e.created_at,
                       sorted(e.attributes.items())) for e in store.entities()
                      if e.entity_type.startswith("workforce_"))
    transitions = [(e.entity_id, e.payload["trigger"], e.payload["to_state"], e.occurred_at)
                   for e in store.events() if e.name == "entity.state_transition"]
    return entities, transitions


def _reference():
    store = MemoryPersistence()
    job = _job(store)
    job.initialize({})
    for index in range(TRIGGERS):
        job.run_trigger(trigger_id=f"t{index}")
    return _snapshot(store)


REFERENCE = None


def _expected():
    global REFERENCE
    if REFERENCE is None:
        REFERENCE = _reference()
    return REFERENCE


def test_a_reopened_store_continues_to_the_uninterrupted_result(opener):
    store = opener()
    _job(store).initialize({})
    for stop in (7, 13, 21, 33, TRIGGERS):
        job = _job(store)
        start = job.state().next_tick
        for index in range(start, stop):
            job.run_trigger(trigger_id=f"t{index}")
        store.close()
        store = opener()
    assert _snapshot(store) == _expected()
    start = DEFINITION.default_config().start_at
    metrics = derive_hr_metrics(store, start=start, end=_job(store).state().logical_time)
    assert metrics["hr.offer_acceptance_rate"].value == 0.5
    assert metrics["hr.time_to_fill"].value == 9.0


def test_replaying_completed_triggers_changes_nothing(opener):
    store = opener()
    job = _job(store)
    job.initialize({})
    results = [job.run_trigger(trigger_id=f"t{index}") for index in range(TRIGGERS)]
    before = (_snapshot(store), len(store.events()))
    reopened = _job(opener())
    for index in (0, 9, 13, TRIGGERS - 1):
        assert reopened.run_trigger(trigger_id=f"t{index}") == results[index]
    assert (_snapshot(store), len(store.events())) == before
    assert _snapshot(store) == _expected()


@pytest.mark.parametrize("tick, occurrence", [
    (4, 1), (6, 2), (8, 1), (8, 3), (16, 1), (18, 2), (33, 1), (40, 2)])
def test_a_tick_crashed_after_a_committed_transition_recovers_exactly(
        opener, monkeypatch, tick, occurrence):
    """Crash after the n-th transition of a tick (offer, hire, absence, exit steps)."""
    injector = FaultInjector()
    original = Engine.dispatch

    def crashing(self, command, *, once=False):
        result = original(self, command, once=once)
        injector.hit("after-dispatch")
        return result

    monkeypatch.setattr(Engine, "dispatch", crashing)
    store = opener()
    job = _job(store)
    job.initialize({})
    crashed = 0
    for index in range(TRIGGERS):
        if index == tick:
            injector.arm("after-dispatch", occurrence=occurrence)
        try:
            job.run_trigger(trigger_id=f"t{index}")
        except InjectedCrash:
            crashed += 1
            store.close()
            store = opener()
            job = _job(store)
            job.run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed == 1
    assert _snapshot(store) == _expected()
