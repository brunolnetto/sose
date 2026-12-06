"""Customer experience of ITSM workload incidents, read from persisted records only (#746).

One :class:`IncidentExperience` per incident whose ``arrive`` transition is in
``[start_at, observed_until]`` (the population of ``workload_metrics``). Inputs:

- the incident's ``entity.state_transition`` events (``trigger``, ``to_state``,
  ``occurred_at``), the same records the support metrics read;
- the case entity's ``customer`` attribute (#709), the respondent identity;
- the ``itsm_workload.contact_received`` events (#709) of the incident.

Records after the window end are not read. No wall clock, no run-time state:
the same store gives the same experiences after a restart. The experience is a
projection; nothing here writes to the store, and survey responses derived
from it are never written into the incident.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.examples.itsm.contacts import CONTACT_RECEIVED, CUSTOMER_ATTRIBUTE, INITIAL_CONTACT
from sose.workload.observation import WorkloadObservation

ARRIVE, ASSIGN, ESCALATE, REOPEN, CLOSE = "arrive", "assign", "escalate", "reopen", "close"
RESOLVED_STATE = "resolved"


@dataclass(frozen=True, slots=True)
class IncidentExperience:
    """What one incident's customer lived through, by the window end.

    ``contacts`` is ``None`` when the incident's contacts are not linked (no
    customer identity, or no initial contact recorded at its arrival): it is
    unknown, never zero.
    """

    incident_id: str
    customer_id: str | None
    arrived_at: datetime
    first_response_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    escalated: bool
    reopened: bool
    sla_breached: bool | None
    contacts: int | None

    @property
    def closed(self) -> bool:
        return self.closed_at is not None

    @property
    def has_customer(self) -> bool:
        return self.customer_id is not None


def _first(transitions, key: str, value: str) -> datetime | None:
    return next((e.occurred_at for e in transitions if e.payload.get(key) == value), None)


def _received(persistence, case_ids: set[str], end: datetime) -> dict[str, list[dict]]:
    """Received-contact payloads per incident, by the window end, in sequence order."""
    contacts: dict[str, list[dict]] = defaultdict(list)
    for event in persistence.events():
        if (event.name == CONTACT_RECEIVED and event.payload.get("incident_id") in case_ids
                and event.occurred_at <= end):
            contacts[event.payload["incident_id"]].append(event.payload)
    for payloads in contacts.values():
        payloads.sort(key=lambda payload: payload["sequence"])
    return contacts


def _contact_count(customer: str | None, arrival: datetime, contacts: list[dict]) -> int | None:
    """Contacts of a linked incident: customer identity and its initial contact at arrival."""
    if customer is None or not contacts:
        return None
    first = contacts[0]
    linked = (first["sequence"] == 1 and first["reason"] == INITIAL_CONTACT
              and datetime.fromisoformat(first["received_at"]) == arrival)
    return len(contacts) if linked else None


def _customer(case) -> str | None:
    if case.entity is None or CUSTOMER_ATTRIBUTE not in case.entity.attributes:
        return None
    return str(case.entity.attributes[CUSTOMER_ATTRIBUTE])


def _breached(arrival: datetime, responded: datetime | None, sla_delay: timedelta) -> bool | None:
    """First response later than ``arrival + sla_delay`` (as ``workload_metrics``); unknown if none."""
    return None if responded is None else responded > arrival + sla_delay


def incident_experiences(observation: WorkloadObservation, persistence, *,
                         sla_delay: timedelta) -> tuple[IncidentExperience, ...]:
    """The experience of every incident arrived in the window, in arrival (index) order."""
    end = observation.observed_until
    contacts = _received(persistence, {case.case_id for case in observation.cases}, end)
    experiences = []
    for case in observation.cases:
        transitions = sorted((e for e in case.transitions if e.occurred_at <= end),
                             key=lambda e: e.occurred_at)
        arrival = _first(transitions, "trigger", ARRIVE)
        if arrival is None:
            continue
        customer, responded = _customer(case), _first(transitions, "trigger", ASSIGN)
        experiences.append(IncidentExperience(
            incident_id=case.case_id, customer_id=customer, arrived_at=arrival,
            first_response_at=responded, resolved_at=_first(transitions, "to_state", RESOLVED_STATE),
            closed_at=_first(transitions, "trigger", CLOSE),
            escalated=_first(transitions, "trigger", ESCALATE) is not None,
            reopened=_first(transitions, "trigger", REOPEN) is not None,
            sla_breached=_breached(arrival, responded, sla_delay),
            contacts=_contact_count(customer, arrival, contacts.get(case.case_id, [])),
        ))
    return tuple(experiences)
