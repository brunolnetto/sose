"""Postable facts handed to Record to Report by boundary message (#1077, ADR-0006, ADR-0017).

``ledger.postable_fact`` v1 is a shared contract: any operational domain whose
transition records a money effect publishes it, and Record to Report consumes it
into its journal (:mod:`.posting_intake`) whatever domain sent it. Nothing here
runs unless a composition calls :func:`publish_postable_facts`, so the producer's
runs keep their bytes.

One transition of one entity is one immutable message, from the producer's domain
to ``record_to_report``. The payload is stable:

- identity: the producing job (owner), the entity id and the transition
  (``source_identity`` is ``<owner>/<entity id>``, ``occurrence_key`` the event
  name, such as ``invoice``), so a retry or a second publication of the same fact
  is the same message, and two producers never share an identity (ADR-0017
  identities are owner-qualified);
- causation: the durable transition event (``causation_kind`` is ``event``), with
  its correlation; ``produced_at`` is the transition time, the fact's instant;
- payload: the source effect of ADR-0017 section 4 without its period, which
  Record to Report assigns: ``domain``, ``entity_type``, ``entity_id``, ``event``,
  ``source_event_id`` (the transition event), ``owner_id`` and ``component_id``
  (the producing job), ``occurred_at``, ``currency``, ``amount_minor`` (integer
  minor units, null when the producer did not record the amount) and
  ``value_status`` (``observed`` or ``assumed``).

A producer names its facts with a :class:`PostableSource`: the entity type and
event, and how to read the amount and currency of the entity. It never estimates
an amount: an amount it does not have is null.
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
    pending_transitions,
    publish_transitions,
    source_identity,
)

CONTRACT_NAME = "ledger.postable_fact"
CONTRACT_VERSION = 1
DESTINATION = "record_to_report"
# The first producer (organization inventory, #1076); any domain may publish postable facts.
SOURCE_DOMAIN = "order_to_cash"
VALUE_STATUSES = ("observed", "assumed")

Amount = Callable[[object], tuple[int | None, str]]
"""Reads ``(amount_minor, currency)`` from the producer's entity; the amount is None when unrecorded."""


@dataclass(frozen=True, slots=True)
class PostableSource:
    """One kind of postable transition of a producer: ``entity_type``/``event`` of ``domain``."""

    domain: str
    entity_type: str
    event: str
    amount: Amount
    value_status: str = "observed"

    def __post_init__(self) -> None:
        if self.value_status not in VALUE_STATUSES:
            raise ValueError(f"value_status must be one of {VALUE_STATUSES}, not {self.value_status!r}")


def postable_fact_message_id(source_domain: str, owner_id: str, entity_id: str, event: str, *,
                             destination: str = DESTINATION) -> str:
    """The message identity of one postable fact; ``BoundaryMessage.create`` derives the same."""
    return deterministic_id("boundary-message", source_domain, source_identity(owner_id, entity_id),
                            CONTRACT_NAME, CONTRACT_VERSION, destination, event)


def postable_fact_message(entity, transition, *, source: PostableSource,
                          destination: str = DESTINATION) -> BoundaryMessage:
    """The boundary message of one postable transition of ``entity``."""
    amount_minor, currency = source.amount(entity)
    if amount_minor is not None and (type(amount_minor) is not int or amount_minor <= 0):
        raise ValueError(f"{source.entity_type} {entity.id}: amount_minor must be a positive integer or None")
    return BoundaryMessage.create(
        contract_name=CONTRACT_NAME, contract_version=CONTRACT_VERSION,
        source_domain=source.domain, source_identity=source_identity(transition.owner_id, entity.id),
        destination_domain=destination, occurrence_key=source.event, correlation_id=transition.correlation_id,
        causation_id=transition.event_id, causation_kind="event", produced_at=transition.occurred_at,
        payload={"domain": source.domain, "entity_type": source.entity_type, "entity_id": entity.id,
                 "event": source.event, "source_event_id": transition.event_id,
                 "owner_id": transition.owner_id, "component_id": transition.owner_id,
                 "occurred_at": transition.occurred_at.isoformat(), "currency": currency,
                 "amount_minor": amount_minor, "value_status": source.value_status},
    )


def _handoff(source: PostableSource, owner_id: str, destination: str) -> dict[str, object]:
    return {"source": TransitionSource(entity_type=source.entity_type, trigger=source.event, owner_id=owner_id,
                                       reader=(CONTRACT_NAME, source.domain, destination)),
            "message_id": partial(postable_fact_message_id, source.domain, owner_id, event=source.event,
                                  destination=destination),
            "build": entity_message(source.entity_type,
                                    partial(postable_fact_message, source=source, destination=destination))}


def pending_postable_facts(persistence, source: PostableSource, *, owner_id: str, until: datetime,
                           destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Messages of the ``source`` facts of job ``owner_id`` up to ``until`` not yet published."""
    handoff = _handoff(source, owner_id, destination)
    return pending_transitions(persistence, handoff.pop("source"), until=until, **handoff)


def publish_postable_facts(persistence, source: PostableSource, *, owner_id: str, until: datetime,
                           destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish every ``source`` fact of job ``owner_id`` up to ``until`` once; return the new messages.

    Idempotent: a fact already published is skipped, and a publication retried after
    a crash finds the same message identity.
    """
    handoff = _handoff(source, owner_id, destination)
    return publish_transitions(persistence, handoff.pop("source"), until=until, **handoff)
