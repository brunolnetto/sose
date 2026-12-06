"""Audit, CAPA and complaint steps dispatched through the real Engine on every OLTP adapter (#738).

Guards that refuse a step write nothing, replays commit once, a record cannot be
created twice with other contents, and the engineer pool bounds investigations.
Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.backends.simpy import SimPyBackend
from sose.core.consumed import CONSUMED_EVENT
from sose.examples.audit_capa_complaints import identity, lifecycle
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import ORIGIN, AuditCapaComplaintsConfig
from sose.examples.audit_capa_complaints.definition import build_runtime
from sose.examples.audit_capa_complaints.lifecycle import AccLifecycleError
from sose.examples.audit_capa_complaints.reconcile import seed

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
OWNER = "acc-dispatch"


def _memory(tmp_path):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "acc.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"acc_{uuid4().hex[:12]}")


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
    def __init__(self, persistence, engineers: int = 2) -> None:
        self.config = AuditCapaComplaintsConfig(engineers=engineers)
        seed(persistence, self.config, OWNER)
        self.store = persistence
        self.context, self.engine = build_runtime(persistence, self.config, ORIGIN, 0, OWNER)
        self.backend = SimPyBackend(origin=ORIGIN)
        self.engine.rebuild_backend(self.backend)

    def audit(self, ordinal: int = 0):
        audit = self.store.entity(v.AUDIT, identity.audit_id(OWNER, ordinal))
        return lifecycle.dispatch(self.engine, audit, "start", lead_auditor="ana")

    def finding(self):
        return lifecycle.raise_finding(self.engine, self.audit(), 0, "8.4.1")

    def complaint(self, ordinal: int = 0):
        return lifecycle.record_complaint(self.engine, identity.complaint_id(OWNER, ordinal),
                                          ordinal=ordinal, product="valve-a", channel="phone")

    def investigating(self, ordinal: int = 0):
        complaint = self.complaint(ordinal)
        assert lifecycle.request_engineer(self.engine, self.backend, complaint.id) is not None
        return lifecycle.dispatch(self.engine, complaint, "assign",
                                  engineer_request=identity.engineer_request_id(complaint.id),
                                  engineer_reserved=True)

    def counts(self) -> tuple[int, int]:
        return len(self.store.entities()), len(self.store.events())


def test_seeding_twice_changes_nothing(store) -> None:
    run = Run(store)
    before = run.counts()
    seed(store, run.config, OWNER)
    assert run.counts() == before


def test_refused_transitions_write_nothing(store) -> None:
    run = Run(store)
    finding = run.finding()
    complaint = run.complaint()
    capa = lifecycle.open_capa(run.engine, finding, source_type="finding", basis="major",
                               allowance=run.config.allowance)
    audit = store.entity(v.AUDIT, finding.attributes["audit_id"])
    before = run.counts()
    refused = [
        (audit, "report", {"requirements_audited": 0}),
        (finding, "confirm", {"grade": "major"}),
        (finding, "confirm", {"grade": "critical", "capa_id": capa.id}),
        (complaint, "assign", {"engineer_request": "r", "engineer_reserved": False}),
        (complaint, "merge", {}),
        (capa, "approve_plan", {"root_cause": "seal"}),
        (capa, "cancel", {"reason": "budget"}),
        (capa, "submit", {"evidence": "e"}),
    ]
    for entity, event, payload in refused:
        with pytest.raises(TransitionNotAllowed):
            lifecycle.dispatch(run.engine, entity, event, **payload)
    assert run.counts() == before
    assert [store.entity(e.entity_type, e.id).state for e in (audit, finding, complaint, capa)] == [
        "fieldwork", "raised", "received", "investigating"]


def test_a_nonconformity_opens_one_capa_due_by_its_grade(store) -> None:
    run = Run(store)
    finding = run.finding()
    capa = lifecycle.open_capa(run.engine, finding, source_type="finding", basis="minor",
                               allowance=run.config.allowance)
    again = lifecycle.open_capa(run.engine, finding, source_type="finding", basis="minor",
                                allowance=run.config.allowance)
    assert again.id == capa.id == identity.capa_id(finding.id)
    assert capa.attributes["due_at"] == (ORIGIN + run.config.allowance.minor).isoformat()
    confirmed = lifecycle.dispatch(run.engine, finding, "confirm", grade="minor", capa_id=capa.id)
    assert (confirmed.state, confirmed.attributes["capa_id"]) == ("nonconformity", capa.id)
    with pytest.raises(AccLifecycleError, match="another record"):
        lifecycle.open_capa(run.engine, finding, source_type="finding", basis="major",
                            allowance=run.config.allowance)


def test_a_finding_is_raised_only_in_fieldwork(store) -> None:
    run = Run(store)
    planned = store.entity(v.AUDIT, identity.audit_id(OWNER, 1))
    with pytest.raises(AccLifecycleError, match="not in fieldwork"):
        lifecycle.raise_finding(run.engine, planned, 0, "7.1")
    finding = run.finding()
    with pytest.raises(AccLifecycleError, match="another record"):
        lifecycle.raise_finding(run.engine, store.entity(v.AUDIT, finding.attributes["audit_id"]),
                                0, "7.2")


def test_replayed_steps_commit_once(store) -> None:
    run = Run(store)
    complaint = run.investigating()
    stale = store.entity(v.COMPLAINT, complaint.id)
    assert lifecycle.dispatch(run.engine, stale, "dismiss", reason="misuse").state == "unsubstantiated"
    before = run.counts()
    assert lifecycle.dispatch(run.engine, stale, "dismiss", reason="misuse").state == "unsubstantiated"
    again = run.complaint()
    assert again.state == "unsubstantiated" and run.counts() == before
    consumed = [event for event in store.events() if event.name == CONSUMED_EVENT]
    assert len(consumed) == 2  # assign, dismiss
    assert lifecycle.release_engineer(run.engine, run.backend, complaint.id) is True
    assert lifecycle.release_engineer(run.engine, run.backend, complaint.id) is False


def test_a_complaint_is_not_recorded_twice_with_other_contents(store) -> None:
    run = Run(store)
    complaint = run.complaint()
    with pytest.raises(AccLifecycleError, match="another record"):
        lifecycle.record_complaint(run.engine, complaint.id, ordinal=0, product="pump-b",
                                   channel="phone")


def test_the_engineer_pool_bounds_investigations(store) -> None:
    run = Run(store, engineers=1)
    first = run.investigating(0)
    waiting = run.complaint(1)
    assert lifecycle.request_engineer(run.engine, run.backend, waiting.id) is None
    assert [d.request_id for d in store.resource_demands()] == [
        identity.engineer_request_id(waiting.id)]
    with pytest.raises(TransitionNotAllowed):
        lifecycle.dispatch(run.engine, waiting, "assign",
                           engineer_request=identity.engineer_request_id(waiting.id),
                           engineer_reserved=False)
    assert lifecycle.release_engineer(run.engine, run.backend, first.id) is True
    granted = lifecycle.request_engineer(run.engine, run.backend, waiting.id)
    assert granted is not None and granted.request_id == identity.engineer_request_id(waiting.id)
    assert list(store.resource_demands()) == []
