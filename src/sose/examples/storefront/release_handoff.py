"""The storefront's release, handed to Warehouse Fulfillment by boundary message (#1025).

Opt-in and outside the storefront's own tick: nothing here runs unless a
composition calls :func:`publish_releases`, so storefront runs keep their bytes.

A released ``storefront_order`` is a business fact the storefront owns. Its
``release`` transition becomes one immutable boundary message (ADR-0006)
``storefront.order_released`` v1, from ``storefront`` to
``warehouse_fulfillment``:

- identity: the order id and the ``release`` occurrence, so a retry or a second
  publication of the same release is the same message;
- causation: the durable ``release`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the release time;
- payload: the order id, the release time and the order's items, each with its
  ``line`` (the 0-based position in the order's ``lines``), SKU key and quantity.

The order item is the pair (``storefront_order_id``, ``line``).
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .foundation import DOMAIN, ORDER

CONTRACT_NAME = "storefront.order_released"
CONTRACT_VERSION = 1
DESTINATION = "warehouse_fulfillment"
TRANSITION = "entity.state_transition"


def order_items(order) -> list[dict[str, object]]:
    """The order's items as the contract carries them."""
    return [{"line": index, "sku": str(sku), "quantity": int(quantity)}
            for index, (sku, quantity, *_price) in enumerate(order.attributes["lines"])]


def release_message_id(order_id: str) -> str:
    """The message identity of an order's release; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", DOMAIN, order_id, CONTRACT_NAME, CONTRACT_VERSION,
                            DESTINATION, "release")


def release_message(order, release_event) -> BoundaryMessage:
    """The boundary message of one order's ``release`` transition."""
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=DOMAIN, source_identity=order.id, destination_domain=DESTINATION,
        occurrence_key="release", correlation_id=release_event.correlation_id,
        causation_id=release_event.event_id, causation_kind="event",
        produced_at=release_event.occurred_at,
        payload={"storefront_order_id": order.id,
                 "released_at": release_event.occurred_at.isoformat(),
                 "items": order_items(order)},
    )


def _is_release(event, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == ORDER and event.owner_id == owner_id
            and event.payload.get("trigger") == "release" and event.occurred_at <= until)


def pending_releases(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Messages of the releases of job ``owner_id`` up to ``until`` not yet published."""
    releases = [event for event in persistence.events() if _is_release(event, owner_id, until)]
    with persistence.transaction() as uow:
        # Only a release not yet published reads its order.
        return tuple(release_message(uow.get_entity(ORDER, event.entity_id), event) for event in releases
                     if uow.get_boundary_message(release_message_id(event.entity_id)) is None)


def publish_releases(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Publish every release of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a release already published is skipped, and a publication
    retried after a crash finds the same message identity.
    """
    messages = pending_releases(persistence, owner_id=owner_id, until=until)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return messages
