"""#734: the canonical workforce run, from requisition to exit, through the recurring job.

The default configuration has three candidates: the first declines the offer, the
second accepts it and the third is rejected at screening. The hired employee then
onboards, takes one sickness absence, changes role and resigns.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.entities import (
    ABSENCE,
    APPLICATION,
    EMPLOYEE,
    OFFER,
    REQUISITION,
    SEPARATION,
)
from sose.examples.workforce_recruiting.foundation import (
    ORIGIN,
    application_id,
    employee_id,
    flow_correlation_id,
)
from sose.examples.workforce_recruiting.observability import (
    EXPERIENCE_EVENTS,
    employee_experience,
    workforce_kpis,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

JOB_ID = "workforce-happy"
TRIGGERS = 45


def _job(config=None, *, triggers=TRIGGERS, store=None):
    store = store or MemoryPersistence()
    job = SimulationJob(job_id=JOB_ID, definition=metric_domain_catalog().get("workforce_recruiting"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    state = job.initialize(config or {})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job, state.bootstrap_state


def _day(day: int) -> datetime:
    return datetime(2026, 1, day, 9, tzinfo=UTC) if day <= 31 else ORIGIN + timedelta(days=day - 5)


def _transitions(store):
    return [(event.occurred_at, event.entity_type, event.payload["trigger"])
            for event in store.events() if event.name == "entity.state_transition"]


EXPECTED = [
    (6, APPLICATION, "begin_screening"),
    (7, APPLICATION, "pass_screening"),
    (7, APPLICATION, "begin_screening"),
    (8, APPLICATION, "pass_screening"),
    (8, APPLICATION, "begin_screening"),
    (9, APPLICATION, "begin_interview"),
    (9, APPLICATION, "reject"),
    (10, APPLICATION, "complete_interview"),
    (10, APPLICATION, "begin_interview"),
    (10, APPLICATION, "extend_offer"),
    (10, REQUISITION, "extend_offer"),
    (11, APPLICATION, "complete_interview"),
    (12, OFFER, "decline"),
    (12, APPLICATION, "decline_offer"),
    (12, REQUISITION, "reopen"),
    (12, APPLICATION, "extend_offer"),
    (12, REQUISITION, "extend_offer"),
    (14, OFFER, "accept"),
    (14, APPLICATION, "hire"),
    (14, REQUISITION, "fill"),
    (19, EMPLOYEE, "complete_onboarding"),
    (22, EMPLOYEE, "start_absence"),
    (24, ABSENCE, "close"),
    (24, EMPLOYEE, "end_absence"),
    (29, EMPLOYEE, "change_role"),
    (39, EMPLOYEE, "resign"),
    (46, SEPARATION, "complete"),
    (46, EMPLOYEE, "separate"),
]


def test_the_canonical_run_follows_the_documented_timeline():
    job, _ = _job()
    expected = [(_day(day), entity_type, trigger) for day, entity_type, trigger in EXPECTED]
    assert _transitions(job.persistence) == expected


def test_every_entity_reaches_its_terminal_outcome():
    job, entities = _job()
    store = job.persistence
    requisition = store.entity(REQUISITION, entities.requisition_id)
    assert requisition.state == "filled"
    states = [store.entity(APPLICATION, identity).state for identity in entities.application_ids]
    assert states == ["offer_declined", "hired", "rejected"]
    assert store.entity(APPLICATION, application_id(3)).attributes["rejection_reason"] == "screening"
    assert sorted(offer.state for offer in store.entities() if offer.entity_type == OFFER) == [
        "accepted", "declined"]
    employee = store.entity(EMPLOYEE, employee_id(application_id(2)))
    assert employee.state == "exited"
    assert employee.attributes["role"] == "senior_analyst"
    assert employee.attributes["previous_role"] == "analyst"
    separation = store.entity(SEPARATION, employee.attributes["separation_id"])
    assert separation.attributes["kind"] == "voluntary"
    assert separation.state == "completed"


def test_recruiter_capacity_makes_later_arrivals_wait():
    """Candidate 2 arrives on day 6 but is screened on day 7: one recruiter (contention)."""
    job, _ = _job(triggers=3)
    second = job.persistence.entity(APPLICATION, application_id(2))
    assert second.created_at == _day(6)
    assert second.attributes["screening_started_at"] == _day(7).isoformat()
    reservations = job.persistence.resource_reservations()
    assert [r.resource_name for r in reservations] == ["recruiter"]


def test_one_flow_correlates_every_lifecycle_command():
    job, entities = _job()
    correlation = flow_correlation_id(entities.requisition_id)
    transitions = [event for event in job.persistence.events()
                   if event.name == "entity.state_transition"]
    assert transitions and {event.correlation_id for event in transitions} == {correlation}
    assert all(event.causation_id for event in transitions)


def test_no_persisted_attribute_encodes_a_configured_outcome():
    job, _ = _job()
    for entity in job.persistence.entities():
        assert not {"path", "candidate_path", "outcome"} & set(entity.attributes)


def test_kpis_and_the_experience_timeline_come_from_persisted_records():
    job, _ = _job()
    kpis = workforce_kpis(job.persistence, owner_id=JOB_ID)
    assert (kpis.applications, kpis.screening_rejections, kpis.offers_extended,
            kpis.offers_accepted, kpis.offers_declined, kpis.offers_expired) == (3, 1, 2, 1, 1, 0)
    assert (kpis.hires, kpis.absences, kpis.role_changes,
            kpis.voluntary_exits, kpis.involuntary_exits) == (1, 1, 1, 1, 0)
    timeline = employee_experience(job.persistence, employee_id(application_id(2)))
    assert [(item.occurred_at, item.event, item.detail) for item in timeline] == [
        (_day(14), "hire", "analyst"),
        (_day(19), "complete_onboarding", None),
        (_day(22), "start_absence", "sickness"),
        (_day(24), "end_absence", None),
        (_day(29), "change_role", "senior_analyst"),
        (_day(39), "resign", "voluntary"),
        (_day(46), "separate", None),
    ]
    assert {item.event for item in timeline} <= set(EXPERIENCE_EVENTS)


def test_the_recurring_job_is_idle_once_the_process_has_ended():
    job, _ = _job()
    before = (len(job.persistence.events()), job.persistence.entities())
    for index in range(5):
        job.run_trigger(trigger_id=f"after-{index}")
    assert (len(job.persistence.events()), job.persistence.entities()) == before


def test_auto_progress_off_leaves_the_seeded_requisition_alone():
    job, entities = _job({"auto_progress": False}, triggers=5)
    assert [entity.entity_type for entity in job.persistence.entities()] == [REQUISITION]
    assert job.persistence.entity(REQUISITION, entities.requisition_id).state == "open"
