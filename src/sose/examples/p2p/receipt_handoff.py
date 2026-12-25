"""Purchase orders received or declined, handed to the warehouse by boundary message (#1028).

Opt-in and outside the P2P job's own tick: nothing here runs unless a composition
calls :func:`publish_receipts` and :func:`publish_declines`, so P2P runs keep their
bytes.

A ``p2p_purchase_order`` of the supplier population settles a warehouse reorder
in one of two ways, each one immutable boundary message (ADR-0006) from ``p2p`` to
a destination domain (``warehouse_management`` by default):

- ``p2p.goods_received`` v1: its ``receive`` transition, at its ``due_at``;
- ``p2p.purchase_declined`` v1: its ``decline`` transition, when no contract for
  the SKU was in force at the purchase instant, so the warehouse can cancel the
  reorder and order again.

The payload is stable:

- identity: the purchase order id and the occurrence (``receive`` or
  ``decline``), so a retry or a second publication is the same message;
- causation: the durable transition event (``causation_kind`` is ``event``), with
  its correlation; ``produced_at`` is the transition time;
- payload: the purchase order id, the warehouse reorder it settles
  (``replenishment_id``), the warehouse, the SKU, the units, the supplier (null
  when declined) and the transition time (``received_at`` or ``declined_at``); a
  decline also carries ``retry_at``, the next start of a contract for the SKU, or
  null when none starts later.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .population_chart import PURCHASE_TYPE

CONTRACT_NAME = "p2p.goods_received"
DECLINED_CONTRACT_NAME = "p2p.purchase_declined"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "p2p"
DESTINATION = "warehouse_management"
TRANSITION = "entity.state_transition"
OCCURRENCE = "receive"
DECLINED_OCCURRENCE = "decline"
# occurrence -> (contract name, payload key of the transition time)
OUTCOMES = {OCCURRENCE: (CONTRACT_NAME, "received_at"), DECLINED_OCCURRENCE: (DECLINED_CONTRACT_NAME, "declined_at")}


def receipt_message_id(purchase_order_id: str, *, destination: str = DESTINATION,
                       occurrence: str = OCCURRENCE) -> str:
    """The message identity of a purchase order's outcome; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, purchase_order_id, OUTCOMES[occurrence][0],
                            CONTRACT_VERSION, destination, occurrence)


def receipt_message(order, event, *, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one purchase order's ``receive`` or ``decline`` transition."""
    occurrence = event.payload["trigger"]
    contract_name, time_key = OUTCOMES[occurrence]
    attributes = order.attributes
    return BoundaryMessage.create(
        contract_name=contract_name, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=order.id, destination_domain=destination,
        occurrence_key=occurrence, correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload={"purchase_order_id": order.id, "replenishment_id": attributes["replenishment_id"],
                 "warehouse": attributes["warehouse"], "sku": attributes["sku"],
                 "quantity": attributes["quantity"], "supplier": attributes["supplier"],
                 time_key: event.occurred_at.isoformat(),
                 **({"retry_at": attributes["retry_at"]} if occurrence == DECLINED_OCCURRENCE else {})},
    )


def _is_outcome(event, occurrence: str, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == PURCHASE_TYPE and event.owner_id == owner_id
            and event.payload.get("trigger") == occurrence and event.occurred_at <= until)


def _pending(persistence, occurrence: str, *, owner_id: str, until: datetime,
             destination: str) -> tuple[BoundaryMessage, ...]:
    events = [event for event in persistence.events() if _is_outcome(event, occurrence, owner_id, until)]
    with persistence.transaction() as uow:
        return tuple(
            receipt_message(uow.get_entity(PURCHASE_TYPE, event.entity_id), event, destination=destination)
            for event in events
            if uow.get_boundary_message(receipt_message_id(event.entity_id, destination=destination,
                                                           occurrence=occurrence)) is None)


def _publish(persistence, occurrence: str, *, owner_id: str, until: datetime,
             destination: str) -> tuple[BoundaryMessage, ...]:
    messages = _pending(persistence, occurrence, owner_id=owner_id, until=until, destination=destination)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return messages


def pending_receipts(persistence, *, owner_id: str, until: datetime,
                     destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages to ``destination`` of the receipts of job ``owner_id`` up to ``until`` not yet published."""
    return _pending(persistence, OCCURRENCE, owner_id=owner_id, until=until, destination=destination)


def publish_receipts(persistence, *, owner_id: str, until: datetime,
                     destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every receipt of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a receipt already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    return _publish(persistence, OCCURRENCE, owner_id=owner_id, until=until, destination=destination)


def publish_declines(persistence, *, owner_id: str, until: datetime,
                     destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every declined purchase of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent, like :func:`publish_receipts`.
    """
    return _publish(persistence, DECLINED_OCCURRENCE, owner_id=owner_id, until=until, destination=destination)
