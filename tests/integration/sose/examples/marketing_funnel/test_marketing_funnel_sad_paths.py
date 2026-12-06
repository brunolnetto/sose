"""#733: business exceptions of the funnel and how the records show them."""
from __future__ import annotations

from datetime import timedelta

from sose.examples.marketing_funnel.campaigns import stop_campaign
from sose.examples.marketing_funnel.foundation import (
    CAMPAIGN,
    CONVERSION,
    EMAIL,
    LEAD,
    ORIGIN,
    SESSION,
    VISITOR,
    campaign_id,
    conversion_id,
    email_id,
    lead_id,
    session_id,
)
from sose.persistence.memory import MemoryPersistence
from tests.support.marketing_funnel import advance, job, run, runtime, transitions

D = timedelta(days=1)


def _run(config, days):
    store = MemoryPersistence()
    _, entities = run(store, config=config, days=days)
    return store, entities.visitor_id


def test_a_bounce_and_an_unsubscribe_stop_the_nurture_and_the_lead_is_recycled():
    store, v = _run({"email_responses": ["bounce", "unsubscribe", "click", "click"], "tick_step": "PT3H"}, 17)
    lead = store.entity(LEAD, lead_id(v))
    assert store.entity(EMAIL, email_id(lead.id, 0)).state == "bounced"
    assert store.entity(EMAIL, email_id(lead.id, 1)).state == "unsubscribed"
    # The clicks configured for later emails never happen: nothing is sent after an unsubscribe.
    assert store.entity(EMAIL, email_id(lead.id, 2)) is None
    assert lead.attributes["unsubscribed_at"] is not None and lead.attributes["score"] == 10
    assert transitions(store, lead.id) == [("recycle", ORIGIN + 16 * D)]


def test_sales_can_reject_an_mql():
    store, v = _run({"sales_decision": "reject"}, 8)
    assert [t for t, _ in transitions(store, lead_id(v))] == ["qualify", "reject"]
    assert store.entity(LEAD, lead_id(v)).state == "rejected"


def test_a_signup_identifies_the_visitor_without_opening_a_lead():
    store, v = _run({"conversion_kind": "signup"}, 5)
    conversion = store.entity(CONVERSION, conversion_id(session_id(v, 2)))
    assert conversion.state == "recorded" and conversion.attributes["kind"] == "signup"
    assert store.entity(VISITOR, v).state == "identified"
    assert store.entity(LEAD, lead_id(v)) is None
    assert not [e for e in store.entities() if e.entity_type == EMAIL]


def test_a_form_score_at_the_threshold_qualifies_the_lead_at_capture():
    store, v = _run({"form_score": 30}, 5)
    lead = store.entity(LEAD, lead_id(v))
    assert lead.attributes["threshold_at"] == lead.attributes["captured_at"]
    assert [t for t, _ in transitions(store, lead.id)] == ["qualify", "accept"]


def test_traffic_after_a_campaign_ends_is_direct_and_its_spend_stops():
    campaigns = [{"key": "paid_search_spring", "channel": "paid_search", "daily_budget_minor": 100,
                  "end_day": 1},
                 {"key": "lifecycle_nurture", "channel": "email", "daily_budget_minor": 0}]
    store, v = _run({"campaigns": campaigns,
                     "visit_sources": ["paid_search_spring", "paid_search_spring"]}, 3)
    paid = campaign_id("paid_search_spring")
    assert [t for t, _ in transitions(store, paid)] == ["launch", "end"]
    assert store.entity(SESSION, session_id(v, 0)).attributes["campaign_id"] == paid
    late = store.entity(SESSION, session_id(v, 2))
    assert late.attributes["campaign_id"] is None and late.attributes["source"] == "direct"
    assert store.entity(LEAD, lead_id(v)).attributes["first_touch_campaign_id"] == paid


def test_stopping_a_campaign_cancels_the_session_it_would_still_bring():
    store = MemoryPersistence()
    current = job(store)
    entities = current.initialize({"visit_sources": ["paid_search_spring", "paid_search_spring"]})
    v = entities.bootstrap_state.visitor_id
    advance(current, 0, 48)  # the day-2 boundary: the converting session is planned for 10:00
    engine, _ = runtime(store)
    stopped = stop_campaign(store, engine, "paid_search_spring")
    assert stopped.state == "ended"
    assert stop_campaign(store, engine, "paid_search_spring").state == "ended"
    advance(current, 48, 48)
    session = store.entity(SESSION, session_id(v, 2))
    assert session.state == "cancelled"
    assert store.entity(CONVERSION, session.attributes["conversion_id"]).state == "void"
    assert store.entity(VISITOR, v).state == "anonymous"
    assert store.entity(LEAD, lead_id(v)) is None


def test_stopping_the_nurture_campaign_discards_its_queued_email_and_the_lead_lapses():
    store = MemoryPersistence()
    current = job(store)
    config = {"tick_step": "PT3H"}
    v = current.initialize(config).bootstrap_state.visitor_id
    advance(current, 0, 24)  # the day-3 boundary: nurture email 0 is queued for 10:00
    engine, _ = runtime(store, config=config)
    email = store.entity(EMAIL, email_id(lead_id(v), 0))
    assert email.state == "queued"
    stop_campaign(store, engine, "lifecycle_nurture")
    advance(current, 24, 14 * 8)
    assert store.entity(EMAIL, email.id).state == "void"
    assert store.entity(EMAIL, email_id(lead_id(v), 1)) is None
    assert store.entity(LEAD, lead_id(v)).state == "recycled"


def test_a_planned_campaign_that_is_stopped_is_cancelled():
    campaigns = [{"key": "paid_search_spring", "channel": "paid_search", "daily_budget_minor": 1},
                 {"key": "summer", "channel": "display", "daily_budget_minor": 1, "launch_day": 30},
                 {"key": "lifecycle_nurture", "channel": "email", "daily_budget_minor": 0}]
    store = MemoryPersistence()
    current = job(store)
    current.initialize({"campaigns": campaigns})
    advance(current, 0, 2)
    engine, _ = runtime(store, config={"campaigns": campaigns})
    assert stop_campaign(store, engine, "summer").state == "cancelled"
    assert store.entity(CAMPAIGN, campaign_id("summer")).state == "cancelled"


def test_without_auto_progress_only_the_campaigns_run():
    store, v = _run({"auto_progress": False}, 2)
    assert store.entity(SESSION, session_id(v, 0)) is None
    assert all(e.state == "live" for e in store.entities() if e.entity_type == CAMPAIGN)


def test_stopping_a_campaign_cancels_a_session_without_a_conversion():
    config = {"tick_step": "PT3H", "conversion_day": None,
              "visit_sources": ["paid_search_spring", "paid_search_spring"]}
    store = MemoryPersistence()
    current = job(store)
    v = current.initialize(config).bootstrap_state.visitor_id
    advance(current, 0, 16)  # the day-2 boundary
    engine, _ = runtime(store, config=config)
    stop_campaign(store, engine, "paid_search_spring")
    advance(current, 16, 8)
    session = store.entity(SESSION, session_id(v, 2))
    assert session.state == "cancelled" and session.attributes["conversion_id"] is None
    assert transitions(store, session.id) == [("cancel", ORIGIN + 2 * D)]
