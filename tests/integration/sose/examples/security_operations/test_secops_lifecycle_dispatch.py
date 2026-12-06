"""Security Operations steps dispatched through the real Engine on every OLTP adapter (#736).

Guards that refuse a step write nothing, replays commit once, a record cannot be
created twice with other contents, and the analyst pool bounds triage. Runs on
memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.backends.simpy import SimPyBackend
from sose.core.consumed import CONSUMED_EVENT
from sose.examples.security_operations import identity, lifecycle
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import ORIGIN, SecurityOperationsConfig
from sose.examples.security_operations.definition import build_runtime
from sose.examples.security_operations.entities import new_entity
from sose.examples.security_operations.lifecycle import SecurityLifecycleError
from sose.examples.security_operations.reconcile import seed

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "secops-dispatch"


def _memory(tmp_path):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "secops.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"secops_{uuid4().hex[:12]}")


@pytest.fixture(params=[
    pytest.param(_memory, id="memory"),
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def store(request, tmp_path):
    persistence = request.param(tmp_path)
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if close is not None:
            close()


class Run:
    def __init__(self, persistence, analysts: int = 2) -> None:
        self.config = SecurityOperationsConfig(analysts=analysts)
        seed(persistence, self.config, OWNER)
        self.store = persistence
        self.context, self.engine = build_runtime(persistence, self.config, ORIGIN, 0, OWNER)
        self.backend = SimPyBackend(origin=ORIGIN)
        self.engine.rebuild_backend(self.backend)

    def threat(self, ordinal: int = 0):
        threat = self.store.entity(v.THREAT, identity.threat_id(OWNER, ordinal))
        return lifecycle.dispatch(self.engine, threat, "onset")

    def detection(self, ordinal: int = 0):
        threat = self.threat(ordinal)
        return lifecycle.record_detection(
            self.engine, identity.detection_id(threat.id, 0), ordinal=0, source="alert",
            asset="web-01", signal="alert:x", threat_id=threat.id)

    def triaging(self, ordinal: int = 0):
        detection = self.detection(ordinal)
        assert lifecycle.request_analyst(self.engine, self.backend, detection.id) is not None
        return lifecycle.dispatch(self.engine, detection, "assign",
                                  analyst_request=identity.analyst_request_id(detection.id),
                                  analyst_reserved=True)

    def counts(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())


def test_seeding_twice_changes_nothing(store) -> None:
    run = Run(store)
    before = run.counts()
    seed(store, run.config, OWNER)
    assert run.counts() == before


def test_refused_transitions_write_nothing(store) -> None:
    run = Run(store)
    detection = run.detection()
    before = run.counts()
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, detection, "assign", analyst_request="r",
                           analyst_reserved=False)
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, detection, "confirm", incident_id="i")
    threat = store.entity(v.THREAT, detection.attributes["threat_id"])
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, threat, "contain")
    assert run.counts() == before
    assert store.entity(v.DETECTION, detection.id).state == "new"


def test_a_confirmed_detection_opens_one_incident(store) -> None:
    run = Run(store)
    detection = run.triaging()
    incident = lifecycle.open_incident(run.engine, detection)
    assert lifecycle.open_incident(run.engine, detection).id == incident.id
    confirmed = lifecycle.dispatch(run.engine, detection, "confirm", incident_id=incident.id)
    assert (confirmed.state, confirmed.attributes["incident_id"]) == ("confirmed", incident.id)
    with pytest.raises(SecurityLifecycleError, match="not in triage"):
        lifecycle.open_incident(run.engine, confirmed)
    assert incident.attributes["threat_id"] == detection.attributes["threat_id"]


def test_replayed_steps_commit_once(store) -> None:
    run = Run(store)
    detection = run.triaging()
    stale = store.entity(v.DETECTION, detection.id)
    assert lifecycle.dispatch(run.engine, stale, "dismiss", reason="duplicate").state == "dismissed"
    before = run.counts()
    assert lifecycle.dispatch(run.engine, stale, "dismiss", reason="duplicate").state == "dismissed"
    again = lifecycle.record_detection(run.engine, detection.id, ordinal=0, source="alert",
                                       asset="web-01", signal="alert:x",
                                       threat_id=detection.attributes["threat_id"])
    assert again.state == "dismissed" and run.counts() == before
    consumed = [event for event in store.events() if event.name == CONSUMED_EVENT]
    assert len(consumed) == 3  # onset, assign, dismiss
    assert lifecycle.release_analyst(run.engine, run.backend, detection.id) is True
    assert lifecycle.release_analyst(run.engine, run.backend, detection.id) is False


def test_a_record_is_not_created_twice_with_other_contents(store) -> None:
    run = Run(store)
    detection = run.detection()
    with pytest.raises(SecurityLifecycleError, match="another record"):
        lifecycle.record_detection(run.engine, detection.id, ordinal=0, source="hunt",
                                   asset="web-01", signal="hunt:x",
                                   threat_id=detection.attributes["threat_id"])
    vulnerability = new_entity(v.VULNERABILITY, "vuln-1", {
        "owner_id": OWNER, "ordinal": 0, "asset": "a", "severity": "low",
        "sla_due_at": ORIGIN.isoformat()}, ORIGIN)
    lifecycle.save_once(run.engine, vulnerability, ("severity",))
    vulnerability.attributes["severity"] = "high"
    with pytest.raises(SecurityLifecycleError, match="another record"):
        lifecycle.save_once(run.engine, vulnerability, ("severity",))


def test_the_analyst_pool_bounds_triage(store) -> None:
    run = Run(store, analysts=1)
    first = run.triaging(0)
    waiting = run.detection(1)
    assert lifecycle.request_analyst(run.engine, run.backend, waiting.id) is None
    assert [d.request_id for d in store.resource_demands()] == [
        identity.analyst_request_id(waiting.id)]
    assert lifecycle.release_analyst(run.engine, run.backend, first.id) is True
    granted = lifecycle.request_analyst(run.engine, run.backend, waiting.id)
    assert granted is not None and granted.request_id == identity.analyst_request_id(waiting.id)
    assert list(store.resource_demands()) == []
