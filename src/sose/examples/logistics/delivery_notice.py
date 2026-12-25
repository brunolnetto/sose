"""The delivery notice, handed back to the storefront by boundary message (#1026).

Opt-in and outside the logistics job's own tick: nothing here runs unless a
composition calls :func:`publish_delivery_notices`, so logistics runs keep their
bytes.

A ``logistics_delivery`` that is delivered (its ``deliver`` transition) becomes
one immutable boundary message (ADR-0006) ``logistics.shipment_delivered`` v1,
from ``logistics`` to ``storefront``. It carries the observed delivery time,
which replaces the delivery the storefront assumed for the order:

- identity: the delivery id and the ``deliver`` occurrence;
- causation: the durable ``deliver`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the tick the delivery
  reading reached the job;
- payload: the delivery id, the warehouse shipment id, the storefront order id,
  the carrier of the delivery reading, ``delivered_at`` (its observation time)
  and the ``promised_at`` of the delivery.

The storefront does not consume it yet: the message is the durable fact for
the integrated run (#1029) to use.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from .fulfillment_intake import reading_id
from .intake_chart import DELIVERY, READING
from .route_plan import MAX_READINGS

CONTRACT_NAME = "logistics.shipment_delivered"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "logistics"
DESTINATION = "storefront"
TRANSITION = "entity.state_transition"
OCCURRENCE = "deliver"


def notice_message_id(delivery_id: str) -> str:
    """The message identity of a delivery's notice; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, delivery_id, CONTRACT_NAME,
                            CONTRACT_VERSION, DESTINATION, OCCURRENCE)


def _delivery_reading(uow, delivery) -> object:
    """The delivery's single ``delivered`` reading: its last one."""
    shipment_id = delivery.attributes["warehouse_shipment_id"]
    for sequence in range(MAX_READINGS, 0, -1):
        reading = uow.get_entity(READING, reading_id(shipment_id, sequence))
        if reading is not None:
            if reading.attributes["kind"] != "delivered":
                break
            return reading
    raise RuntimeError(f"delivery {delivery.id} has no delivery reading")


def notice_message(delivery, reading, deliver_event) -> BoundaryMessage:
    """The boundary message of one delivery's ``deliver`` transition."""
    attributes = delivery.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=delivery.id, destination_domain=DESTINATION,
        occurrence_key=OCCURRENCE, correlation_id=deliver_event.correlation_id,
        causation_id=deliver_event.event_id, causation_kind="event",
        produced_at=deliver_event.occurred_at,
        payload={"delivery_id": delivery.id,
                 "warehouse_shipment_id": attributes["warehouse_shipment_id"],
                 "storefront_order_id": attributes["storefront_order_id"],
                 "carrier": reading.attributes["carrier"],
                 "delivered_at": reading.attributes["observed_at"],
                 "promised_at": attributes["promised_at"]},
    )


def _is_delivery(event, owner_id: str, until: datetime) -> bool:
    return (event.name == TRANSITION and event.entity_type == DELIVERY and event.owner_id == owner_id
            and event.payload.get("trigger") == OCCURRENCE and event.occurred_at <= until)


def publish_delivery_notices(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Publish the notice of every delivery of job ``owner_id`` up to ``until`` once.

    Idempotent: a notice already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    deliveries = [event for event in persistence.events() if _is_delivery(event, owner_id, until)]
    with persistence.transaction() as uow:
        messages = []
        for event in deliveries:
            if uow.get_boundary_message(notice_message_id(event.entity_id)) is not None:
                continue
            delivery = uow.get_entity(DELIVERY, event.entity_id)
            messages.append(notice_message(delivery, _delivery_reading(uow, delivery), event))
    service = BoundaryService(persistence)
    for message in messages:
        service.publish(message)
    return tuple(messages)
