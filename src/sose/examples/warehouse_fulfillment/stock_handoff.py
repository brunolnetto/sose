"""Shipped parcels, handed to the Warehouse Management stock ledger by boundary message (#1027).

Opt-in and outside the fulfillment tick: nothing here runs unless a composition
calls :func:`publish_shipments`, so fulfillment runs keep their bytes.

A ``warehouse_shipment`` (#1025) that leaves is a business fact Warehouse
Fulfillment owns. Its ``ship`` transition becomes one immutable boundary message
(ADR-0006) ``warehouse_fulfillment.shipment_shipped`` v1, from
``warehouse_fulfillment`` to ``warehouse_management``:

- identity: the shipment id and the ``ship`` occurrence, so a retry or a second
  publication of the same departure is the same message;
- causation: the durable ``ship`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the ship time;
- payload: the shipment id, its storefront order id, its origin warehouse, the
  ship time and its items (``line``, SKU key and quantity).
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .intake_chart import SHIPMENT_TYPE

CONTRACT_NAME = "warehouse_fulfillment.shipment_shipped"
CONTRACT_VERSION = 1
SOURCE = "warehouse_fulfillment"
DESTINATION = "warehouse_management"
TRANSITION = "entity.state_transition"


def shipment_message_id(shipment_id: str) -> str:
    """The message identity of a shipment's departure; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE, shipment_id, CONTRACT_NAME, CONTRACT_VERSION,
                            DESTINATION, "ship")


def shipment_message(shipment, ship_event) -> BoundaryMessage:
    """The boundary message of one shipment's ``ship`` transition."""
    values = shipment.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE, source_identity=shipment.id, destination_domain=DESTINATION,
        occurrence_key="ship", correlation_id=ship_event.correlation_id,
        causation_id=ship_event.event_id, causation_kind="event",
        produced_at=ship_event.occurred_at,
        payload={"shipment_id": shipment.id, "storefront_order_id": values["storefront_order_id"],
                 "origin_warehouse": values["origin_warehouse"],
                 "shipped_at": ship_event.occurred_at.isoformat(),
                 "items": [{"line": int(item["line"]), "sku": str(item["sku"]), "quantity": int(item["quantity"])}
                           for item in values["items"]]},
    )


def _is_ship(event, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == SHIPMENT_TYPE and event.owner_id == owner_id
            and event.payload.get("trigger") == "ship" and event.occurred_at <= until)


def pending_shipments(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Messages of the shipments of job ``owner_id`` shipped up to ``until`` not yet published."""
    departures = [event for event in persistence.events() if _is_ship(event, owner_id, until)]
    with persistence.transaction() as uow:
        return tuple(shipment_message(uow.get_entity(SHIPMENT_TYPE, event.entity_id), event)
                     for event in departures
                     if uow.get_boundary_message(shipment_message_id(event.entity_id)) is None)


def publish_shipments(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Publish every shipment of job ``owner_id`` shipped up to ``until`` once; return the new messages."""
    messages = pending_shipments(persistence, owner_id=owner_id, until=until)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return messages
