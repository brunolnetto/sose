"""Employment reconciliation: hire, onboarding, absence, role change and exit (#734).

These are the employee experience events a later engagement adapter (#748) may
read. Each one is an ``entity.state_transition`` of ``workforce_employee`` with
its logical ``occurred_at``; absences and exits are also their own entities, so
their kind and timing are persisted facts, not inferences.

Offsets of absence, role change and separation are measured from the end of
onboarding (``onboarded_at``). At most one of them starts per tick, in the order
separation, absence, role change; a step that falls due during an absence waits
for the employee's return. A step interrupted between writing its records and
sending its transition is resumed by the next attempt (``dispatch`` is at most once).

With ``contract_terms`` configured (#960), the employee records its contracted
hours as effective-dated ``contract_terms``: one from the hire and, if set, one
from the role change, each with its owner and provenance.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.persistence.base import Persistence

from .config import ContractTerms, WorkforceRecruitingConfig
from .entities import ABSENCE, EMPLOYEE, SEPARATION, Absence, Employee, Separation
from .foundation import (
    SCOPE,
    absence_id,
    at,
    dispatch,
    employee_id,
    entity_or_error,
    flow_correlation_id,
    offer_id,
    save,
)

# Unplanned absence is what absenteeism counts; planned leave is not.
PLANNED_ABSENCE_KINDS = frozenset({"vacation"})
SEPARATION_EVENTS = {"resignation": ("resign", "voluntary"), "dismissal": ("dismiss", "involuntary")}


def _contract_term(terms: ContractTerms, weekly_hours, effective_from: datetime) -> dict:
    return {
        "effective_from": effective_from.isoformat(),
        "weekly_hours": str(weekly_hours),
        "standard_weekly_hours": str(terms.standard_weekly_hours),
        "owner": terms.owner,
        "provenance": terms.provenance,
    }


def ensure_hired(persistence: Persistence, engine: Engine, config: WorkforceRecruitingConfig,
                 application, requisition) -> Employee:
    """The employee of a hired application, created in ``onboarding`` if missing."""
    persistence = entity_reads_of(persistence)
    existing = persistence.entity(EMPLOYEE, employee_id(application.id))
    if existing is not None:
        return existing
    attributes = {
        "application_id": application.id,
        "requisition_id": requisition.id,
        "offer_id": offer_id(application.id),
        "candidate_id": application.attributes["candidate_id"],
        "role": requisition.attributes["role"],
        "department": requisition.attributes["department"],
        "absence_count": 0,
    }
    terms = config.contract_terms
    if terms is not None:
        attributes["contract_terms"] = [
            _contract_term(terms, terms.weekly_hours, engine.context.clock.now)]
    employee = engine.context.entities.create(
        Employee, key=(SCOPE, application.id, "employee"), state="onboarding",
        attributes=attributes,
    )
    save(persistence, employee)
    return employee


def _correlation(employee) -> str:
    return flow_correlation_id(employee.attributes["requisition_id"])


def _since_onboarded(employee, offset, now: datetime) -> bool:
    return now >= at(employee.attributes["onboarded_at"]) + offset


def _current_absence(persistence, employee):
    count = employee.attributes["absence_count"]
    return None if count == 0 else entity_or_error(
        persistence, ABSENCE, absence_id(employee.id, count))


def _start_separation(persistence, engine, config, employee, now) -> None:
    _, kind = SEPARATION_EVENTS[config.separation]
    separation = engine.context.entities.create(
        Separation,
        key=(SCOPE, employee.id, "separation"),
        state="notice_period",
        attributes={
            "employee_id": employee.id,
            "kind": kind,
            "reason": config.separation,
            "effective_at": (now + config.notice_period).isoformat(),
        },
    )
    employee.attributes["separation_id"] = separation.id
    save(persistence, separation, employee)
    _give_notice(persistence, engine, employee)


def _give_notice(persistence, engine, employee) -> None:
    separation = entity_or_error(persistence, SEPARATION, employee.attributes["separation_id"])
    event = "resign" if separation.attributes["kind"] == "voluntary" else "dismiss"
    dispatch(engine, employee, event, correlation_id=_correlation(employee))


def _start_absence(persistence, engine, config, employee) -> None:
    ordinal = employee.attributes["absence_count"] + 1
    absence = engine.context.entities.create(
        Absence,
        key=(SCOPE, employee.id, "absence", ordinal),
        state="ongoing",
        attributes={
            "employee_id": employee.id,
            "kind": config.absence_kind,
            "planned": config.absence_kind in PLANNED_ABSENCE_KINDS,
        },
    )
    employee.attributes["absence_count"] = ordinal
    save(persistence, absence, employee)
    _leave(engine, employee)


def _leave(engine, employee) -> None:
    dispatch(engine, employee, "start_absence", correlation_id=_correlation(employee),
             occurrence=employee.attributes["absence_count"])


def _change_role(persistence, engine, config, employee) -> None:
    # The transition first, then the attributes: a retry finds the role unchanged,
    # re-sends the (already applied) transition and records the new role.
    dispatch(engine, employee, "change_role", correlation_id=_correlation(employee))
    employee = entity_or_error(persistence, EMPLOYEE, employee.id)
    employee.attributes.update(previous_role=employee.attributes["role"], role=config.new_role)
    terms = config.contract_terms
    if terms is not None and terms.weekly_hours_after_role_change is not None:
        employee.attributes["contract_terms"] = [
            *employee.attributes["contract_terms"],
            _contract_term(terms, terms.weekly_hours_after_role_change,
                           engine.context.clock.now)]
    save(persistence, employee)


def _due(config, employee, now) -> str | None:
    attributes = employee.attributes
    if config.separation != "none" and _since_onboarded(employee, config.separation_after, now):
        return "separation"
    if (config.absence_kind is not None and attributes["absence_count"] == 0
            and _since_onboarded(employee, config.absence_after, now)):
        return "absence"
    if (config.new_role is not None and "previous_role" not in attributes
            and _since_onboarded(employee, config.role_change_after, now)):
        return "role_change"
    return None


def _advance_active(persistence, engine, config, employee, now) -> None:
    absence = _current_absence(persistence, employee)
    if "separation_id" in employee.attributes:
        _give_notice(persistence, engine, employee)     # resume an interrupted step
    elif absence is not None and absence.state == "ongoing":
        _leave(engine, employee)                        # resume an interrupted step
    elif (due := _due(config, employee, now)) == "separation":
        _start_separation(persistence, engine, config, employee, now)
    elif due == "absence":
        _start_absence(persistence, engine, config, employee)
    elif due == "role_change":
        _change_role(persistence, engine, config, employee)


def _advance_onboarding(persistence, engine, config, employee, now) -> None:
    if now < employee.created_at + config.onboarding_duration:
        return
    if "onboarded_at" not in employee.attributes:
        employee.attributes["onboarded_at"] = now.isoformat()
        save(persistence, employee)
    dispatch(engine, employee, "complete_onboarding", correlation_id=_correlation(employee))


def _advance_on_leave(persistence, engine, config, employee, now) -> None:
    absence = _current_absence(persistence, employee)
    if now < absence.created_at + config.absence_duration:
        return
    dispatch(engine, absence, "close", correlation_id=_correlation(employee))
    dispatch(engine, employee, "end_absence", correlation_id=_correlation(employee),
             occurrence=employee.attributes["absence_count"])


def _advance_serving_notice(persistence, engine, config, employee, now) -> None:
    separation = entity_or_error(persistence, SEPARATION, employee.attributes["separation_id"])
    if now < at(separation.attributes["effective_at"]):
        return
    dispatch(engine, separation, "complete", correlation_id=_correlation(employee))
    dispatch(engine, employee, "separate", correlation_id=_correlation(employee))


_STEPS = {
    "onboarding": _advance_onboarding,
    "active": _advance_active,
    "on_leave": _advance_on_leave,
    "serving_notice": _advance_serving_notice,
}


def advance_employee(
    persistence: Persistence, engine: Engine, config: WorkforceRecruitingConfig, employee,
) -> None:
    """Take the employee's next step if its time has come; nothing once exited."""
    step = _STEPS.get(employee.state)
    if step is not None:
        step(persistence, engine, config, employee, engine.context.clock.now)
