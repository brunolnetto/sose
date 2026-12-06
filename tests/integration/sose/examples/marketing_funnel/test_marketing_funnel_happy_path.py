"""#733: the canonical visitor goes from an ad click to an accepted SQL."""
from __future__ import annotations

from datetime import timedelta

import pytest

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
from sose.examples.marketing_funnel.simulation import run_happy_path
from tests.support.marketing_funnel import transitions

H = timedelta(hours=1)
D = timedelta(days=1)


@pytest.fixture(scope="module")
def happy():
    return run_happy_path(days=10)


def test_campaigns_launch_at_the_first_planning_boundary(happy):
    store, entities = happy
    for cid in entities.campaign_ids:
        assert transitions(store, cid) == [("launch", ORIGIN + H)]
        assert store.entity(CAMPAIGN, cid).state == "live"


def test_the_first_session_is_attributed_to_the_ad_and_the_converting_one_is_direct(happy):
    store, entities = happy
    v = entities.visitor_id
    first, second = store.entity(SESSION, session_id(v, 0)), store.entity(SESSION, session_id(v, 2))
    assert first.attributes["campaign_id"] == campaign_id("paid_search_spring")
    assert second.attributes["campaign_id"] is None and second.attributes["source"] == "direct"
    assert transitions(store, first.id) == [("start", ORIGIN + 2 * H), ("end", ORIGIN + 2 * H + 6 * timedelta(minutes=1))]
    assert transitions(store, second.id)[0] == ("start", ORIGIN + 2 * D + H)
    assert store.entity(SESSION, session_id(v, 1)) is None


def test_the_conversion_identifies_the_visitor_and_opens_a_lead_with_provenance(happy):
    store, entities = happy
    v = entities.visitor_id
    cid = conversion_id(session_id(v, 2))
    converted_at = ORIGIN + 2 * D + H + 3 * timedelta(minutes=1)
    assert transitions(store, cid) == [("record", converted_at)]
    assert store.entity(CONVERSION, cid).attributes["kind"] == "lead"
    assert transitions(store, v) == [("identify", ORIGIN + 2 * D + 2 * H)]
    assert store.entity(VISITOR, v).state == "identified"
    lead = store.entity(LEAD, lead_id(v))
    assert lead.attributes["captured_at"] == converted_at.isoformat()
    assert lead.attributes["first_touch_campaign_id"] == campaign_id("paid_search_spring")
    assert lead.attributes["converting_campaign_id"] is None


def test_nurture_engagement_qualifies_the_lead_and_sales_accepts_it(happy):
    store, entities = happy
    lead = store.entity(LEAD, lead_id(entities.visitor_id))
    send = ORIGIN + 3 * D + H
    assert transitions(store, email_id(lead.id, 0)) == [
        ("deliver", send), ("open", send + 2 * H), ("click", send + 3 * H)]
    second = ORIGIN + 5 * D + H
    assert transitions(store, email_id(lead.id, 1)) == [("deliver", second), ("open", second + 2 * H)]
    # 10 (form) + 15 (click) + 5 (open) = 30 reaches the threshold at the second open.
    assert lead.attributes["score"] == 30
    assert lead.attributes["threshold_at"] == (second + 2 * H).isoformat()
    assert transitions(store, lead.id) == [("qualify", ORIGIN + 6 * D), ("accept", ORIGIN + 7 * D)]
    assert lead.state == "sql"
    # An MQL gets no further nurture email.
    assert store.entity(EMAIL, email_id(lead.id, 2)) is None
