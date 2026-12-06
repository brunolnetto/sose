"""#717: conformance of the derived, owner-qualified organization snapshot (#496).

Complements ``test_organization_snapshot`` (projection, digest across restart and
adapters, foreign movers, missing command, coherent view), ``test_owned_resource_queue``,
``test_component_job_assembly_conformance`` (absent/unattested/attested checkpoints)
and ``test_snapshot_receipt_verification`` with:

- every included transition belongs to exactly one component, by owner and type;
- one StateChart type shared by two owners attributes each machine to its mover;
- a machine moved only by an owner outside the organization stays unattributed;
- a repeated event identity fails closed;
- a checkpoint attested to another binding fails the snapshot;
- ownerless and foreign-owner resource records are not attributed and leave the
  digest unchanged; a pending release intent is not a release;
- the snapshot opens no write transaction and changes no durable family;
- the digest is SHA-256 over the documented canonical JSON.

Memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL.
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256

import pytest

from sose.backends.simpy import SimPyBackend
from sose.composition.observation import _component_entity_types
from sose.composition.organization import OrganizationDefinition, ProcessComponent
from sose.composition.organization_snapshot import snapshot_organization
from sose.core.events import DomainEvent
from sose.core.resources import DurableResourceManager
from sose.core.runtime import ResourceDefinition
from sose.domain.entity import Entity
from sose.persistence.memory import MemoryPersistence
from tests.integration.sose.composition.test_attested_component_jobs import (  # noqa: F401
    opener,
)
from tests.support import organization_workers as org

# ``opener`` is an imported fixture requested by name.
# ruff: noqa: F811
T0 = datetime(2026, 12, 1, 8, tzinfo=UTC)
TRANSITION = "entity.state_transition"


def snapshot(store, spec=None):
    return snapshot_organization(spec or org.definition(), store, **org.admission())


def workload(store):
    for job_id in (org.FULFILL, org.WAREHOUSE):
        org.run_component(store, job_id, "worker")


def append(store, event_id, owner, entity_type, entity_id, to_state="b", name=TRANSITION):
    with store.transaction() as uow:
        uow.append_event(DomainEvent(
            event_id=event_id, name=name, entity_type=entity_type, entity_id=entity_id,
            occurred_at=T0, owner_id=owner,
            payload={"trigger": "t", "from_state": "a", "to_state": to_state},
        ))


def test_every_included_transition_belongs_to_one_component_by_owner_and_type(opener):
    store = opener()
    workload(store)
    result = snapshot(store)
    events = {event.event_id: event for event in store.events()}
    declared = _component_entity_types(
        org.definition().components, org.admission()["catalog"],
    )
    included, machine_keys = [], []
    for component in result.components:
        types = declared[component.owner_id]
        for event_id in component.transition_event_ids:
            event = events[event_id]
            assert event.name == TRANSITION
            assert event.owner_id == component.owner_id and event.entity_type in types
        for machine in component.machines:
            assert machine.entity_type in types
            assert machine.last_event_id in component.transition_event_ids
        included += component.transition_event_ids
        machine_keys += [(m.entity_type, m.entity_id) for m in component.machines]
    # Each transition and each machine is in at most one component ...
    assert len(included) == len(set(included))
    assert len(machine_keys) == len(set(machine_keys))
    # ... never also unattributed ...
    assert not set(machine_keys) & {row[:2] for row in result.unattributed_machines}
    # ... and, every chart being declared, every organization transition is included.
    owners = {component.owner_id for component in org.definition().components}
    assert sorted(included) == sorted(
        event.event_id for event in events.values()
        if event.name == TRANSITION and event.owner_id in owners
    )


TWO_FULFILLERS = OrganizationDefinition(
    organization_id="org:two-fulfillers", version=1,
    components=(
        ProcessComponent("east", "warehouse_fulfillment", "owner:east", ("FulfillmentOrderChart",)),
        ProcessComponent("west", "warehouse_fulfillment", "owner:west", ("FulfillmentOrderChart",)),
    ),
)
ORDER = "warehouse_fulfillment_order"


def _moved(store, event_id, owner, entity_id, state):
    append(store, event_id, owner, ORDER, entity_id, to_state=state)
    with store.transaction() as uow:
        uow.save_entity(Entity(id=entity_id, entity_type=ORDER, state=state))


def test_one_type_shared_by_two_owners_attributes_each_machine_to_its_mover(opener):
    store = opener()
    _moved(store, "east-1", "owner:east", "order-east", "picking")
    _moved(store, "west-1", "owner:west", "order-west", "packed")
    east, west = snapshot(store, TWO_FULFILLERS).components
    assert [(m.entity_id, m.state, m.last_event_id) for m in east.machines] == [
        ("order-east", "picking", "east-1"),
    ]
    assert [(m.entity_id, m.state, m.last_event_id) for m in west.machines] == [
        ("order-west", "packed", "west-1"),
    ]
    assert (east.transition_event_ids, west.transition_event_ids) == (("east-1",), ("west-1",))


def test_a_machine_moved_only_outside_the_organization_stays_unattributed(opener):
    """The component declaring the type does not inherit a foreign owner's machine."""
    store = opener()
    _moved(store, "foreign-1", "owner:foreign-org", "order-foreign", "picking")
    result = snapshot(store, TWO_FULFILLERS)
    assert all(component.machines == () for component in result.components)
    assert all(component.transition_event_ids == () for component in result.components)
    assert result.unattributed_machines == ((ORDER, "order-foreign", "picking"),)


@pytest.mark.parametrize("name", [TRANSITION, "unrelated.event"])
def test_a_repeated_event_identity_fails_closed(opener, name):
    store = opener()
    workload(store)
    fulfillment = snapshot(store).components[0]
    event_id = fulfillment.transition_event_ids[0]
    # Another owner's event (any family, any entity) reusing an included event_id.
    write = lambda: append(store, event_id, "owner:foreign-org", "elsewhere", "x", name=name)
    if type(store).__name__ == "PostgresPersistence":
        # PostgreSQL refuses the repeated identity on write; nothing reaches a view.
        with pytest.raises(ValueError, match="conflicting PostgreSQL durable event ID"):
            write()
        return
    write()
    with pytest.raises(ValueError, match="duplicate durable event identity"):
        snapshot(store)


def test_a_checkpoint_attested_to_another_binding_fails_the_snapshot(opener):
    store = opener()
    workload(store)
    with pytest.raises(ValueError, match="another organizational binding"):
        snapshot(store, replace(org.definition(), version=2))


def _queue(store, owner_id, request_id):
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store, owner_id=owner_id)
    manager.rebuild_backend(backend)
    manager.request(backend, resource_name="dock", request_id=request_id, requested_at=T0)
    backend.run_until(backend.now)
    return manager, backend


def _dock(store):
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=3))


def test_ownerless_and_foreign_resource_records_are_not_attributed(opener):
    store = opener()
    _dock(store)
    baseline = snapshot(store)
    _queue(store, None, "ownerless")
    _queue(store, "owner:foreign-org", "foreign")
    assert store.resource_reservations(), "the records exist in the namespace"
    unowned = snapshot(store)
    assert all(component.resource_queue == () for component in unowned.components)
    assert unowned.digest == baseline.digest
    _queue(store, org.FULFILL, "owned")
    owned = snapshot(store)
    fulfillment, warehouse = owned.components
    assert {record.kind for record in fulfillment.resource_queue} == {"reservation"}
    assert warehouse.resource_queue == () and owned.digest != baseline.digest


def test_a_pending_release_intent_is_not_presented_as_a_release(opener, monkeypatch):
    store = opener()
    _dock(store)
    manager, backend = _queue(store, org.FULFILL, "held")
    (reservation,) = store.resource_reservations()
    # The worker stops between the durable intent and its finalization.
    monkeypatch.setattr(DurableResourceManager, "_finalize_release_intent",
                        lambda *_args: None)
    assert manager.release(backend, reservation.reservation_id)
    monkeypatch.undo()
    queue = snapshot(store).components[0].resource_queue
    assert [(r.kind, r.sequence) for r in queue] == [
        ("release_intent", None), ("reservation", reservation.sequence),
    ]
    assert queue[1].record_id == reservation.reservation_id
    # Only the finalized release removes both records.
    DurableResourceManager(store, owner_id=org.FULFILL).rebuild_backend(
        SimPyBackend(origin=T0))
    assert snapshot(store).components[0].resource_queue == ()


def test_the_snapshot_opens_no_transaction_and_changes_no_durable_family(opener, monkeypatch):
    store = opener()
    workload(store)
    _dock(store)
    _queue(store, org.FULFILL, "owned")
    before = (org.durable_state(store), store.writer_epoch(),
              tuple(store.scoped_writer_epoch(job) for job in (org.FULFILL, org.WAREHOUSE)))

    def refused(*_args, **_kwargs):
        raise AssertionError("the snapshot opened a write transaction")

    monkeypatch.setattr(store, "transaction", refused)
    result = snapshot(store)
    monkeypatch.undo()
    assert (org.durable_state(store), store.writer_epoch(),
            tuple(store.scoped_writer_epoch(job) for job in (org.FULFILL, org.WAREHOUSE))) == before
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.digest = "forged"


def _plain(value):
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if dataclasses.is_dataclass(value):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    return value


def test_the_digest_is_sha256_over_the_documented_canonical_json():
    """Optional fields enter the digest only when nonempty: older digests hold."""
    store = MemoryPersistence()
    workload(store)
    _dock(store)
    for owner, request in ((None, "ownerless"), (org.FULFILL, "owned")):
        _queue(store, owner, request)
    result = snapshot(store)
    body = _plain(result)
    del body["digest"]
    if not result.physical_pools:
        del body["physical_pools"]
    for component, raw in zip(result.components, body["components"], strict=True):
        if not component.resource_queue:
            del raw["resource_queue"]
    assert result.components[0].resource_queue and not result.components[1].resource_queue
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, default=str)
    assert result.digest == sha256(canonical.encode("utf-8")).hexdigest()
    assert snapshot(MemoryPersistence()).digest != result.digest
