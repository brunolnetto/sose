"""``BoundaryService.claim_delivery`` (#1042): lease one known delivery, as ``claim_next`` would."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from sose.composition.boundary import BoundaryConsumerRegistry, BoundaryMessage, BoundaryService
from sose.composition.model import BoundaryDelivery
from sose.persistence.memory import MemoryPersistence

NOW = datetime(2026, 10, 8, 12, 0, 0)
H = timedelta(hours=1)
CONTRACT = ("o2c.fulfillment_requested", 1)


def _message(key: str, **changes) -> BoundaryMessage:
    values = {"causation_id": None, "produced_at": NOW, **changes}
    return BoundaryMessage.create(
        contract_name=CONTRACT[0], contract_version=CONTRACT[1], source_domain="order_to_cash",
        source_identity=f"order-{key}", destination_domain="warehouse_fulfillment", occurrence_key=key,
        correlation_id="corr", payload={"key": key}, **values)


def _claim(service, delivery_id: str, *, owner: str = "worker", now=NOW, **filters):
    return service.claim_delivery(delivery_id=delivery_id, owner_id=owner, now=now, lease_duration=H,
                                  **filters)


def _twin_stores(*messages):
    stores = (MemoryPersistence(), MemoryPersistence())
    for store in stores:
        for message in messages:
            BoundaryService(store).publish(message)
    return [BoundaryService(store) for store in stores]


def test_it_leases_what_claim_next_leases_for_the_message() -> None:
    message = _message("a")
    by_delivery, by_message = _twin_stores(_message("earlier", produced_at=NOW - H), message)
    delivery_id = BoundaryDelivery.pending(message).delivery_id
    lease = _claim(by_delivery, delivery_id, destination_domain="warehouse_fulfillment",
                   accepted_contracts=frozenset({CONTRACT}))
    assert lease == by_message.claim_next(owner_id="worker", now=NOW, lease_duration=H,
                                          destination_domain="warehouse_fulfillment",
                                          accepted_contracts=frozenset({CONTRACT}), message_id=message.message_id)
    assert by_delivery.delivery(delivery_id) == by_message.delivery(delivery_id)
    # A live lease is not leased again; an expired one is, with a higher epoch.
    assert _claim(by_delivery, delivery_id, owner="other") is None
    again = _claim(by_delivery, delivery_id, owner="other", now=NOW + 2 * H)
    assert again.epoch == lease.epoch + 1


def test_it_refuses_what_claim_next_would_not_lease() -> None:
    first = _message("first")
    follower = _message("follower", causation_id=first.message_id, causation_kind="boundary")
    service = BoundaryService(MemoryPersistence())
    for message in (first, follower):
        service.publish(message)
    first_id = BoundaryDelivery.pending(first).delivery_id
    assert _claim(service, "unknown-delivery") is None
    assert _claim(service, first_id, destination_domain="storefront") is None
    assert _claim(service, first_id, accepted_contracts=frozenset({("other.contract", 1)})) is None
    # Its causal predecessor is not consumed yet.
    assert _claim(service, BoundaryDelivery.pending(follower).delivery_id) is None
    lease = _claim(service, first_id)
    registry = BoundaryConsumerRegistry()
    registry.register(destination_domain="warehouse_fulfillment", contract_name=CONTRACT[0],
                      contract_version=CONTRACT[1], handler=lambda message, uow: "effect")
    service.consume(lease=lease, registry=registry, now=NOW)
    assert _claim(service, first_id, now=NOW + 2 * H) is None  # consumed


def test_it_validates_the_request() -> None:
    service = BoundaryService(MemoryPersistence())
    with pytest.raises(ValueError, match="owner_id"):
        _claim(service, "d", owner=" ")
    with pytest.raises(ValueError, match="delivery_id must be a nonempty string"):
        _claim(service, "")
    with pytest.raises(ValueError, match="lease_duration"):
        service.claim_delivery(delivery_id="d", owner_id="w", now=NOW, lease_duration=-H)


def test_a_delivery_without_its_message_is_an_error() -> None:
    store = MemoryPersistence()
    message = _message("a")
    BoundaryService(store).publish(message)
    delivery = BoundaryDelivery.pending(message)
    with store.transaction() as uow:
        uow.save_boundary_delivery(replace(delivery, delivery_id="orphan", message_id="missing"))
    with pytest.raises(RuntimeError, match="missing message: orphan"):
        _claim(BoundaryService(store), "orphan")
