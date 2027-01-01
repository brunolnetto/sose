"""Payment requests and their outcomes, between a billing domain and Cards & Payments (#1077, ADR-0006).

Two shared contracts, each one immutable boundary message per fact. Nothing here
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

``billing.payment_outcome`` v1, from ``cards_payments`` back to the domain that
asked (the request message's source domain, kept on the payment as
``requester_domain``): the ``authorize`` or ``decline`` transition of the
``card_payment`` the request created (:func:`publish_payment_outcomes`).

- identity: the deciding job (owner), the payment id and the ``outcome`` occurrence;
- causation: the payment's durable decision event; ``produced_at`` is its time;
- payload: ``request_id``, ``requester_entity_type``, ``payment_id``,
  ``outcome`` (``authorized`` or ``declined``), ``amount_minor``, ``currency``,
  ``request_message_id`` and ``decided_at``.

Cards & Payments reads no producer field beyond the payload, so any domain can
bill through it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from sose.composition.model import BoundaryMessage
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id

from ..boundary_handoff import (
    TransitionSource,
    entity_message,
    publish_transitions,
    source_identity,
)

REQUEST_CONTRACT_NAME = "billing.payment_requested"
OUTCOME_CONTRACT_NAME = "billing.payment_outcome"
CONTRACT_VERSION = 1
PAYMENTS_DOMAIN = "cards_payments"
PAYMENT_TYPE = "card_payment"
REQUEST_OCCURRENCE = "request"
OUTCOME_OCCURRENCE = "outcome"
# payment transition -> outcome
OUTCOMES = {"authorize": "authorized", "decline": "declined"}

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


def outcome_message_id(owner_id: str, payment_id: str, requester_domain: str) -> str:
    """The message identity of one payment's outcome; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", PAYMENTS_DOMAIN, source_identity(owner_id, payment_id),
                            OUTCOME_CONTRACT_NAME, CONTRACT_VERSION, requester_domain, OUTCOME_OCCURRENCE)


def outcome_message(payment, transition) -> BoundaryMessage:
    """The boundary message of one payment's ``authorize`` or ``decline`` transition, to its requester."""
    attributes = payment.attributes
    return BoundaryMessage.create(
        contract_name=OUTCOME_CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=PAYMENTS_DOMAIN, source_identity=source_identity(transition.owner_id, payment.id),
        destination_domain=attributes["requester_domain"], occurrence_key=OUTCOME_OCCURRENCE,
        correlation_id=transition.correlation_id, causation_id=transition.event_id, causation_kind="event",
        produced_at=transition.occurred_at,
        payload={"request_id": attributes["request_id"],
                 "requester_entity_type": attributes["requester_entity_type"], "payment_id": payment.id,
                 "outcome": OUTCOMES[transition.payload["trigger"]], "amount_minor": attributes["amount_minor"],
                 "currency": attributes["currency"], "request_message_id": attributes["request_message_id"],
                 "decided_at": transition.occurred_at.isoformat()},
    )


def _requester_message_id(persistence, owner_id: str, payment_id: str) -> str:
    payment = entity_reads_of(persistence).entity(PAYMENT_TYPE, payment_id)
    return outcome_message_id(owner_id, payment_id, payment.attributes["requester_domain"])


def publish_payment_outcomes(persistence, *, owner_id: str, until: datetime) -> tuple[BoundaryMessage, ...]:
    """Publish the outcome of every payment job ``owner_id`` decided up to ``until`` once, to its requester.

    Idempotent: an outcome already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    published: list[BoundaryMessage] = []
    for trigger in OUTCOMES:
        published.extend(publish_transitions(
            persistence,
            TransitionSource(entity_type=PAYMENT_TYPE, trigger=trigger, owner_id=owner_id,
                             reader=(OUTCOME_CONTRACT_NAME,)),
            until=until, message_id=partial(_requester_message_id, persistence, owner_id),
            build=entity_message(PAYMENT_TYPE, outcome_message)))
    return tuple(published)
