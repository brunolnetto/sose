"""#733: a restarted or crashed canonical Marketing funnel job equals a continuous one.

Durable truth is the entities, the event log and the scheduled work; the
backend is rebuilt from them. The comparison covers every entity and event.
"""
from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.examples.marketing_funnel import journey, nurture
from sose.persistence.memory import MemoryPersistence
from tests.support.marketing_funnel import data, job, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"tick_step": "PT3H"}
DAYS = 8


@pytest.fixture(scope="module")
def continuous():
    store = MemoryPersistence()
    run(store, config=CONFIG, days=DAYS)
    return data(store)


def test_a_job_restarted_at_every_trigger_equals_a_continuous_job(continuous):
    store = MemoryPersistence()
    run(store, config=CONFIG, days=DAYS, restart=True)
    assert data(store) == continuous


def _crash_run(store, monkeypatch, module, name, crash_ids):
    """Crash once just after each listed entity was saved, then recover the tick."""
    original = getattr(module, name)
    crashed: set[str] = set()

    def crash_after_save(persistence, engine, *args):
        target = args[-1]
        if target in crash_ids - crashed:
            crashed.add(target)
            raise RuntimeError("process died after the record was saved")
        return original(persistence, engine, *args)

    monkeypatch.setattr(module, name, crash_after_save)
    current = job(store)
    current.initialize(CONFIG)
    for index in range(DAYS * 8):
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(store)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    return crashed


def test_a_crash_inside_session_planning_recovers_to_the_same_data(continuous, monkeypatch):
    from sose.examples.marketing_funnel.foundation import session_id

    store = MemoryPersistence()
    visitor = job(MemoryPersistence()).initialize(CONFIG).bootstrap_state.visitor_id
    crashed = _crash_run(store, monkeypatch, journey, "schedule_session",
                         {session_id(visitor, 0), session_id(visitor, 2)})
    assert len(crashed) == 2
    assert data(store) == continuous


def test_a_crash_inside_email_planning_recovers_to_the_same_data(continuous, monkeypatch):
    from sose.examples.marketing_funnel.foundation import email_id, lead_id

    store = MemoryPersistence()
    visitor = job(MemoryPersistence()).initialize(CONFIG).bootstrap_state.visitor_id
    crashed = _crash_run(store, monkeypatch, nurture, "schedule_email",
                         {email_id(lead_id(visitor), 0), email_id(lead_id(visitor), 1)})
    assert len(crashed) == 2
    assert data(store) == continuous


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "marketing_funnel.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"mf_{uuid4().hex[:12]}")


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
