"""Purchase orders received from the supplier, handed to the warehouse by boundary message (#1028).

Opt-in and outside the P2P job's own tick: nothing here runs unless a composition
calls :func:`publish_receipts`, so P2P runs keep their bytes.

A ``p2p_purchase_order`` of the supplier population that is received (its
``receive`` transition, at its ``due_at``) becomes one immutable boundary message
(ADR-0006) ``p2p.goods_received`` v1, from ``p2p`` to a destination domain
(``warehouse_management`` by default). The payload is stable:

- identity: the purchase order id and the ``receive`` occurrence, so a retry or a
  second publication of the same receipt is the same message;
- causation: the durable ``receive`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the receipt time;
- payload: the purchase order id, the warehouse reorder it buys
  (``replenishment_id``), the warehouse, the SKU, the received units, the
  supplier and the receipt time.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .population_chart import PURCHASE_TYPE

CONTRACT_NAME = "p2p.goods_received"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "p2p"
DESTINATION = "warehouse_management"
TRANSITION = "entity.state_transition"
OCCURRENCE = "receive"


def receipt_message_id(purchase_order_id: str, *, destination: str = DESTINATION) -> str:
    """The message identity of a purchase order's receipt; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, purchase_order_id, CONTRACT_NAME,
                            CONTRACT_VERSION, destination, OCCURRENCE)


def receipt_message(order, receive_event, *, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one purchase order's ``receive`` transition."""
    attributes = order.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=order.id, destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=receive_event.correlation_id,
        causation_id=receive_event.event_id, causation_kind="event",
        produced_at=receive_event.occurred_at,
        payload={"purchase_order_id": order.id, "replenishment_id": attributes["replenishment_id"],
                 "warehouse": attributes["warehouse"], "sku": attributes["sku"],
                 "quantity": attributes["quantity"], "supplier": attributes["supplier"],
                 "received_at": receive_event.occurred_at.isoformat()},
    )


def _is_receipt(event, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == PURCHASE_TYPE and event.owner_id == owner_id
            and event.payload.get("trigger") == OCCURRENCE and event.occurred_at <= until)


def pending_receipts(persistence, *, owner_id: str, until: datetime,
                     destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages to ``destination`` of the receipts of job ``owner_id`` up to ``until`` not yet published."""
    receipts = [event for event in persistence.events() if _is_receipt(event, owner_id, until)]
    with persistence.transaction() as uow:
        return tuple(
            receipt_message(uow.get_entity(PURCHASE_TYPE, event.entity_id), event, destination=destination)
            for event in receipts
            if uow.get_boundary_message(receipt_message_id(event.entity_id, destination=destination)) is None)


def publish_receipts(persistence, *, owner_id: str, until: datetime,
                     destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every receipt of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a receipt already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    messages = pending_receipts(persistence, owner_id=owner_id, until=until, destination=destination)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return messages
