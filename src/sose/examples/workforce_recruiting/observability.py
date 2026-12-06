"""Process KPIs and the employee experience timeline of a workforce run (#734).

Both are read-only projections of persisted records (``history.py``). The
timeline lists, per employee, exactly the experience events the domain models
(hire, onboarding completion, absence start and end, role change, notice and
exit), so a later engagement adapter (#748) can read them without inferring
anything. Development, allocation, workload and pay are not modelled and never
appear in it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sose.persistence.base import Persistence

from .entities import ABSENCE, APPLICATION, EMPLOYEE, OFFER, SEPARATION
from .history import WorkforceHistory, load_history

EXPERIENCE_EVENTS = (
    "hire", "complete_onboarding", "start_absence", "end_absence", "change_role", "resign",
    "dismiss", "separate",
)


@dataclass(frozen=True, slots=True)
class ExperienceEvent:
    occurred_at: datetime
    event: str
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class WorkforceKpis:
    applications: int
    screening_rejections: int
    withdrawals: int
    no_shows: int
    offers_extended: int
    offers_accepted: int
    offers_declined: int
    offers_expired: int
    hires: int
    absences: int
    role_changes: int
    voluntary_exits: int
    involuntary_exits: int


def _count(history: WorkforceHistory, entity_type: str, trigger: str) -> int:
    return sum(record.first(trigger) is not None for record in history.of(entity_type))


def workforce_kpis(persistence: Persistence, *, owner_id: str | None = None) -> WorkforceKpis:
    history = load_history(persistence, owner_id=owner_id)
    applications = history.of(APPLICATION)
    exits = [s.attributes["kind"] for s in history.of(SEPARATION) if s.state == "completed"]
    return WorkforceKpis(
        applications=len(applications),
        screening_rejections=sum(a.attributes.get("rejection_reason") == "screening"
                                 and a.state == "rejected" for a in applications),
        withdrawals=_count(history, APPLICATION, "withdraw"),
        no_shows=_count(history, APPLICATION, "record_no_show"),
        offers_extended=len(history.of(OFFER)),
        offers_accepted=_count(history, OFFER, "accept"),
        offers_declined=_count(history, OFFER, "decline"),
        offers_expired=_count(history, OFFER, "expire"),
        hires=len(history.of(EMPLOYEE)),
        absences=len(history.of(ABSENCE)),
        role_changes=sum(sum(t.trigger == "change_role" for t in e.transitions)
                         for e in history.of(EMPLOYEE)),
        voluntary_exits=exits.count("voluntary"),
        involuntary_exits=exits.count("involuntary"),
    )


def _detail(trigger: str, employee, absences, separation) -> str | None:
    if trigger == "start_absence":
        return str(absences.pop(0).attributes["kind"]) if absences else None
    if trigger in {"resign", "dismiss"} and separation is not None:
        return str(separation.attributes["kind"])
    if trigger == "change_role":
        return str(employee.attributes.get("role"))
    return None


def employee_experience(
    persistence: Persistence, employee_id: str, *, owner_id: str | None = None,
) -> tuple[ExperienceEvent, ...]:
    """The ordered experience events of one employee, from hire to exit."""
    history = load_history(persistence, owner_id=owner_id)
    employee = next((e for e in history.of(EMPLOYEE) if e.entity_id == employee_id), None)
    if employee is None:
        raise KeyError(f"unknown employee: {employee_id}")
    absences = [a for a in history.of(ABSENCE) if a.attributes["employee_id"] == employee_id]
    separation = next((s for s in history.of(SEPARATION)
                       if s.attributes["employee_id"] == employee_id), None)
    # One role change at most is modelled, so the role at hire is the previous one.
    hired_as = employee.attributes.get("previous_role", employee.attributes["role"])
    events = [ExperienceEvent(employee.created_at, "hire", str(hired_as))]
    for transition in employee.transitions:
        events.append(ExperienceEvent(
            transition.occurred_at, transition.trigger,
            _detail(transition.trigger, employee, absences, separation),
        ))
    return tuple(events)
