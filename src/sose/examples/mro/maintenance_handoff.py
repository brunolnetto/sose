"""Completed MRO work orders, reported back to the asset owner by boundary message (#1077).

Opt-in and outside the MRO job's own tick: nothing here runs unless a composition
calls :func:`publish_completions`.

An ``mro_maintenance_order`` that completes (its ``complete`` transition, at its
``due_at``) becomes one immutable boundary message (ADR-0006)
``mro.maintenance_completed`` v1, from ``mro`` back to the domain that requested
it (the order's ``requester_domain``). A call publishes to one ``destination``;
the orders of other asset owners are left to their own calls. The payload is
stable:

- identity: the work order id and the occurrence (``complete``);
- causation: the durable ``complete`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the completion time;
- payload: the work order id, the asset owner's job (``requester_owner``), the
  ``request_id`` it answers, the asset, the kind
  and ``completed_at``.
"""

from __future__ import annotations

from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from ..boundary_handoff import TransitionSource, pending_transitions, publish_transitions
from .maintenance_intake import ORDER_TYPE

CONTRACT_NAME = "mro.maintenance_completed"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = "mro"
# The first asset owner that consumes completions, for the organization inventory:
# a completion goes to whichever domain requested it, named by each call.
DESTINATION = "aviation"
OCCURRENCE = "complete"

__all__ = ["CONTRACT_NAME", "CONTRACT_VERSION", "completion_message", "completion_message_id",
           "pending_completions", "publish_completions"]


def completion_message_id(order_id: str, *, destination: str) -> str:
    """The message identity of a work order's completion; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", SOURCE_DOMAIN, order_id, CONTRACT_NAME, CONTRACT_VERSION,
                            destination, OCCURRENCE)


def completion_message(order, event, *, destination: str) -> BoundaryMessage | None:
    """The message of one work order's ``complete``; None when another asset owner requested it."""
    attributes = order.attributes
    if attributes["requester_domain"] != destination:
        return None
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=SOURCE_DOMAIN, source_identity=order.id, destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload={"maintenance_order_id": order.id, "requester_owner": attributes["requester_owner"],
                 "request_id": attributes["request_id"],
                 "asset_id": attributes["asset_id"], "asset_type": attributes["asset_type"],
                 "kind": attributes["kind"], "completed_at": event.occurred_at.isoformat()},
    )


def _handoff(owner_id: str, destination: str):
    source = TransitionSource(entity_type=ORDER_TYPE, trigger=OCCURRENCE, owner_id=owner_id,
                              reader=(CONTRACT_NAME, destination))

    def build(uow, event):
        return completion_message(uow.get_entity(ORDER_TYPE, event.entity_id), event, destination=destination)

    return source, {"message_id": partial(completion_message_id, destination=destination), "build": build}


def pending_completions(persistence, *, owner_id: str, until: datetime,
                        destination: str) -> tuple[BoundaryMessage, ...]:
    """Completions for ``destination`` of job ``owner_id`` up to ``until`` not yet published."""
    source, handoff = _handoff(owner_id, destination)
    return pending_transitions(persistence, source, until=until, **handoff)


def publish_completions(persistence, *, owner_id: str, until: datetime,
                        destination: str) -> tuple[BoundaryMessage, ...]:
    """Publish every completion for ``destination`` of job ``owner_id`` up to ``until`` once.

    Idempotent: a completion already published is skipped, and a publication
    retried after a crash finds the same message identity.
    """
    source, handoff = _handoff(owner_id, destination)
    return publish_transitions(persistence, source, until=until, **handoff)
