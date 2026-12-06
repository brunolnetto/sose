"""#734: exception paths, finite recruiting capacity and invalid configuration."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.config import WorkforceRecruitingConfig
from sose.examples.workforce_recruiting.entities import (
    APPLICATION,
    EMPLOYEE,
    OFFER,
    REQUISITION,
    SEPARATION,
)
from sose.examples.workforce_recruiting.foundation import (
    application_id,
    employee_id,
    offer_id,
)
from sose.examples.workforce_recruiting.metrics import derive_hr_metrics
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

DEFINITION = metric_domain_catalog().get("workforce_recruiting")


def _job(config, *, triggers=30):
    store = MemoryPersistence()
    job = SimulationJob(job_id="workforce-sad", definition=DEFINITION, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    state = job.initialize(config)
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return store, state.bootstrap_state


def _state(store, ordinal):
    return store.entity(APPLICATION, application_id(ordinal)).state


def _triggers(store, entity_type):
    return [event.payload["trigger"] for event in store.events()
            if event.name == "entity.state_transition" and event.entity_type == entity_type]


@pytest.mark.parametrize("path, final", [
    ("reject_at_screening", "rejected"),
    ("withdraw", "withdrawn"),
    ("no_show", "no_show"),
    ("decline_offer", "offer_declined"),
    ("let_offer_expire", "offer_expired"),
])
def test_an_exhausted_candidate_pool_cancels_the_requisition(path, final):
    store, entities = _job({"candidate_paths": [path]})
    assert _state(store, 1) == final
    requisition = store.entity(REQUISITION, entities.requisition_id)
    assert requisition.state == "cancelled"
    assert requisition.attributes["cancellation_reason"] == "candidate_pool_exhausted"
    assert not [e for e in store.entities() if e.entity_type == EMPLOYEE]
    assert store.resource_reservations() == () and store.resource_demands() == ()
    fill = derive_hr_metrics(store, start=DEFINITION.default_config().start_at,
                             end=DEFINITION.default_config().start_at + timedelta(days=30))
    assert fill["hr.time_to_fill"].value is None and fill["hr.time_to_fill"].censored == 0


def test_an_unhired_requisition_stays_open_without_the_cancellation_policy():
    store, entities = _job({"candidate_paths": ["withdraw"], "cancel_when_exhausted": False})
    assert store.entity(REQUISITION, entities.requisition_id).state == "open"


def test_an_unanswered_offer_expires_by_durable_schedule_at_its_exact_time():
    store, _ = _job({"candidate_paths": ["let_offer_expire", "accept_offer"],
                     "offer_validity": timedelta(days=4, hours=6)})
    first = store.entity(OFFER, offer_id(application_id(1)))
    expired = next(event for event in store.events()
                   if event.entity_id == first.id and event.name == "entity.state_transition")
    assert expired.payload["trigger"] == "expire"
    assert expired.occurred_at == first.created_at + timedelta(days=4, hours=6)
    assert _state(store, 1) == "offer_expired"
    assert _state(store, 2) == "hired"
    assert _triggers(store, REQUISITION) == ["extend_offer", "reopen", "extend_offer", "fill"]
    assert store.scheduled_work() == ()


def test_an_answered_offer_cancels_its_pending_expiry():
    store, _ = _job({"candidate_paths": ["accept_offer"]}, triggers=12)
    assert store.entity(OFFER, offer_id(application_id(1))).state == "accepted"
    assert store.scheduled_work() == ()


def test_filling_the_opening_rejects_competitors_and_closes_the_posting():
    store, entities = _job({
        "candidate_paths": ["accept_offer", "accept_offer", "accept_offer"],
        "application_interval": timedelta(days=4),
    })
    assert _state(store, 1) == "hired"
    second = store.entity(APPLICATION, application_id(2))
    assert second.state == "rejected"
    assert second.attributes["rejection_reason"] == "requisition_filled"
    # The third candidate would arrive after the opening was filled: never created.
    assert store.entity(APPLICATION, application_id(3)) is None
    assert entities.application_ids[2] == application_id(3)
    assert store.resource_reservations() == () and store.resource_demands() == ()


def test_interviewer_capacity_serializes_interviews_of_simultaneous_candidates():
    store, _ = _job({"candidate_paths": ["decline_offer", "accept_offer"],
                     "application_interval": timedelta(0), "recruiter_capacity": 2},
                    triggers=8)
    first, second = (store.entity(APPLICATION, application_id(n)) for n in (1, 2))
    assert first.attributes["screening_started_at"] == second.attributes["screening_started_at"]
    assert first.attributes["interview_at"] == second.attributes["interview_at"]
    assert second.attributes["interview_started_at"] > first.attributes["interview_started_at"]


def test_a_longer_screening_holds_the_recruiter_across_ticks():
    store, _ = _job({"candidate_paths": ["accept_offer", "accept_offer"],
                     "screening_duration": timedelta(days=2)}, triggers=4)
    first, second = (store.entity(APPLICATION, application_id(n)) for n in (1, 2))
    started = [datetime.fromisoformat(a.attributes["screening_started_at"])
               for a in (first, second)]
    assert started[1] - started[0] == timedelta(days=2)


def test_a_dismissal_is_an_involuntary_exit():
    store, _ = _job({"candidate_paths": ["accept_offer"], "separation": "dismissal",
                     "notice_period": timedelta(0)}, triggers=40)
    employee = store.entity(EMPLOYEE, employee_id(application_id(1)))
    assert employee.state == "exited"
    assert "dismiss" in _triggers(store, EMPLOYEE)
    assert store.entity(SEPARATION, employee.attributes["separation_id"]).attributes[
        "kind"] == "involuntary"


def test_without_absence_role_change_or_exit_the_employee_stays_active():
    store, _ = _job({"candidate_paths": ["accept_offer"], "absence_kind": None,
                     "new_role": None, "separation": "none"}, triggers=40)
    assert store.entity(EMPLOYEE, employee_id(application_id(1))).state == "active"
    assert _triggers(store, EMPLOYEE) == ["complete_onboarding"]


def test_a_step_due_during_an_absence_waits_for_the_return():
    store, _ = _job({"candidate_paths": ["accept_offer"], "absence_after": timedelta(0),
                     "absence_duration": timedelta(days=4), "role_change_after": timedelta(days=1),
                     "separation": "none"}, triggers=30)
    assert _triggers(store, EMPLOYEE) == [
        "complete_onboarding", "start_absence", "end_absence", "change_role"]


@pytest.mark.parametrize("override", [
    {"offer_response_after": timedelta(days=5), "offer_validity": timedelta(days=5)},
    {"candidate_paths": []},
    {"candidate_paths": ["hire_without_interview"]},
    {"recruiter_capacity": 0},
    {"screening_duration": timedelta(0)},
])
def test_invalid_configuration_is_rejected(override):
    with pytest.raises(ValidationError):
        WorkforceRecruitingConfig(**override)
