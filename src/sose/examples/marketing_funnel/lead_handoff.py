"""The sales-accepted lead, handed to the Sales Pipeline by boundary message (#1079).

Opt-in and outside the funnel's own tick: nothing here runs unless a composition
calls :func:`publish_accepted_leads`, so Marketing funnel runs keep their bytes.

A ``marketing_lead`` accepted by sales (its ``accept`` transition, MQL to SQL)
becomes one immutable boundary message (ADR-0006)
``marketing_funnel.lead_accepted`` v1, from ``marketing_funnel`` to
``sales_pipeline``:

- identity: the lead qualified by the publishing job (``source_identity`` is
  ``<job>/<lead id>``, as #1077's shared contracts) and the ``accept`` occurrence, so a retry or a second publication of the same
  acceptance is the same message, and another organization's job on the same
  store never shares it;
- causation: the durable ``accept`` transition event (``causation_kind`` is
  ``event``), with its correlation; ``produced_at`` is the acceptance time;
- payload: ``source_owner_id`` (the publishing job, which scopes consumption),
  the lead id, its visitor, ``accepted_at`` and the first-touch and
  converting campaign ids (null for direct traffic).

A rejected or recycled lead publishes nothing: its journey ends in the funnel.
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
from .foundation import DOMAIN, LEAD

CONTRACT_NAME = "marketing_funnel.lead_accepted"
CONTRACT_VERSION = 1
DESTINATION = "sales_pipeline"
OCCURRENCE = "accept"


def lead_message_id(lead_id: str, owner_id: str, destination: str = DESTINATION) -> str:
    """The message identity of a lead's acceptance; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", DOMAIN, source_identity(owner_id, lead_id), CONTRACT_NAME, CONTRACT_VERSION,
                            destination, OCCURRENCE)


def lead_message(lead, accept_event, owner_id: str, destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one lead's ``accept`` transition, published by job ``owner_id``."""
    attributes = lead.attributes
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=DOMAIN, source_identity=source_identity(owner_id, lead.id), destination_domain=destination,
        occurrence_key=OCCURRENCE, correlation_id=accept_event.correlation_id,
        causation_id=accept_event.event_id, causation_kind="event",
        produced_at=accept_event.occurred_at,
        payload={SOURCE_OWNER: owner_id, "marketing_lead_id": lead.id, "visitor_id": attributes["visitor_id"],
                 "accepted_at": accept_event.occurred_at.isoformat(),
                 "first_touch_campaign_id": attributes["first_touch_campaign_id"],
                 "converting_campaign_id": attributes["converting_campaign_id"]},
    )


def publish_accepted_leads(persistence, *, owner_id: str, until: datetime,
                           destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every acceptance of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: an acceptance already published is skipped, and a publication
    retried after a crash finds the same message identity. ``destination`` is a
    seam for a second consumer: each destination keeps its own read position.
    """
    source = TransitionSource(entity_type=LEAD, trigger=OCCURRENCE, owner_id=owner_id,
                              reader=(CONTRACT_NAME, destination))
    return publish_transitions(
        persistence, source, until=until,
        message_id=lambda lead_id: lead_message_id(lead_id, owner_id, destination),
        build=entity_message(LEAD, lambda lead, event: lead_message(lead, event, owner_id, destination)))
