"""#731: a restarted or crashed canonical Product usage job equals a continuous one.

Durable truth is the entities, the event log and the scheduled work; the
backend is rebuilt from them. The comparison covers every entity and event.
"""
from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.examples.product_usage import journey
from sose.examples.product_usage.foundation import session_id
from sose.persistence.memory import MemoryPersistence
from tests.support.product_usage import data, job, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"visit_days": [1, 2], "purchase_day": 2, "trial_duration": "P2D"}
DAYS = 4


@pytest.fixture(scope="module")
def continuous():
    store = MemoryPersistence()
    run(store, config=CONFIG, days=DAYS)
    return data(store)


def test_a_job_restarted_at_every_trigger_equals_a_continuous_job(continuous):
    store = MemoryPersistence()
    run(store, config=CONFIG, days=DAYS, restart=True)
    assert data(store) == continuous


def test_a_crash_inside_session_planning_recovers_to_the_same_data(continuous, monkeypatch):
    store = MemoryPersistence()
    current = job(store)
    current.initialize(CONFIG)
    original = journey._schedule_session
    crashed: set[str] = set()

    def crash_after_entities(persistence, engine, user_id, sid):
        # Once per session, just after it was saved: the day-0 and day-1 plans.
        if sid in {session_id(user_id, 0), session_id(user_id, 1)} - crashed:
            crashed.add(sid)
            raise RuntimeError("process died after the session was saved")
        return original(persistence, engine, user_id, sid)

    monkeypatch.setattr(journey, "_schedule_session", crash_after_entities)
    for index in range(DAYS * 24):
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(store)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    assert len(crashed) == 2
    assert data(store) == continuous


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "product_usage.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"pu_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_journey_across_restarts(tmp_path, factory, continuous):
    store = factory(tmp_path)
    try:
        run(store, config=CONFIG, days=DAYS, restart=True)
        assert data(store) == continuous
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()
