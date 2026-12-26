"""Supplier reorders of the warehouse network, handed to Procure-to-Pay by boundary message (#1028).

Opt-in and outside the Warehouse Management job's own tick: nothing here runs
unless a composition calls :func:`publish_replenishments`, so network runs keep
their bytes. It is meant for a network with ``purchasing``, whose supplier
replenishments wait for the receipt or decline P2P reports (``network_purchases``).

A ``warehouse_replenishment`` that is ordered (its ``order`` transition) becomes
one immutable boundary message (ADR-0006)
``warehouse_management.replenishment_ordered`` v1, from ``warehouse_management``
to a destination domain (``p2p`` by default). The payload is stable:

- identity: the replenishment id and the ``order`` occurrence, so a retry or a
  second publication of the same reorder is the same message;
- causation: the durable ``order`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the reorder time;
- payload: the replenishment id, its position, the warehouse, the SKU, the
  ordered units and the reorder time.
"""

from __future__ import annotations

from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from ..boundary_handoff import (
    TransitionSource,
    entity_message,
    pending_transitions,
    publish_transitions,
)
from .network_chart import REPLENISHMENT_TYPE

CONTRACT_NAME = "warehouse_management.replenishment_ordered"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "warehouse_management"
DESTINATION = "p2p"
TRANSITION = "entity.state_transition"
OCCURRENCE = "order"


def replenishment_message_id(replenishment_id: str, *, destination: str = DESTINATION) -> str:
    """The message identity of a reorder; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, replenishment_id, CONTRACT_NAME,
                            CONTRACT_VERSION, destination, OCCURRENCE)


def replenishment_message(order, order_event, *, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one replenishment's ``order`` transition."""
    attributes = order.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=order.id, destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=order_event.correlation_id,
        causation_id=order_event.event_id, causation_kind="event",
        produced_at=order_event.occurred_at,
        payload={"replenishment_id": order.id, "position_id": attributes["position_id"],
                 "warehouse": attributes["warehouse"], "sku": attributes["sku"],
                 "quantity": attributes["quantity"], "ordered_at": attributes["ordered_at"]},
    )


def _source(owner_id: str, destination: str) -> TransitionSource:
    return TransitionSource(entity_type=REPLENISHMENT_TYPE, trigger=OCCURRENCE, owner_id=owner_id,
                            reader=(CONTRACT_NAME, destination))


def _handoff(destination: str) -> dict[str, object]:
    return {"message_id": partial(replenishment_message_id, destination=destination),
            "build": entity_message(REPLENISHMENT_TYPE, partial(replenishment_message, destination=destination))}


def pending_replenishments(persistence, *, owner_id: str, until: datetime,
                           destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages to ``destination`` of the reorders of job ``owner_id`` up to ``until`` not yet published."""
    return pending_transitions(persistence, _source(owner_id, destination), until=until, **_handoff(destination))


def publish_replenishments(persistence, *, owner_id: str, until: datetime,
                           destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every reorder of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a reorder already published is skipped, and a publication retried
    after a crash finds the same message identity. Each call reads only the events
    appended since the last one (``boundary_handoff``, #1042).
    """
    return publish_transitions(persistence, _source(owner_id, destination), until=until, **_handoff(destination))
