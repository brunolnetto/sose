"""#748: engagement responses are identical on memory, SQLite and PostgreSQL.

A workforce job is stopped and reopened on the same store, completed triggers are
replayed, and a tick is crashed after a committed transition and recovered. The
engagement records must equal those of one uninterrupted in-memory run, and
computing them must write nothing. PostgreSQL runs with ``SOSE_TEST_POSTGRES_DSN``.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.engine import Engine
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.engagement import job_engagement_metrics
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import FaultInjector, InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
DEFINITION = metric_domain_catalog().get("workforce_recruiting")
JOB_ID = "workforce-engagement-durable"
# Stops while employed (on sick leave, serving notice) and after the exit.
STOPS = (18, 37, 45)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    path = tmp_path / "engagement.sqlite"
    return lambda: SQLiteIncrementalPersistence(path)


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    namespace = f"engagement_{uuid4().hex[:12]}"
    return lambda: PostgresPersistence(DSN, namespace=namespace)


@pytest.fixture(params=[
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def opener(request, tmp_path):
    opened = []
    factory = request.param(tmp_path)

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


def _records(job):
    result = job_engagement_metrics(job)
    return [r.model_dump(mode="json") for r in result.responses], result.coverage, result.metric


def _reference():
    job = _job(MemoryPersistence())
    job.initialize({})
    found, done = {}, 0
    for stop in STOPS:
        for index in range(done, stop):
            job.run_trigger(trigger_id=f"t{index}")
        done = stop
        found[stop] = _records(job)
    return found


REFERENCE = _reference()


def test_reference_runs_cover_leave_notice_and_exit():
    on_leave, notice, exited = (REFERENCE[stop] for stop in STOPS)
    assert on_leave[0][0]["signals"]["on_leave"] == 1.0
    assert notice[1].leavers == 0 and exited[1].leavers == 1
    assert all(len(REFERENCE[stop][0]) == 1 for stop in STOPS)


def test_a_reopened_store_gives_the_uninterrupted_records(opener):
    store = opener()
    _job(store).initialize({})
    for stop in STOPS:
        job = _job(store)
        for index in range(job.state().next_tick, stop):
            job.run_trigger(trigger_id=f"t{index}")
        store.close()
        store = opener()
        job = _job(store)
        events = len(store.events())
        assert _records(job) == REFERENCE[stop]
        assert _records(job) == REFERENCE[stop]
        assert len(store.events()) == events     # a projection: nothing is written


def test_replayed_triggers_leave_the_records_unchanged(opener):
    store = opener()
    job = _job(store)
    job.initialize({})
    for index in range(STOPS[-1]):
        job.run_trigger(trigger_id=f"t{index}")
    reopened = _job(opener())
    for index in (0, 13, 33, STOPS[-1] - 1):
        reopened.run_trigger(trigger_id=f"t{index}")
    assert _records(reopened) == REFERENCE[STOPS[-1]]


@pytest.mark.parametrize("tick, occurrence", [(16, 1), (18, 2), (40, 2)])
def test_a_crashed_tick_recovers_to_the_same_records(opener, monkeypatch, tick, occurrence):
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
    for index in range(STOPS[-1]):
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
    assert _records(job) == REFERENCE[STOPS[-1]]
