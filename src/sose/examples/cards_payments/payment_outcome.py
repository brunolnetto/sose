"""Payment outcomes, from Cards & Payments back to the requesting domain (#1077, ADR-0006).

``billing.payment_outcome`` v1, from ``cards_payments`` back to the domain that
asked (the request message's source domain, kept on the payment as
``requester_domain``): the ``authorize`` or ``decline`` transition of the
``card_payment`` the request created (:func:`publish_payment_outcomes`).

- identity: the deciding job (owner), the payment id and the ``outcome`` occurrence;
- causation: the payment's durable decision event; ``produced_at`` is its time;
- payload: ``request_id``, ``requester_entity_type``, ``payment_id``,
  ``outcome`` (``authorized`` or ``declined``), ``amount_minor``, ``currency``,
  ``request_message_id`` and ``decided_at``.

Nothing here runs unless a composition calls the publisher, so the domains' runs
keep their bytes.
"""

from __future__ import annotations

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
from .payment_contract import PAYMENT_TYPE, PAYMENTS_DOMAIN

OUTCOME_CONTRACT_NAME = "billing.payment_outcome"
CONTRACT_VERSION = 1
SOURCE_DOMAIN = PAYMENTS_DOMAIN
# The first requester (organization inventory, #1076); an outcome goes to whichever domain asked.
DESTINATION = "order_to_cash"
OUTCOME_OCCURRENCE = "outcome"
# payment transition -> outcome
OUTCOMES = {"authorize": "authorized", "decline": "declined"}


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
