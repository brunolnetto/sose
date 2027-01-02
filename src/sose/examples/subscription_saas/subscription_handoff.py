"""Subscription activations and churns, handed to Product usage by boundary message (#1079).

Opt-in and outside the subscription job's own tick: nothing here runs unless a
composition calls :func:`publish_activations` and :func:`publish_churns`, so Subscription / SaaS
runs keep their bytes.

Two transitions of a ``saas_inbound_subscription`` (#1079) each become one
immutable boundary message (ADR-0006) from ``subscription_saas`` to
``product_usage``:

- ``subscription_saas.subscription_activated`` v1, of the ``activate``
  transition: the subscription id, the opportunity and marketing lead it came
  from, ``activated_at`` and the plan. Product usage grants an entitlement;
- ``subscription_saas.subscription_churned`` v1, of the ``churn`` transition: the
  subscription id and ``churned_at``. Product usage revokes the entitlement (the
  compensation of the grant).

Each message's identity is the subscription qualified by the publishing job
(``source_identity`` is ``<job>/<subscription id>``) and its occurrence, and its payload names that job
(``source_owner_id``), which scopes consumption; its causation
is the durable transition event (``causation_kind`` is ``event``) and
``produced_at`` the transition time. A churn is always later than its
activation, and the consumer reads both contracts merged in production order,
so a revocation never overtakes its grant. ``destination`` is the seam for
billing (``cards_payments``): a second destination reads the same transitions
under its own identities and read positions.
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
from .sales_intake import DOMAIN, INBOUND_SUBSCRIPTION

# Declared as the organization inventory and admission read them (#1080, #1078).
ACTIVATED_CONTRACT_NAME = "subscription_saas.subscription_activated"
CHURNED_CONTRACT_NAME = "subscription_saas.subscription_churned"
CONTRACT_VERSION = 1
ACTIVATED = (ACTIVATED_CONTRACT_NAME, CONTRACT_VERSION)
CHURNED = (CHURNED_CONTRACT_NAME, CONTRACT_VERSION)
DESTINATION = "product_usage"
_OCCURRENCES = {ACTIVATED: "activate", CHURNED: "churn"}


def change_message_id(subscription_id: str, contract: tuple[str, int], owner_id: str,
                      destination: str = DESTINATION) -> str:
    """The message identity of one subscription change; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", DOMAIN, source_identity(owner_id, subscription_id), contract[0], contract[1], destination,
                            _OCCURRENCES[contract])


def _payload(contract, subscription, event, owner_id: str) -> dict:
    if contract == CHURNED:
        return {SOURCE_OWNER: owner_id, "subscription_id": subscription.id,
                "churned_at": event.occurred_at.isoformat()}
    attributes = subscription.attributes
    return {SOURCE_OWNER: owner_id, "subscription_id": subscription.id, "opportunity_id": attributes["opportunity_id"],
            "marketing_lead_id": attributes["marketing_lead_id"],
            "activated_at": event.occurred_at.isoformat(), "plan_code": attributes["plan_code"]}


def change_message(contract: tuple[str, int], subscription, event, owner_id: str,
                   destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one subscription's ``activate`` or ``churn`` transition, by job ``owner_id``."""
    return BoundaryMessage.create(
        contract_name=contract[0], contract_version=contract[1],
        source_domain=DOMAIN, source_identity=source_identity(owner_id, subscription.id), destination_domain=destination,
        occurrence_key=_OCCURRENCES[contract], correlation_id=event.correlation_id,
        causation_id=event.event_id, causation_kind="event", produced_at=event.occurred_at,
        payload=_payload(contract, subscription, event, owner_id),
    )


def _publish(persistence, contract, *, owner_id: str, until: datetime, destination: str):
    source = TransitionSource(entity_type=INBOUND_SUBSCRIPTION, trigger=_OCCURRENCES[contract], owner_id=owner_id,
                              reader=(contract[0], destination))
    return publish_transitions(
        persistence, source, until=until,
        message_id=lambda subscription_id: change_message_id(subscription_id, contract, owner_id, destination),
        build=entity_message(INBOUND_SUBSCRIPTION,
                             lambda subscription, event: change_message(contract, subscription, event, owner_id,
                                                                        destination)))


def publish_activations(persistence, *, owner_id: str, until: datetime,
                        destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every activation of job ``owner_id`` up to ``until`` once (one declared boundary)."""
    return _publish(persistence, ACTIVATED, owner_id=owner_id, until=until, destination=destination)


def publish_churns(persistence, *, owner_id: str, until: datetime,
                   destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every churn of job ``owner_id`` up to ``until`` once (one declared boundary)."""
    return _publish(persistence, CHURNED, owner_id=owner_id, until=until, destination=destination)
