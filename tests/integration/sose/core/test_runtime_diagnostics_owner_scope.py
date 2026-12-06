"""#857: runtime diagnostics never report one owner's records to another owner.

Two owners share one durable store (the organization composition of #496), with
a third owner that has written nothing. Each owner's ``counts`` and ``issues``
hold only the records that carry its ownership:

- normal Resource demands, reservations and release intents carry ``owner_id``;
- a sink delivery belongs to the job of its batch (``batch.job_id``), and a job's
  Engine owner is its job id.

Definitions carry no owner and are global: an owned record that names a global
definition is not a missing reference. Records that carry no owner at all (Store,
Container and preemptive Resource records, and Resource records written without
an owner) cannot be attributed to any owner. They are reported separately, in
``diagnostics.unattributed``, identically for every owner, and never in the
owner's ``counts``, ``issues`` or ``healthy``.

The same durable truth is checked on memory, SQLite-incremental and PostgreSQL.
Their writers refuse a record that names an unknown definition, so the
missing-reference issues are checked on corrupted memory state at the end.
"""
from __future__ import annotations

import os
from dataclasses import fields
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.core.diagnostics import collect_runtime_diagnostics
from sose.core.events import DomainEvent
from sose.core.runtime import (
    ResourceDefinition,
    ResourceDemand,
    ResourceReleaseIntent,
    ResourceReservation,
)
from sose.core.runtime_containers import ContainerDefinition, ContainerOperationIntent
from sose.core.runtime_preemption import PreemptiveResourceDefinition, PreemptiveResourceDemand
from sose.core.runtime_stores import StoreDefinition, StoreGetRequest
from sose.persistence.memory import MemoryPersistence
from sose.sinks.model import AnalyticalBatch, SinkDelivery

T0 = datetime(2026, 12, 1, 8, tzinfo=UTC)
OWNER_A = "org:a-dispatch"
OWNER_B = "org:b-dispatch"
OWNER_C = "org:c-unrelated"
OWNERS = (OWNER_A, OWNER_B, OWNER_C)
DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
KINDS = ["memory", "sqlite-incremental", pytest.param("postgres", marks=pytest.mark.skipif(
    not DSN, reason="SOSE_TEST_POSTGRES_DSN required"))]


@pytest.fixture(params=KINDS)
def store(request, tmp_path):
    if request.param == "postgres":
        from sose.persistence.postgres import PostgresPersistence

        persistence = PostgresPersistence(DSN, namespace="diag_owner_" + uuid4().hex[:12])
    elif request.param == "sqlite-incremental":
        from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

        persistence = SQLiteIncrementalPersistence(tmp_path / "diagnostics.db")
    else:
        persistence = MemoryPersistence()
    yield persistence
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


def _demand(request_id, resource_name, sequence, owner_id):
    return ResourceDemand(priority=100, sequence=sequence, request_id=request_id,
                          resource_name=resource_name, requested_at=T0, owner_id=owner_id)


def _delivery(delivery_id, job_id, *, status="pending", last_error=None):
    event = DomainEvent(event_id="event-" + delivery_id, name="changed", entity_type="demo",
                        entity_id="1", occurred_at=T0, owner_id=job_id, tick=1)
    batch = AnalyticalBatch(batch_id="batch-" + delivery_id, job_id=job_id, domain_name="demo",
                            config_revision=1, logical_tick=1, logical_time=T0,
                            from_event_offset=0, to_event_offset=1, events=(event,))
    return SinkDelivery(delivery_id=delivery_id, sink_name="warehouse", batch=batch,
                        status=status, attempts=1, last_error=last_error,
                        delivered_at=None if status == "pending" else T0)


def _seed(store):
    with store.transaction() as uow:
        # Global definitions: owned records naming them are not missing references.
        uow.save_resource_definition(ResourceDefinition("dock", capacity=2))
        uow.save_store_definition(StoreDefinition("bay"))
        uow.save_container_definition(ContainerDefinition("tank", capacity=10.0))
        uow.save_preemptive_resource_definition(PreemptiveResourceDefinition("crane", 1))
        # Owner A: its resource queue and a failed and a pending sink delivery.
        uow.save_resource_demand(_demand("a-wait", "dock", 1, OWNER_A))
        uow.save_resource_reservation(ResourceReservation(
            reservation_id="a-res", request_id="a-held", resource_name="dock",
            acquired_at=T0, sequence=2, owner_id=OWNER_A))
        uow.save_resource_release_intent(ResourceReleaseIntent(
            intent_id="a-release", reservation_id="a-res", resource_name="dock",
            requested_at=T0, owner_id=OWNER_A))
        uow.save_sink_delivery(_delivery("a-failed", OWNER_A, last_error="RuntimeError: down"))
        uow.save_sink_delivery(_delivery("a-pending", OWNER_A))
        # Owner B: one demand and one delivered batch.
        uow.save_resource_demand(_demand("b-wait", "dock", 3, OWNER_B))
        uow.save_sink_delivery(_delivery("b-done", OWNER_B, status="delivered"))
        # No owner: none of these can be attributed to A, B or C.
        uow.save_resource_demand(_demand("legacy-wait", "dock", 4, None))
        uow.save_store_get_request(StoreGetRequest(
            request_id="get-1", store_name="bay", requested_at=T0, sequence=1))
        uow.save_container_operation_intent(ContainerOperationIntent(
            request_id="put-1", container_name="tank", operation="put", amount=1.0,
            requested_at=T0, sequence=1))
        uow.save_preemptive_resource_demand(PreemptiveResourceDemand(
            priority=1, sequence=1, request_id="p-1", resource_name="crane",
            preempt=True, requested_at=T0))


def _counts(counts):
    return {field.name: getattr(counts, field.name)
            for field in fields(counts) if getattr(counts, field.name)}


def test_each_owner_sees_only_its_own_counts_and_issues(store):
    _seed(store)
    a, b, c = (collect_runtime_diagnostics(store, owner_id=owner) for owner in OWNERS)

    assert _counts(a.counts) == {
        "resource_demands": 1, "resource_reservations": 1, "resource_release_intents": 1,
        "sink_deliveries_pending": 2, "sink_deliveries_failed": 1,
    }
    assert [(issue.code, issue.message) for issue in a.issues] == [
        ("sink.delivery_failed",
         "sink delivery a-failed to 'warehouse' failed: RuntimeError: down"),
    ]
    assert not a.healthy

    assert _counts(b.counts) == {"resource_demands": 1}
    assert b.issues == ()
    assert b.healthy

    assert _counts(c.counts) == {}
    assert c.issues == ()
    assert c.healthy


def test_unattributed_records_are_reported_separately_and_identically(store):
    _seed(store)
    views = [collect_runtime_diagnostics(store, owner_id=owner).unattributed
             for owner in OWNERS]

    assert views[0] == views[1] == views[2]
    assert _counts(views[0].counts) == {
        "resource_demands": 1, "store_get_requests": 1,
        "container_operation_intents": 1, "preemptive_resource_demands": 1,
    }
    assert views[0].issues == ()
    assert views[0].healthy


def test_missing_references_stay_with_the_record_that_holds_them():
    """A's dangling reference is A's issue only; an ownerless one is unattributed."""
    store = MemoryPersistence()
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=1))
    state = store._state
    state.resource_demands["a-ghost"] = _demand("a-ghost", "ghost", 1, OWNER_A)
    state.resource_demands["b-dock"] = _demand("b-dock", "dock", 2, OWNER_B)
    state.resource_demands["legacy-ghost"] = _demand("legacy-ghost", "ghost", 3, None)
    state.store_get_requests["get-ghost"] = StoreGetRequest(
        request_id="get-ghost", store_name="ghost-store", requested_at=T0, sequence=1)

    a, b, c = (collect_runtime_diagnostics(store, owner_id=owner) for owner in OWNERS)

    assert [issue.message for issue in a.issues] == [
        "resource demand a-ghost references unknown resource ghost",
    ]
    assert b.issues == () and b.healthy
    assert c.issues == () and c.healthy
    assert a.unattributed == b.unattributed == c.unattributed
    assert [issue.message for issue in a.unattributed.issues] == [
        "resource demand legacy-ghost references unknown resource ghost",
        "store get request get-ghost references unknown store ghost-store",
    ]
    assert not a.unattributed.healthy
