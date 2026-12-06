"""#735: a restarted or crashed canonical Software delivery job equals a continuous one.

Durable truth is the entities, the event log, the scheduled work and the
resource demands and reservations; the backend is rebuilt from them at every
tick. The comparison covers every entity, event and resource record. The
configuration takes the longest sad path (a failed deployment, a hotfix that
fails in production, a fallback rollback) next to a retried rollout.
"""
from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.examples.software_delivery import delivery, deployment, incidents, progress
from sose.persistence.memory import MemoryPersistence
from tests.support.software_delivery import data, job, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"ci_runners": 2, "deploy_slots": 2, "changes": [
    {"key": "a", "bake": "fail", "recovery": "hotfix", "hotfix_bake": "fail"},
    {"key": "b", "rollouts": ["abort", "complete"]},
    {"key": "c", "rollouts": ["abort"]},
    {"key": "d", "bake": "fail", "recovery": "hotfix"},
    {"key": "e", "bake": "fail", "recovery": "hotfix", "hotfix_build": "fail"},
]}
TICKS = 80


@pytest.fixture(scope="module")
def continuous():
    store = MemoryPersistence()
    run(store, config=CONFIG, ticks=TICKS)
    return data(store)


def test_a_job_restarted_at_every_trigger_equals_a_continuous_job(continuous):
    store = MemoryPersistence()
    run(store, config=CONFIG, ticks=TICKS, restart=True)
    assert data(store) == continuous


def _crash_run(monkeypatch, module, name, event, limit):
    """Let ``name`` do its work, then kill the process, in up to ``limit`` ticks; recover each.

    With ``event``, only a call for that chart event (a ``dispatch``) kills it.
    """
    original = getattr(module, name)
    crashes, armed = [], [True]

    def work_then_die(*args, **kwargs):
        result = original(*args, **kwargs)
        wanted = event is None or (len(args) > 2 and args[2] == event)
        if wanted and armed[0] and len(crashes) < limit:
            armed[0] = False
            crashes.append(name)
            raise RuntimeError("process died after the step was saved")
        return result

    monkeypatch.setattr(module, name, work_then_die)
    store = MemoryPersistence()
    current = job(store)
    current.initialize(CONFIG)
    for index in range(TICKS):
        armed[0] = True
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(store)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    return store, crashes


@pytest.mark.parametrize("module, name, event", [
    pytest.param(delivery, "release", None, id="runner-released-before-the-merge"),
    pytest.param(delivery, "schedule_once", None, id="review-or-build-scheduled"),
    pytest.param(delivery, "dispatch", "reject_build", id="hotfix-build-failed-before-abandon"),
    pytest.param(deployment, "release", None, id="lock-released-before-the-release-moves"),
    pytest.param(deployment, "schedule_once", None, id="rollout-or-bake-scheduled"),
    pytest.param(deployment, "_ensure_attempt", None, id="retry-attempt-saved"),
    pytest.param(deployment, "dispatch", "withdraw", id="release-withdrawn-before-its-change"),
    pytest.param(deployment, "dispatch", "certify", id="hotfix-certified-before-the-patch"),
    pytest.param(deployment, "dispatch", "roll_back", id="rolled-back-before-the-revert"),
    pytest.param(incidents, "dispatch", None, id="incident-engaged-or-fell-back"),
    pytest.param(incidents, "open_change", None, id="hotfix-change-saved"),
    pytest.param(progress, "open_incident", None, id="incident-opened"),
])
def test_a_crash_after_a_saved_step_recovers_to_the_same_data(continuous, monkeypatch, module, name, event):
    store, crashes = _crash_run(monkeypatch, module, name, event, limit=3)
    assert crashes
    assert data(store) == continuous


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "software_delivery.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sd_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_delivery_across_restarts(tmp_path, factory, continuous):
    store = factory(tmp_path)
    try:
        run(store, config=CONFIG, ticks=TICKS, restart=True)
        assert data(store) == continuous
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()
