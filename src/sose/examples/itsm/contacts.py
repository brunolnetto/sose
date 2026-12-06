"""Customer contacts of ITSM workload incidents (#709), recorded as persisted facts.

A contact is one customer-initiated interaction about one incident. It is not
the incident (an incident can have several contacts) and not the customer (a
customer can have several incidents). Contacts are modelled only for incidents
whose workload spec declares the ``customer`` attribute (the opt-in): without a
customer identity no contact is recorded and no exact first-contact resolution
is declared. Canonical mode never records contacts.

Every contact is a sequence of append-only ``DomainEvent`` records with
``entity_type = itsm_workload_contact`` and ``entity_id`` the contact's
deterministic identity ``(incident, sequence)``:

- ``itsm_workload.contact_received``: the customer contacted the service desk.
  Payload: ``contact_id``, ``incident_id``, ``customer_id``, ``sequence`` (1 for
  the first contact), ``reason`` and ``received_at``. Reasons:

  - ``initial``: the report that opened the incident, received at its arrival;
  - ``follow_up``: the customer contacted again while the incident waited for an
    agent (the sampled ``follow_up`` decision chose ``follow_up``);
  - ``reopen``: the customer reported the resolution did not hold (the sampled
    ``closure`` decision chose ``reopen``).

  Follow-up and reopen contacts carry the deciding command's id as
  ``causation_id``, the same command that caused the incident's transition.
- ``itsm_workload.contact_responded``: an agent responded to the contact, at the
  next ``assign`` of the incident at or after its receipt (an agent was granted;
  triage is not a response). Payload: ``contact_id``, ``incident_id``,
  ``responded_at``.

Records are written before the transition that follows from them and are keyed
by identity, so a tick retried after a crash finds them and does not write them
twice. They are never updated or deleted: a reopened incident keeps its earlier
contacts and adds new ones.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.events import DomainEvent
from sose.core.identity import deterministic_id

CONTACT_TYPE = "itsm_workload_contact"
CONTACT_RECEIVED = "itsm_workload.contact_received"
CONTACT_RESPONDED = "itsm_workload.contact_responded"
CUSTOMER_ATTRIBUTE = "customer"
INITIAL_CONTACT, FOLLOW_UP_CONTACT, REOPEN_CONTACT = "initial", "follow_up", "reopen"


def models_contacts(case) -> bool:
    """Contacts are recorded only for incidents with a declared customer identity."""
    return CUSTOMER_ATTRIBUTE in case.attributes


def contact_id(incident_id: str, sequence: int) -> str:
    return deterministic_id("entity", CONTACT_TYPE, incident_id, sequence)


def received_event_id(contact: str) -> str:
    return deterministic_id("event", CONTACT_RECEIVED, contact)


def responded_event_id(contact: str) -> str:
    return deterministic_id("event", CONTACT_RESPONDED, contact)


def _contacts(uow, incident_id: str):
    """The incident's received-contact events, in sequence order."""
    sequence = 1
    while (event := uow.get_event(received_event_id(contact_id(incident_id, sequence)))) is not None:
        yield event
        sequence += 1


def _append(engine, uow, *, name: str, event_id: str, contact: str, case, at: datetime,
            payload: dict, causation_id: str | None = None) -> None:
    uow.append_event(DomainEvent(
        event_id=event_id, name=name, entity_type=CONTACT_TYPE, entity_id=contact,
        occurred_at=at, tick=engine.context.clock.tick, payload=payload,
        causation_id=causation_id, correlation_id=case.id, owner_id=engine.owner_id,
    ))


def record_contact(engine, case, *, reason: str, cause: str, at: datetime,
                   causation_id: str | None = None) -> None:
    """Record one new contact of ``case`` unless one with the same ``cause`` exists.

    ``cause`` names the process step that brought the contact (the arrival, or
    one decision visit), so a retried step records nothing new.
    """
    if not models_contacts(case):
        return
    with engine.persistence.transaction(owner_id=engine.owner_id) as uow:
        existing = list(_contacts(uow, case.id))
        if any(event.payload["cause"] == cause for event in existing):
            return
        sequence = len(existing) + 1
        contact = contact_id(case.id, sequence)
        _append(engine, uow, name=CONTACT_RECEIVED, event_id=received_event_id(contact), contact=contact,
                case=case, at=at, causation_id=causation_id, payload={
                    "contact_id": contact, "incident_id": case.id,
                    "customer_id": str(case.attributes[CUSTOMER_ATTRIBUTE]), "sequence": sequence,
                    "reason": reason, "cause": cause, "received_at": at.isoformat(),
                })


def record_responses(engine, case, *, at: datetime, causation_id: str | None = None) -> None:
    """Mark every contact of ``case`` not yet responded to as responded at ``at``."""
    if not models_contacts(case):
        return
    with engine.persistence.transaction(owner_id=engine.owner_id) as uow:
        for received in list(_contacts(uow, case.id)):
            contact = received.payload["contact_id"]
            event_id = responded_event_id(contact)
            if uow.get_event(event_id) is None:
                _append(engine, uow, name=CONTACT_RESPONDED, event_id=event_id, contact=contact,
                        case=case, at=at, causation_id=causation_id, payload={
                            "contact_id": contact, "incident_id": case.id, "responded_at": at.isoformat(),
                        })
