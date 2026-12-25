"""Shipments that left the warehouse, handed to Logistics by boundary message (#1026).

Opt-in and outside the fulfillment job's own tick: nothing here runs unless a
composition calls :func:`publish_shipments`, so fulfillment runs keep their bytes.

A ``warehouse_shipment`` of the Storefront intake (#1025) that leaves (its
``ship`` transition) becomes one immutable boundary message (ADR-0006)
``warehouse_fulfillment.shipment_shipped`` v1, from ``warehouse_fulfillment`` to
a destination domain (``logistics`` by default). Each destination gets its own
message per shipment, so a second consumer (such as ``warehouse_management``)
reads the same payload under its own identity. The payload is stable:

- identity: the shipment id and the ``ship`` occurrence, so a retry or a second
  publication of the same departure is the same message;
- causation: the durable ``ship`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the departure time;
- payload: the shipment id, the storefront order id, the shipment's sequence in
  its order, the origin warehouse, the departure time, the units and the items
  (``line``, SKU key and quantity, the storefront's own keys).
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .intake_chart import SHIPMENT_TYPE

CONTRACT_NAME = "warehouse_fulfillment.shipment_shipped"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "warehouse_fulfillment"
DESTINATION = "logistics"
TRANSITION = "entity.state_transition"
OCCURRENCE = "ship"


def shipment_message_id(shipment_id: str, *, destination: str = DESTINATION) -> str:
    """The message identity of a shipment's departure; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, shipment_id, CONTRACT_NAME,
                            CONTRACT_VERSION, destination, OCCURRENCE)


def shipment_message(shipment, ship_event, *, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one shipment's ``ship`` transition."""
    attributes = shipment.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=shipment.id, destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=ship_event.correlation_id,
        causation_id=ship_event.event_id, causation_kind="event",
        produced_at=ship_event.occurred_at,
        payload={"warehouse_shipment_id": shipment.id,
                 "storefront_order_id": attributes["storefront_order_id"],
                 "sequence": attributes["sequence"],
                 "origin_warehouse": attributes["origin_warehouse"],
                 "shipped_at": ship_event.occurred_at.isoformat(),
                 "units": attributes["units"], "items": attributes["items"]},
    )


def _is_departure(event, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == SHIPMENT_TYPE and event.owner_id == owner_id
            and event.payload.get("trigger") == OCCURRENCE and event.occurred_at <= until)


def pending_shipments(persistence, *, owner_id: str, until: datetime,
                      destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages to ``destination`` of the departures of job ``owner_id`` up to ``until`` not yet published."""
    departures = [event for event in persistence.events() if _is_departure(event, owner_id, until)]
    with persistence.transaction() as uow:
        return tuple(
            shipment_message(uow.get_entity(SHIPMENT_TYPE, event.entity_id), event, destination=destination)
            for event in departures
            if uow.get_boundary_message(shipment_message_id(event.entity_id, destination=destination)) is None)


def publish_shipments(persistence, *, owner_id: str, until: datetime,
                      destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every departure of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a departure already published is skipped, and a publication
    retried after a crash finds the same message identity.
    """
    messages = pending_shipments(persistence, owner_id=owner_id, until=until, destination=destination)
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return messages
