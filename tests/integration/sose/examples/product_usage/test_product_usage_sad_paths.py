"""#731: exceptions of the Product usage journey and their durable truth."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.examples.product_usage.account import close_account, retire_feature
from sose.examples.product_usage.config import ProductUsageConfig
from sose.examples.product_usage.foundation import (
    ACTIVATION,
    FEATURE,
    FEATURE_USE,
    ONBOARDING,
    ORIGIN,
    SESSION,
    TRIAL,
    USER,
    companion_id,
    feature_id,
    session_id,
)
from sose.examples.product_usage.journey import SessionPlan, plan_session
from sose.examples.product_usage.metrics import read_records
from sose.examples.product_usage.progress import settle
from sose.examples.product_usage.simulation import (
    build_runtime,
    reconcile_reference,
    seed_reference,
)
from sose.persistence.memory import MemoryPersistence
from tests.support.product_usage import advance, data, job, run, runtime, transitions

DAY = timedelta(days=1)


def _state(store, entity_type, entity_id):
    return store.entity(entity_type, entity_id).state


def _journey(config, days):
    store = MemoryPersistence()
    _, entities = run(store, config=config, days=days)
    return store, entities


def _start(config, ticks):
    store = MemoryPersistence()
    current = job(store)
    entities = current.initialize(config).bootstrap_state
    advance(current, 0, ticks)
    return store, current, entities.user_id


def test_closing_the_account_mid_session_ends_it_now_and_cancels_all_planned_work():
    store, current, user = _start({}, 1)  # the first session opened at the boundary
    first = session_id(user, 0)
    assert _state(store, SESSION, first) == "open"
    engine, _, config = runtime(store)
    close_account(store, engine, config, user)

    assert transitions(store, first) == [("start", ORIGIN + timedelta(hours=1)),
                                         ("end", ORIGIN + timedelta(hours=1))]
    uses = store.entity(SESSION, first).attributes["use_ids"]
    assert {_state(store, FEATURE_USE, use) for use in uses} == {"void"}
    for entity_type in (TRIAL, ONBOARDING, ACTIVATION):
        assert _state(store, entity_type, companion_id(entity_type, user)) == "cancelled"
    assert _state(store, USER, user) == "closed"
    assert store.scheduled_work() == ()

    advance(current, 1, 48)
    assert store.entity(SESSION, session_id(user, 1)) is None
    assert close_account(store, engine, config, user).state == "closed"


def test_closing_before_a_planned_session_cancels_the_session_and_its_uses():
    store, _, user = _start({}, 24)  # day-1 boundary: the day-1 session is scheduled
    planned = session_id(user, 1)
    assert _state(store, SESSION, planned) == "scheduled"
    engine, _, config = runtime(store)
    close_account(store, engine, config, user)
    assert transitions(store, planned) == [("cancel", ORIGIN + DAY)]
    assert store.scheduled_work() == ()


def test_closing_after_a_purchase_keeps_the_sale_and_the_uses_already_made():
    # Two-hour sessions from 10:00 with uses at 10:30, 11:00 and 11:30; the user
    # buys at the end of the day-1 session and closes the account at 11:00 on day 2.
    store, _, user = _start({"session_minutes": 120, "purchase_day": 1, "visit_days": [1, 2]}, 50)
    session = session_id(user, 2)
    assert _state(store, SESSION, session) == "open"
    assert _state(store, TRIAL, companion_id(TRIAL, user)) == "converted"
    engine, _, config = runtime(store)
    close_account(store, engine, config, user)

    states = [_state(store, FEATURE_USE, use) for use in store.entity(SESSION, session).attributes["use_ids"]]
    assert states[0] == "used" and states[-1] == "void"
    assert _state(store, TRIAL, companion_id(TRIAL, user)) == "converted"
    assert _state(store, USER, user) == "closed"
    assert store.scheduled_work() == ()


def test_closing_before_the_first_boundary_only_closes_the_user():
    store = MemoryPersistence()
    user = seed_reference(store, owner_id="product-usage").user_id
    _, engine = build_runtime(store, owner_id="product-usage")
    assert close_account(store, engine, ProductUsageConfig(), user).state == "closed"
    assert store.entity(TRIAL, companion_id(TRIAL, user)) is None
    records = read_records(store, start_at=ORIGIN, observed_until=ORIGIN + DAY)
    assert records.closed == {user: ORIGIN}


def test_an_unpaid_trial_expires_to_the_free_tier_and_a_later_purchase_upgrades_it():
    store, _ = _journey({"trial_duration": "P3D"}, 10)
    trial = next(e for e in store.entities() if e.entity_type == TRIAL)
    assert trial.state == "upgraded"
    assert transitions(store, trial.id) == [
        ("expire", ORIGIN + 3 * DAY),
        ("purchase", ORIGIN + 8 * DAY + timedelta(hours=1, minutes=20))]


def test_without_a_purchase_the_trial_ends_on_the_free_tier():
    store, _ = _journey({"purchase_day": None}, 15)
    trial = next(e for e in store.entities() if e.entity_type == TRIAL)
    assert trial.state == "expired"


def test_without_key_feature_use_activation_is_missed_and_unfinished_onboarding_lapses():
    config = {"session_features": ["create_project", "export_data"], "purchase_day": None}
    store, entities = _journey(config, 15)
    activation = companion_id(ACTIVATION, entities.user_id)
    onboarding = companion_id(ONBOARDING, entities.user_id)
    assert transitions(store, activation) == [("miss", ORIGIN + 7 * DAY)]
    assert transitions(store, onboarding) == [("lapse", ORIGIN + 14 * DAY)]
    assert store.entity(ONBOARDING, onboarding).attributes["completed_steps"] == ["create_project"]


def test_uses_after_the_activation_window_never_activate():
    config = {"visit_days": [8, 9, 10], "purchase_day": None, "session_features": ["run_report"]}
    store, entities = _journey(config, 12)
    activation = store.entity(ACTIVATION, companion_id(ACTIVATION, entities.user_id))
    assert activation.state == "missed" and activation.attributes["key_uses"] == 1


def test_retiring_a_feature_discards_its_planned_uses_and_refuses_new_plans():
    store, current, user = _start({}, 24)
    engine, _, config = runtime(store)
    retired = retire_feature(store, engine, "run_report")
    assert retired.state == "retired"
    assert retire_feature(store, engine, "run_report").state == "retired"
    uses = [store.entity(FEATURE_USE, u) for u in store.entity(SESSION, session_id(user, 1)).attributes["use_ids"]]
    assert {u.attributes["feature_key"]: u.state for u in uses} == {
        "create_project": "planned", "invite_teammate": "planned", "run_report": "void"}
    with pytest.raises(ValueError, match="not available"):
        plan_session(store, engine, config, user,
                     SessionPlan(5, ORIGIN + 5 * DAY, timedelta(minutes=10), ("run_report",)))
    with pytest.raises(ValueError, match="in the past"):
        plan_session(store, engine, config, user,
                     SessionPlan(5, ORIGIN, timedelta(minutes=10), ("export_data",)))
    advance(current, 24, 2)
    assert _state(store, SESSION, session_id(user, 1)) == "ended"
    assert _state(store, FEATURE, feature_id("run_report")) == "retired"


def test_a_repeated_planning_boundary_changes_nothing():
    store, _, user = _start({}, 24)
    before = data(store)
    engine, backend, config = runtime(store)
    entities = type("Seeded", (), {"user_id": user})()
    reconcile_reference(store, engine, backend, config, entities)
    settle(store, engine, config, user)
    assert data(store) == before


def test_a_paused_journey_plans_nothing():
    store, _ = _journey({"auto_progress": False}, 2)
    assert not [e for e in store.entities() if e.entity_type == SESSION]
