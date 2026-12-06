"""#731: workload mode of the Product usage domain (ADR-0012, TRD-0007)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.examples.product_usage import workload as product_workload
from sose.examples.product_usage.foundation import (
    ACTIVATION,
    ORIGIN,
    SESSION,
    USER,
    companion_id,
    session_id,
)
from sose.examples.product_usage.ground_truth import assess_product_job
from sose.examples.product_usage.workload import CASE_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import assess_job
from tests.support.product_usage import WORKLOAD, data, job, run, transitions

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"tick_step": "PT6H"}
DAYS = 6


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    current, _ = run(store, config=CONFIG, days=DAYS, workload=WORKLOAD)
    return store, current


def _users(store):
    return sorted((e for e in store.entities() if e.entity_type == CASE_TYPE),
                  key=lambda e: e.attributes["workload_index"])


def test_every_user_signs_up_at_its_arrival_and_starts_its_first_session_at_the_next_boundary(reference):
    store, _ = reference
    users = _users(store)
    assert len(users) > 10
    for user in users:
        signed_up = datetime.fromisoformat(user.attributes["signed_up_at"])
        assert transitions(store, user.id)[0] == ("sign_up", signed_up)
        start = transitions(store, session_id(user.id, 0))[0]
        assert start[0] == "start" and signed_up <= start[1] < signed_up + timedelta(hours=6)
        assert start[1] == ORIGIN + ((start[1] - ORIGIN) // timedelta(hours=6)) * timedelta(hours=6)


def test_paths_vary_through_sampled_engagement_and_purchase(reference):
    store, _ = reference
    triggers = {t for user in _users(store) for t, _ in transitions(store, user.id)}
    assert {"return_visit", "stay_away", "abandon"} <= triggers
    sessions = [e for e in store.entities() if e.entity_type == SESSION]
    assert {s.attributes["day"] for s in sessions} >= {0, 1, 2}
    assert len({u.attributes["feature_key"] for u in store.entities()
                if u.entity_type == "product_feature_use"}) == 4


def test_return_sessions_start_inside_their_day_and_last_the_case_duration(reference):
    store, _ = reference
    users = {u.id: u for u in _users(store)}
    for session in (e for e in store.entities() if e.entity_type == SESSION and e.state == "ended"):
        (_, start), (_, end) = transitions(store, session.id)
        minutes = users[session.attributes["user_id"]].attributes["session_minutes"]
        assert end - start == timedelta(minutes=minutes)
        if session.attributes["day"] >= 1:
            assert (start - ORIGIN) // timedelta(days=1) == (end - ORIGIN - timedelta.resolution) // timedelta(days=1)


def test_a_run_is_reproducible_and_equal_when_restarted_at_every_trigger(reference):
    store, _ = reference
    again, restarted = MemoryPersistence(), MemoryPersistence()
    run(again, config=CONFIG, days=DAYS, workload=WORKLOAD)
    run(restarted, config=CONFIG, days=DAYS, workload=WORKLOAD, restart=True)
    assert data(again) == data(store)
    assert data(restarted) == data(store)


def test_a_crash_after_a_decision_recovers_without_a_second_decision(reference, monkeypatch):
    store, _ = reference
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(CONFIG, workload=WORKLOAD)
    original = product_workload._session
    crashed = []

    def crash_once(persistence, engine, config, case, run_, day, start_at):
        if day == 1 and not crashed:
            crashed.append(case.id)
            raise RuntimeError("process died after the engagement decision")
        return original(persistence, engine, config, case, run_, day, start_at)

    monkeypatch.setattr(product_workload, "_session", crash_once)
    for index in range(DAYS * 4):
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(recovered)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed
    assert data(recovered) == data(store)


def test_return_sessions_do_not_depend_on_tick_step(reference):
    store, _ = reference
    hourly = MemoryPersistence()
    run(hourly, config={"tick_step": "PT1H"}, days=DAYS, workload=WORKLOAD)

    def first_days(persistence):
        return {e.attributes["user_id"]: e.attributes["first_day"] for e in persistence.entities()
                if e.entity_type == ACTIVATION}

    # Only the first session waits for a planning boundary; a user enrolled on the
    # same product day in both runs then makes the same decisions on the same days.
    same = {u for u, day in first_days(store).items() if first_days(hourly).get(u) == day}
    assert len(same) > 10

    def return_sessions(persistence):
        return sorted((s.attributes["user_id"], s.attributes["day"], s.attributes["planned_start_at"],
                       tuple(persistence.entity("product_feature_use", u).attributes["feature_key"]
                             for u in s.attributes["use_ids"]))
                      for s in persistence.entities()
                      if s.entity_type == SESSION and s.attributes["day"] >= 1
                      and s.attributes["user_id"] in same)

    assert return_sessions(hourly) == return_sessions(store)


def test_invariants_and_eligible_decision_claims_hold(reference):
    _, current = reference
    results = assess_job(current)
    assert all(r.passed for r in results if r.claim.claim.claim_id.startswith("workload.invariant"))
    assert not [r for r in results if r.passed is False]


def test_retention_matches_its_mechanistic_expectation():
    store = MemoryPersistence()
    workload = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 15.0, "per": "P1D"},
                "horizon": {"until": "P6D"}}
    current, _ = run(store, config={"tick_step": "PT12H"}, days=14, workload=workload)
    claims = {r.claim.claim.claim_id: r for r in assess_product_job(current)}
    d1, d7 = claims["product_usage.mechanistic.retention_d1"], claims["product_usage.mechanistic.retention_d7"]
    assert d1.eligible and d1.passed and d1.claim.claim.expected == pytest.approx(0.4)
    assert d7.eligible and d7.passed and d7.claim.claim.expected == pytest.approx(0.4 * 0.9 ** 6)
    retention_d30 = claims["product_usage.mechanistic.retention_d30"]
    assert retention_d30.passed is None and "no cohort user" in retention_d30.detail
    others = [r for cid, r in claims.items() if "retention" not in cid]
    assert others and all(r.passed is None and not r.eligible for r in others)


def test_a_biased_retention_fails_its_claim(monkeypatch):
    from sose.examples.product_usage import ground_truth

    monkeypatch.setattr(ground_truth, "retention_counts", lambda records, n: (0, 100))
    store = MemoryPersistence()
    current, _ = run(store, config={"tick_step": "PT12H"}, days=3, workload=WORKLOAD)
    d1 = next(r for r in assess_product_job(current) if r.claim.claim.target_name == "product.retention_d1")
    assert d1.passed is False and "observed 0.0000" in d1.detail


def test_weight_overrides_force_daily_returns():
    store = MemoryPersistence()
    forced = {**WORKLOAD, "decisions": {"engagement": {"return_visit": 1.0, "stay_away": 0.0,
                                                       "abandon": 0.0},
                                        "purchase": {"buy": 1.0, "defer_purchase": 0.0}}}
    run(store, config={"tick_step": "PT12H"}, days=4, workload=forced)
    users = _users(store)
    assert all(u.state == "active" for u in users)
    for user in users:
        trial = store.entity("product_trial", companion_id("product_trial", user.id))
        if store.entity(SESSION, session_id(user.id, 0)).state == "ended":
            assert trial.state == "converted"
        first = store.entity(ACTIVATION, companion_id(ACTIVATION, user.id)).attributes["first_day"]
        for day in range(1, 4 - first):
            assert store.entity(SESSION, session_id(user.id, day)) is not None


def test_the_canonical_chart_is_untouched_and_workload_cases_use_their_own_type(reference):
    store, _ = reference
    assert not [e for e in store.entities() if e.entity_type == USER]
    canonical = MemoryPersistence()
    run(canonical, days=1)
    assert CASE_TYPE not in {e.entity_type for e in canonical.entities()}


def test_an_undeclared_attribute_or_an_overlong_session_is_refused():
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        job(MemoryPersistence()).initialize(CONFIG, workload={**WORKLOAD, "attributes": {
            "price": {"kind": "constant", "value": 3}}})
    store = MemoryPersistence()
    long_sessions = {**WORKLOAD, "attributes": {"session_minutes": {"kind": "constant", "value": 1440}}}
    with pytest.raises(ValueError, match="shorter than a day"):
        run(store, config=CONFIG, days=1, workload=long_sessions)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "product_usage_workload.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"puw_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_population_as_memory(tmp_path, factory, reference):
    store, _ = reference
    durable = factory(tmp_path)
    try:
        run(durable, config=CONFIG, days=DAYS, workload=WORKLOAD, restart=True)
        assert data(durable) == data(store)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()
