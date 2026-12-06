"""Contact metrics and exact first-contact resolution of an ITSM workload run (#709).

Inputs are persisted records only: the ``itsm_workload.contact_received`` and
``itsm_workload.contact_responded`` events (``contacts``), the incidents'
``entity.state_transition`` events and the case entities' ``customer``
attribute. The window and the incident population are those of
``workload_metrics``: incidents whose ``arrive`` transition is in
``[start_at, observed_until]``; records after the window end are not read.

An incident is **linked** when it has a customer identity and its first contact
(sequence 1, reason ``initial``) is recorded at its arrival time. Any unlinked
incident in the population makes every contact metric non-exact: its value is
``None`` and ``unlinked`` says how many incidents lack the linkage. A run whose
spec does not declare ``customer`` models no contacts at all.

First-contact resolution (FCR), per linked incident with first contact at
``t1`` and deadline ``t1 + window`` (the declared FCR window):

- **resolved on first contact**: the incident reached its terminal state
  (``closed``, a ``close`` transition) at or before the deadline, and its first
  contact is its only contact;
- **not**: a second contact (``follow_up`` or ``reopen``) was received by the
  window end, or the incident closed after the deadline, or the deadline is at
  or before the window end and the incident has not closed;
- **pending** otherwise (outside the denominator).

Escalation does not by itself decide FCR: an escalated incident closed within
the window with one contact was resolved without the customer contacting again.
The population is incidents, so a reopened incident stays one incident with one
outcome, not a new denominator entry. Durations are in minutes.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.examples.itsm.contacts import (
    CONTACT_RECEIVED,
    CONTACT_RESPONDED,
    CUSTOMER_ATTRIBUTE,
    INITIAL_CONTACT,
)
from sose.examples.itsm.workload_metrics import ARRIVAL_TRIGGER, DurationSummary
from sose.workload.observation import WorkloadObservation, observe_job

_MINUTE = timedelta(minutes=1)
_CONTACT_RECORDS = frozenset({CONTACT_RECEIVED, CONTACT_RESPONDED})
CLOSE_TRIGGER = "close"
# Declared FCR window: the terminal outcome must be reached within it of the first contact.
DEFAULT_FCR_WINDOW = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class FirstContactResolution:
    """Incidents resolved on their first contact over incidents with a known outcome."""

    window: timedelta
    numerator: int = 0
    denominator: int = 0
    pending: int = 0
    unlinked: int = 0
    population: str = "linked incidents arrived in the window with a known first-contact outcome"
    unit: str = "share of incidents"

    @property
    def exact(self) -> bool:
        return self.unlinked == 0

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.exact and self.denominator else None


@dataclass(frozen=True, slots=True)
class ContactMetrics:
    window_start: datetime
    window_end: datetime
    incidents: int
    unlinked: int
    # Contacts received by the window end, per linked incident, in arrival order.
    per_incident: tuple[int, ...]
    reasons: dict[str, int]
    # First contact received -> its response, per linked incident.
    first_response: DurationSummary
    # Every contact received -> its response.
    response: DurationSummary
    first_contact_resolution: FirstContactResolution

    @property
    def contacts_per_incident(self) -> float | None:
        if self.unlinked or not self.per_incident:
            return None
        return sum(self.per_incident) / len(self.per_incident)


@dataclass(frozen=True, slots=True)
class _Contact:
    sequence: int
    reason: str
    received_at: datetime
    responded_at: datetime | None


def _contacts(persistence, case_ids: set[str], end: datetime) -> dict[str, list[_Contact]]:
    """Contacts of the given incidents received by ``end``, in sequence order."""
    received, responded = [], {}
    for event in persistence.events():
        payload = event.payload
        if (event.name not in _CONTACT_RECORDS or payload.get("incident_id") not in case_ids
                or event.occurred_at > end):
            continue
        if event.name == CONTACT_RECEIVED:
            received.append(payload)
        else:
            responded[payload["contact_id"]] = datetime.fromisoformat(payload["responded_at"])
    contacts: dict[str, list[_Contact]] = defaultdict(list)
    for payload in sorted(received, key=lambda p: p["sequence"]):
        contacts[payload["incident_id"]].append(_Contact(
            payload["sequence"], payload["reason"], datetime.fromisoformat(payload["received_at"]),
            responded.get(payload["contact_id"]),
        ))
    return contacts


def _first(transitions, trigger: str, end: datetime) -> datetime | None:
    return min((e.occurred_at for e in transitions
                if e.payload.get("trigger") == trigger and e.occurred_at <= end), default=None)


def _linked(case, arrival: datetime, contacts: list[_Contact]) -> bool:
    if case.entity is None or CUSTOMER_ATTRIBUTE not in case.entity.attributes or not contacts:
        return False
    first = contacts[0]
    return first.sequence == 1 and first.reason == INITIAL_CONTACT and first.received_at == arrival


def _fcr_outcome(contacts: list[_Contact], closed_at, deadline: datetime, end: datetime) -> bool | None:
    if len(contacts) > 1:
        return False
    if closed_at is not None:
        return closed_at <= deadline
    return False if deadline <= end else None


def _durations(population: str, contacts) -> DurationSummary:
    values = tuple((c.responded_at - c.received_at) / _MINUTE for c in contacts if c.responded_at is not None)
    return DurationSummary(population, values, sum(1 for c in contacts if c.responded_at is None))


def contact_metrics(observation: WorkloadObservation, persistence, *,
                    fcr_window: timedelta = DEFAULT_FCR_WINDOW) -> ContactMetrics:
    """Contact metrics and FCR of one observed ITSM workload run."""
    if fcr_window <= timedelta(0):
        raise ValueError("fcr_window must be positive")
    end = observation.observed_until
    by_incident = _contacts(persistence, {case.case_id for case in observation.cases}, end)
    per_incident, firsts, every, reasons = [], [], [], defaultdict(int)
    unlinked = numerator = denominator = pending = 0
    for case in observation.cases:
        arrival = _first(case.transitions, ARRIVAL_TRIGGER, end)
        if arrival is None:
            continue
        contacts = by_incident.get(case.case_id, [])
        if not _linked(case, arrival, contacts):
            unlinked += 1
            continue
        per_incident.append(len(contacts))
        firsts.append(contacts[0])
        every.extend(contacts)
        for contact in contacts:
            reasons[contact.reason] += 1
        outcome = _fcr_outcome(contacts, _first(case.transitions, CLOSE_TRIGGER, end), arrival + fcr_window, end)
        if outcome is None:
            pending += 1
        else:
            denominator += 1
            numerator += int(outcome)
    return ContactMetrics(
        window_start=observation.start_at, window_end=end, incidents=len(per_incident) + unlinked,
        unlinked=unlinked, per_incident=tuple(per_incident), reasons=dict(sorted(reasons.items())),
        first_response=_durations("first contacts of linked incidents, by their response", firsts),
        response=_durations("contacts of linked incidents received in the window, by their response", every),
        first_contact_resolution=FirstContactResolution(fcr_window, numerator, denominator, pending, unlinked),
    )


def job_contact_metrics(job, *, fcr_window: timedelta = DEFAULT_FCR_WINDOW) -> ContactMetrics:
    """Contact metrics of an ITSM workload job at its last completed tick."""
    return contact_metrics(observe_job(job), job.domain_persistence, fcr_window=fcr_window)
