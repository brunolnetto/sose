"""#731: the canonical Product usage journey, from signup to a paid plan."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.examples.product_usage.foundation import (
    ACTIVATION,
    FEATURE_USE,
    ONBOARDING,
    ORIGIN,
    SESSION,
    TRIAL,
    USER,
    companion_id,
    session_id,
)
from sose.examples.product_usage.simulation import run_happy_path
from tests.support.product_usage import transitions

MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)


@pytest.fixture(scope="module")
def journey():
    persistence, entities = run_happy_path(days=16)
    return persistence, entities.user_id


def _get(persistence, entity_type, entity_id):
    entity = persistence.entity(entity_type, entity_id)
    assert entity is not None
    return entity


def test_the_user_reaches_every_terminal_outcome_of_the_happy_path(journey):
    persistence, user = journey
    assert _get(persistence, USER, user).state == "active"
    assert _get(persistence, TRIAL, companion_id(TRIAL, user)).state == "converted"
    assert _get(persistence, ONBOARDING, companion_id(ONBOARDING, user)).state == "completed"
    assert _get(persistence, ACTIVATION, companion_id(ACTIVATION, user)).state == "activated"
    assert persistence.scheduled_work() == ()


def test_the_first_session_starts_at_the_first_planning_boundary_and_lasts_its_duration(journey):
    persistence, user = journey
    first = session_id(user, 0)
    assert transitions(persistence, first) == [("start", ORIGIN + timedelta(hours=1)),
                                               ("end", ORIGIN + timedelta(hours=1, minutes=20))]
    session = _get(persistence, SESSION, first)
    uses = [_get(persistence, FEATURE_USE, use) for use in session.attributes["use_ids"]]
    assert [use.attributes["feature_key"] for use in uses] == [
        "create_project", "invite_teammate", "run_report"]
    assert [transitions(persistence, use.id) for use in uses] == [
        [("use", ORIGIN + timedelta(hours=1) + k * 5 * MINUTE)] for k in (1, 2, 3)]


def test_sessions_happen_on_the_signup_day_and_each_configured_visit_day(journey):
    persistence, user = journey
    days = [day for day in range(16) if persistence.entity(SESSION, session_id(user, day))]
    assert days == [0, 1, 2, 4, 8]
    for day in days[1:]:
        start = transitions(persistence, session_id(user, day))[0]
        assert start == ("start", ORIGIN + day * DAY + timedelta(hours=1))


def test_onboarding_completes_with_the_last_step_and_is_recognized_at_the_day_boundary(journey):
    persistence, user = journey
    onboarding = _get(persistence, ONBOARDING, companion_id(ONBOARDING, user))
    assert onboarding.attributes["completed_at"] == (ORIGIN + timedelta(hours=1, minutes=10)).isoformat()
    assert sorted(onboarding.attributes["completed_steps"]) == ["create_project", "invite_teammate"]
    assert transitions(persistence, onboarding.id) == [("complete", ORIGIN + DAY)]


def test_activation_milestone_is_the_third_key_feature_use_inside_the_window(journey):
    persistence, user = journey
    activation = _get(persistence, ACTIVATION, companion_id(ACTIVATION, user))
    milestone = ORIGIN + 2 * DAY + timedelta(hours=1, minutes=15)
    assert activation.attributes["key_uses"] == 3
    assert activation.attributes["milestone_at"] == milestone.isoformat()
    assert transitions(persistence, activation.attributes["milestone_use_id"]) == [("use", milestone)]
    assert transitions(persistence, activation.id) == [("activate", ORIGIN + 3 * DAY)]


def test_the_purchase_converts_the_trial_at_the_end_of_the_purchase_day_session(journey):
    persistence, user = journey
    trial = _get(persistence, TRIAL, companion_id(TRIAL, user))
    assert trial.attributes["ends_at"] == (ORIGIN + 14 * DAY).isoformat()
    assert transitions(persistence, trial.id) == [
        ("purchase", ORIGIN + 8 * DAY + timedelta(hours=1, minutes=20))]
