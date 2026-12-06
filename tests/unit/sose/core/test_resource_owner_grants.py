"""#718: a rebuilt resource queue commits grants only for its own owner's demands.

Owned managers (organization-attested jobs) share one namespace's resource ledger.
Another owner's pending demand keeps its place, and its capacity, in the rebuilt
ephemeral queue, but only its owner commits the grant, at its own logical clock.
Likewise only the owner finalizes its interrupted release intents. Unowned managers
(standalone jobs) and ownerless records keep the previous behavior.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sose.backends.simpy import SimPyBackend
from sose.core.resources import DurableResourceManager
from sose.core.runtime import ResourceDefinition, ResourceDemand, ResourceReleaseIntent
from sose.persistence.memory import MemoryPersistence

NOW = datetime(2026, 1, 1, 8, tzinfo=UTC)


def _ledger(capacity):
    persistence = MemoryPersistence()
    with persistence.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=capacity))
        for sequence, owner in enumerate(("owner:a", None, "owner:b"), start=1):
            uow.save_resource_demand(ResourceDemand(
                request_id=f"request:{owner}", resource_name="dock", priority=100,
                requested_at=NOW, sequence=sequence, owner_id=owner,
            ))
    return persistence


def _rebuild(persistence, owner_id):
    backend = SimPyBackend(origin=NOW)
    DurableResourceManager(persistence, owner_id=owner_id).rebuild_backend(backend)
    backend.run_until(NOW)


def _granted(persistence):
    return {reservation.request_id: reservation.owner_id
            for reservation in persistence.resource_reservations()}


def test_an_owned_rebuild_never_commits_another_owners_grant():
    persistence = _ledger(capacity=3)
    _rebuild(persistence, "owner:b")
    assert _granted(persistence) == {"request:None": None, "request:owner:b": "owner:b"}
    assert [demand.request_id for demand in persistence.resource_demands()] == [
        "request:owner:a",
    ]
    _rebuild(persistence, "owner:a")
    assert persistence.resource_demands() == ()
    assert _granted(persistence)["request:owner:a"] == "owner:a"


def test_another_owners_demand_keeps_its_place_and_capacity():
    persistence = _ledger(capacity=2)
    _rebuild(persistence, "owner:b")
    # owner:a's earlier demand holds the first unit in the queue without a commit;
    # the ownerless one takes the second; owner:b's own demand waits.
    assert _granted(persistence) == {"request:None": None}
    assert {demand.request_id for demand in persistence.resource_demands()} == {
        "request:owner:a", "request:owner:b",
    }


def test_an_unowned_rebuild_still_grants_every_demand():
    persistence = _ledger(capacity=3)
    _rebuild(persistence, None)
    assert _granted(persistence) == {
        "request:owner:a": "owner:a", "request:None": None, "request:owner:b": "owner:b",
    }


def test_only_its_owner_finalizes_an_interrupted_release():
    """Found as a flaky SQLite run: another owner's rebuild finalized a live release.

    SQLite has no release guard, so a rebuild cannot tell a live release from an
    interrupted one. An owned rebuild therefore leaves another owner's intent alone;
    the reservation stays held, since a pending intent is not a release.
    """
    persistence = MemoryPersistence()
    with persistence.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("dock", capacity=1))
    backend = SimPyBackend(origin=NOW)
    owner_a = DurableResourceManager(persistence, owner_id="owner:a")
    owner_a.rebuild_backend(backend)
    reservation = owner_a.ensure_requested(
        backend, resource_name="dock", request_id="held", requested_at=NOW,
    )
    intent = ResourceReleaseIntent(
        intent_id="intent:held", reservation_id=reservation.reservation_id,
        resource_name="dock", requested_at=NOW, owner_id="owner:a",
    )
    with persistence.transaction() as uow:
        uow.save_resource_release_intent(intent)

    _rebuild(persistence, "owner:b")
    assert persistence.resource_release_intents() == (intent,)
    assert persistence.resource_reservations() == (reservation,)
    _rebuild(persistence, "owner:a")
    assert persistence.resource_release_intents() == ()
    assert persistence.resource_reservations() == ()
