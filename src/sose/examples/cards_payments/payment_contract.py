"""Payment requests from a billing domain to Cards & Payments (#1077, ADR-0006).

A shared contract, one immutable boundary message per fact. Nothing here
runs unless a composition calls the publishers, so the domains' runs keep their
bytes.

``billing.payment_requested`` v1, from any billing domain (the producer) to
``cards_payments``: one transition of one entity asks for a payment
(:class:`RequestSource`, :func:`publish_payment_requests`).

- identity: the requesting job (owner) and entity (``source_identity`` is
  ``<owner>/<entity id>``) and the ``request`` occurrence, so a retry or a second
  publication is the same message, and two requesters never share an identity;
- causation: the producer's durable transition event; ``produced_at`` is its time;
- payload: ``request_id`` (the requesting entity id), ``requester_entity_type``,
  ``amount_minor`` (a positive integer in minor units), ``currency`` and
  ``requested_at``.

The outcome goes back by ``billing.payment_outcome`` v1
(:mod:`~sose.examples.cards_payments.payment_outcome`).

Cards & Payments reads no producer field beyond the payload, so any domain can
bill through it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from ..boundary_handoff import (
    TransitionSource,
    entity_message,
    publish_transitions,
    source_identity,
)

REQUEST_CONTRACT_NAME = "billing.payment_requested"
CONTRACT_VERSION = 1
PAYMENTS_DOMAIN = "cards_payments"
# The first requester (organization inventory, #1076); any billing domain may request.
SOURCE_DOMAIN = "order_to_cash"
DESTINATION = PAYMENTS_DOMAIN
PAYMENT_TYPE = "card_payment"
REQUEST_OCCURRENCE = "request"

Amount = Callable[[object], tuple[int, str]]
"""Reads ``(amount_minor, currency)`` of the requesting entity."""


@dataclass(frozen=True, slots=True)
class RequestSource:
    """The transition of a billing domain that asks for a payment: ``entity_type``/``event`` of ``domain``."""

    domain: str
    entity_type: str
    event: str
    amount: Amount


def request_message_id(source_domain: str, owner_id: str, request_id: str, *,
                       destination: str = PAYMENTS_DOMAIN) -> str:
    """The message identity of one payment request; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", source_domain, source_identity(owner_id, request_id),
                            REQUEST_CONTRACT_NAME, CONTRACT_VERSION, destination, REQUEST_OCCURRENCE)


def request_message(entity, transition, *, source: RequestSource,
                    destination: str = PAYMENTS_DOMAIN) -> BoundaryMessage:
    """The boundary message of one entity's payment request."""
    amount_minor, currency = source.amount(entity)
    if type(amount_minor) is not int or amount_minor <= 0:
        raise ValueError(f"{source.entity_type} {entity.id}: a payment request needs a positive "
                         f"amount_minor, not {amount_minor!r}")
    return BoundaryMessage.create(
        contract_name=REQUEST_CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=source.domain, source_identity=source_identity(transition.owner_id, entity.id),
        destination_domain=destination, occurrence_key=REQUEST_OCCURRENCE, correlation_id=transition.correlation_id,
        causation_id=transition.event_id, causation_kind="event", produced_at=transition.occurred_at,
        payload={"request_id": entity.id, "requester_entity_type": source.entity_type,
                 "amount_minor": amount_minor, "currency": currency,
                 "requested_at": transition.occurred_at.isoformat()},
    )


def publish_payment_requests(persistence, source: RequestSource, *, owner_id: str, until: datetime,
                             destination: str = PAYMENTS_DOMAIN) -> tuple[BoundaryMessage, ...]:
    """Publish every ``source`` request of job ``owner_id`` up to ``until`` once; return the new messages."""
    return publish_transitions(
        persistence,
        TransitionSource(entity_type=source.entity_type, trigger=source.event, owner_id=owner_id,
                         reader=(REQUEST_CONTRACT_NAME, source.domain, destination)),
        until=until, message_id=partial(request_message_id, source.domain, owner_id, destination=destination),
        build=entity_message(source.entity_type, partial(request_message, source=source, destination=destination)))
