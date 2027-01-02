"""The won contract, handed to Subscription / SaaS by boundary message (#1079).

Opt-in and outside the pipeline's own tick: nothing here runs unless a
composition calls :func:`publish_contracts_won`, so Sales Pipeline runs keep
their bytes.

A ``sales_inbound_opportunity`` that is won (its ``win`` transition, #1079)
becomes one immutable boundary message (ADR-0006) ``sales_pipeline.contract_won``
v1, from ``sales_pipeline`` to ``subscription_saas``:

- identity: the opportunity qualified by the publishing job (``source_identity``
  is ``<job>/<opportunity id>``) and the ``win`` occurrence; causation and
  ``produced_at`` come from the durable event, so a re-publication after a
  restart is the same message;
- causation: the durable ``win`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the win time;
- payload: ``source_owner_id`` (the publishing job), the opportunity id, the marketing lead it came from, ``won_at``, the
  contract amount in integer minor units, its currency and term in months.

The amount and term are the seam for billing (``cards_payments``) and posting
(``record_to_report``): a second destination reads the same win under its own
identity, with its own read position.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.model import BoundaryMessage
from sose.core.identity import deterministic_id

from ..boundary_handoff import (
    SOURCE_OWNER,
    TransitionSource,
    entity_message,
    publish_transitions,
    source_identity,
)
from .marketing_intake import INBOUND_OPPORTUNITY
from .vocabulary import DOMAIN_NAME

CONTRACT_NAME = "sales_pipeline.contract_won"
# The producer, as the organization inventory and admission read it (#1080, #1078).
SOURCE_DOMAIN = DOMAIN_NAME
CONTRACT_VERSION = 1
DESTINATION = "subscription_saas"
OCCURRENCE = "win"


def contract_message_id(opportunity_id: str, owner_id: str, destination: str = DESTINATION) -> str:
    """The message identity of an opportunity's win; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", DOMAIN_NAME, source_identity(owner_id, opportunity_id), CONTRACT_NAME, CONTRACT_VERSION,
                            destination, OCCURRENCE)


def contract_message(opportunity, win_event, owner_id: str, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one opportunity's ``win`` transition, published by job ``owner_id``."""
    attributes = opportunity.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=DOMAIN_NAME, source_identity=source_identity(owner_id, opportunity.id), destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=win_event.correlation_id,
        causation_id=win_event.event_id, causation_kind="event",
        produced_at=win_event.occurred_at,
        payload={SOURCE_OWNER: owner_id, "opportunity_id": opportunity.id, "marketing_lead_id": attributes["marketing_lead_id"],
                 "won_at": win_event.occurred_at.isoformat(), "amount_minor": attributes["amount_minor"],
                 "currency": attributes["currency"], "term_months": attributes["term_months"]},
    )


def publish_contracts_won(persistence, *, owner_id: str, until: datetime,
                          destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every win of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a win already published is skipped, and a publication retried
    after a crash finds the same message identity.
    """
    source = TransitionSource(entity_type=INBOUND_OPPORTUNITY, trigger=OCCURRENCE, owner_id=owner_id,
                              reader=(CONTRACT_NAME, destination))
    return publish_transitions(
        persistence, source, until=until,
        message_id=lambda opportunity_id: contract_message_id(opportunity_id, owner_id, destination),
        build=entity_message(INBOUND_OPPORTUNITY,
                             lambda opportunity, event: contract_message(opportunity, event, owner_id, destination)))
