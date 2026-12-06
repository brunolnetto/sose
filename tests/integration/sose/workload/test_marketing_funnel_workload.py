"""#733: workload mode of the Marketing funnel domain (ADR-0012, TRD-0007)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from sose.examples.marketing_funnel import workload as funnel_workload
from sose.examples.marketing_funnel.foundation import (
    CONVERSION,
    EMAIL,
    LEAD,
    ORIGIN,
    SESSION,
    VISITOR,
    campaign_id,
    lead_id,
    session_id,
)
from sose.examples.marketing_funnel.ground_truth import assess_funnel_job
from sose.examples.marketing_funnel.workload import CASE_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.workload.ground_truth import assess_job
from tests.support.marketing_funnel import WORKLOAD, data, job, run, transitions

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
CONFIG = {"tick_step": "PT6H"}
DAYS = 6
SIX_HOURS = timedelta(hours=6)


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    current, _ = run(store, config=CONFIG, days=DAYS, workload=WORKLOAD)
    return store, current


def _visitors(store):
    return sorted((e for e in store.entities() if e.entity_type == CASE_TYPE),
                  key=lambda e: e.attributes["workload_index"])


def test_every_visitor_arrives_and_starts_its_first_session_at_the_next_boundary(reference):
    store, _ = reference
    visitors = _visitors(store)
    assert len(visitors) > 50
    for visitor in visitors:
        arrived = datetime.fromisoformat(visitor.attributes["arrived_at"])
        assert transitions(store, visitor.id)[0] == ("arrive", arrived)
        start = transitions(store, session_id(visitor.id, 0))[0]
        assert start[0] == "start" and arrived <= start[1] < arrived + SIX_HOURS
        assert (start[1] - ORIGIN) % SIX_HOURS == timedelta(0)


def test_the_first_session_carries_the_visitor_source_and_return_visits_are_direct(reference):
    store, _ = reference
    paid = campaign_id("paid_search_spring")
    by_source = {v.id: v.attributes["source"] for v in _visitors(store)}
    assert set(by_source.values()) == {"paid_search_spring", "direct"}
    for session in (e for e in store.entities() if e.entity_type == SESSION):
        source = by_source[session.attributes["visitor_id"]] if session.attributes["day"] == 0 else "direct"
        assert session.attributes["campaign_id"] == (paid if source != "direct" else None)


def test_paths_vary_through_every_decision_and_reach_every_outcome(reference):
    store, _ = reference
    triggers = {t for visitor in _visitors(store) for t, _ in transitions(store, visitor.id)}
    assert {"return_visit", "stay_away", "abandon", "convert_lead", "convert_signup", "leave",
            "ignore_email", "open_email", "click_email", "bounce_email",
            "accept_lead", "reject_lead", "identify", "complete"} <= triggers
    kinds = {e.attributes["kind"] for e in store.entities() if e.entity_type == CONVERSION}
    assert kinds == {"lead", "signup"}
    assert {"sql", "rejected", "nurturing"} <= {e.state for e in store.entities() if e.entity_type == LEAD}


def test_a_converted_visitor_stops_visiting_and_is_completed_only_when_nothing_is_owed(reference):
    store, _ = reference
    for visitor in _visitors(store):
        lead = store.entity(LEAD, lead_id(visitor.id))
        if visitor.state == "completed":
            assert lead is None or lead.state in {"sql", "rejected", "recycled"}
        if visitor.state in {"identified", "completed"}:
            last = max(e.attributes["day"] for e in store.entities()
                       if e.entity_type == SESSION and e.attributes["visitor_id"] == visitor.id)
            converted = store.entity(SESSION, session_id(visitor.id, last)).attributes["conversion_id"]
            assert store.entity(CONVERSION, converted).state == "recorded"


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
    original = funnel_workload.SampledJourney._plan
    crashed = []

    def crash_once(self, day, start_at, source):
        if day == 1 and not crashed:
            crashed.append(self.case.id)
            raise RuntimeError("process died after the engagement decision")
        return original(self, day, start_at, source)

    monkeypatch.setattr(funnel_workload.SampledJourney, "_plan", crash_once)
    for index in range(DAYS * 4):
        try:
            current.run_trigger(trigger_id=f"t{index}")
        except RuntimeError as exc:
            assert "process died" in str(exc)
            current = job(recovered)
            current.run_trigger(trigger_id=f"t{index}", recover=True)
    assert crashed
    assert data(recovered) == data(store)


def test_invariants_and_eligible_decision_claims_hold(reference):
    _, current = reference
    results = assess_job(current)
    assert all(r.passed for r in results if r.claim.claim.claim_id.startswith("workload.invariant"))
    assert not [r for r in results if r.passed is False]


def test_funnel_rates_match_their_mechanistic_expectations():
    store = MemoryPersistence()
    workload = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 80.0, "per": "P1D"},
                "horizon": {"until": "P6D"},
                "decisions": {"conversion": {"convert_lead": 0.5, "convert_signup": 0.1, "leave": 0.4},
                              "email_response": {"ignore_email": 0.4, "open_email": 0.2,
                                                 "click_email": 0.2, "unsubscribe_email": 0.1,
                                                 "bounce_email": 0.1}}}
    current, _ = run(store, config={"tick_step": "PT12H"}, days=12, workload=workload)
    claims = {r.claim.claim.target_name: r for r in assess_funnel_job(current)}
    expected = {"marketing.website_conversion_rate": 0.6, "marketing.email_open_rate": 0.4 / 0.9,
                "marketing.email_click_rate": 0.2 / 0.9, "marketing.unsubscribe_rate": 0.1 / 0.9,
                "marketing.mql_to_sql_rate": 0.6}
    for target, p in expected.items():
        result = claims[target]
        assert result.claim.claim.expected == pytest.approx(p), target
        assert result.claim.claim.eligible and result.passed, (target, result.detail)
    others = [r for target, r in claims.items() if target not in expected]
    assert len(others) == 13 and all(r.passed is None and not r.claim.claim.eligible for r in others)


def test_a_biased_rate_fails_its_claim(monkeypatch):
    from sose.examples.marketing_funnel import ground_truth

    monkeypatch.setattr(ground_truth, "website_conversion_counts", lambda records: (0, 100))
    store = MemoryPersistence()
    current, _ = run(store, config={"tick_step": "PT12H"}, days=2, workload=WORKLOAD)
    claim = next(r for r in assess_funnel_job(current)
                 if r.claim.claim.target_name == "marketing.website_conversion_rate")
    assert claim.passed is False and "observed 0.0000" in claim.detail


def test_small_or_degenerate_populations_are_ineligible_not_zero():
    store = MemoryPersistence()
    bounced = {**WORKLOAD, "decisions": {
        "conversion": {"convert_lead": 1.0, "convert_signup": 0.0, "leave": 0.0},
        "email_response": {"ignore_email": 0.0, "open_email": 0.0, "click_email": 0.0,
                           "unsubscribe_email": 0.0, "bounce_email": 1.0}}}
    current, _ = run(store, config={"tick_step": "PT12H"}, days=3, workload=bounced)
    claims = {r.claim.claim.target_name: r for r in assess_funnel_job(current)}
    assert "every email bounces" in claims["marketing.email_open_rate"].detail
    assert claims["marketing.mql_to_sql_rate"].passed is None
    assert claims["marketing.mql_to_sql_rate"].detail == "no decision of this kind is observed in the window"
    # Emails planned at the last boundary are still queued; every sent one bounced.
    assert {e.state for e in store.entities() if e.entity_type == EMAIL} == {"bounced", "queued"}


def test_the_canonical_chart_is_untouched_and_workload_cases_use_their_own_type(reference):
    store, _ = reference
    assert not [e for e in store.entities() if e.entity_type == VISITOR]
    canonical = MemoryPersistence()
    run(canonical, days=1)
    assert CASE_TYPE not in {e.entity_type for e in canonical.entities()}


def test_an_undeclared_attribute_an_unknown_source_or_an_overlong_session_is_refused():
    with pytest.raises(ValueError, match="does not accept workload attribute"):
        job(MemoryPersistence()).initialize(CONFIG, workload={**WORKLOAD, "attributes": {
            "price": {"kind": "constant", "value": 3}}})
    unknown = {**WORKLOAD, "attributes": {"source": {"kind": "constant", "value": "tv_ad"}}}
    with pytest.raises(ValueError, match="unknown campaign"):
        run(MemoryPersistence(), config=CONFIG, days=1, workload=unknown)
    long_sessions = {**WORKLOAD, "attributes": {"session_minutes": {"kind": "constant", "value": 1440}}}
    with pytest.raises(ValueError, match="shorter than a day"):
        run(MemoryPersistence(), config=CONFIG, days=1, workload=long_sessions)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "marketing_funnel_workload.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"mfw_{uuid4().hex[:12]}")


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
