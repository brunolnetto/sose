"""Material requisitions received or declined, handed back to the requester by boundary message (#1077).

Opt-in and outside the P2P job's own tick: nothing here runs unless a composition
calls :func:`publish_material_receipts` and :func:`publish_material_declines`.

A ``p2p_requisition`` settles a ``p2p.material_requested`` demand in one of two
ways, each one immutable boundary message (ADR-0006) from ``p2p`` back to the
domain that requested it (the requisition's ``requester_domain``):

- ``p2p.material_received`` v1: its ``receive`` transition, at its ``due_at``;
- ``p2p.material_declined`` v1: its ``decline`` transition, when no contract for
  the SKU was in force at the purchase instant.

A call publishes to one ``destination``; the requisitions of other requesters
are left to their own calls (and their own read positions). The payload is
stable: the requisition id, the requesting job (``requester_owner``), the
``demand_id`` it settles, the site, the
material, the SKU, the units, the supplier (null when declined) and the
transition time (``received_at`` or ``declined_at``); a decline also carries
``retry_at``, the next start of a contract for the SKU, or null.
"""

from __future__ import annotations

from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from ..boundary_handoff import TransitionSource, pending_transitions, publish_transitions
from .requisition import REQUISITION_TYPE

RECEIVED_CONTRACT_NAME = "p2p.material_received"
DECLINED_CONTRACT_NAME = "p2p.material_declined"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "p2p"
# The first requester that consumes the outcomes, for the organization inventory:
# an outcome goes to whichever domain requested it, named by each call.
DESTINATION = "manufacturing"
RECEIVED, DECLINED = "receive", "decline"
# occurrence -> (contract name, payload key of the transition time)
OUTCOMES = {RECEIVED: (RECEIVED_CONTRACT_NAME, "received_at"), DECLINED: (DECLINED_CONTRACT_NAME, "declined_at")}


def material_receipt_message_id(requisition_id: str, *, destination: str, occurrence: str = RECEIVED) -> str:
    """The message identity of a requisition's outcome; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, requisition_id, OUTCOMES[occurrence][0],
                            CONTRACT_VERSION, destination, occurrence)


def material_receipt_message(order, event, *, destination: str) -> BoundaryMessage | None:
    """The message of one requisition's ``receive`` or ``decline``; None when it is another requester's."""
    attributes = order.attributes
    if attributes["requester_domain"] != destination:
        return None
    occurrence = event.payload["trigger"]
    contract_name, time_key = OUTCOMES[occurrence]
    return BoundaryMessage.create(
        contract_name=contract_name, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=order.id, destination_domain=destination,
        occurrence_key=occurrence, correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload={"requisition_id": order.id, "requester_owner": attributes["requester_owner"],
                 "demand_id": attributes["demand_id"], "site": attributes["site"],
                 "material": attributes["material"], "sku": attributes["sku"], "quantity": attributes["quantity"],
                 "supplier": attributes["supplier"], time_key: event.occurred_at.isoformat(),
                 **({"retry_at": attributes["retry_at"]} if occurrence == DECLINED else {})},
    )


def _publish(persistence, occurrence: str, *, owner_id: str, until: datetime, destination: str,
             publish=publish_transitions) -> tuple[BoundaryMessage, ...]:
    source = TransitionSource(entity_type=REQUISITION_TYPE, trigger=occurrence, owner_id=owner_id,
                              reader=(OUTCOMES[occurrence][0], destination))

    def build(uow, event):
        return material_receipt_message(uow.get_entity(REQUISITION_TYPE, event.entity_id), event,
                                        destination=destination)

    return publish(persistence, source, until=until, build=build,
                   message_id=partial(material_receipt_message_id, destination=destination, occurrence=occurrence))


def pending_material_receipts(persistence, *, owner_id: str, until: datetime,
                              destination: str) -> tuple[BoundaryMessage, ...]:
    """Receipts for ``destination`` of job ``owner_id`` up to ``until`` not yet published."""
    return _publish(persistence, RECEIVED, owner_id=owner_id, until=until, destination=destination,
                    publish=pending_transitions)


def publish_material_receipts(persistence, *, owner_id: str, until: datetime,
                              destination: str) -> tuple[BoundaryMessage, ...]:
    """Publish every receipt for ``destination`` of job ``owner_id`` up to ``until`` once.

    Idempotent: a receipt already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    return _publish(persistence, RECEIVED, owner_id=owner_id, until=until, destination=destination)


def publish_material_declines(persistence, *, owner_id: str, until: datetime,
                              destination: str) -> tuple[BoundaryMessage, ...]:
    """Publish every declined requisition for ``destination`` of job ``owner_id`` up to ``until`` once."""
    return _publish(persistence, DECLINED, owner_id=owner_id, until=until, destination=destination)
