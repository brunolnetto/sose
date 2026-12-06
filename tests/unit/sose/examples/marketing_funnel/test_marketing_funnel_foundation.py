"""#733: seeding is idempotent, a missing record is a loud error, a bad source is refused."""
from __future__ import annotations

import pytest

from sose.examples.marketing_funnel.foundation import CAMPAIGN, VISITOR, require, seed_reference
from sose.examples.marketing_funnel.journey import SessionPlan, attributed_campaign, plan_session
from sose.examples.marketing_funnel.simulation import run_happy_path
from sose.persistence.memory import MemoryPersistence
from tests.support.marketing_funnel import runtime


def test_seeding_twice_creates_each_record_once():
    store = MemoryPersistence()
    first = seed_reference(store, owner_id="marketing-funnel")
    assert seed_reference(store, owner_id="marketing-funnel") == first
    assert len([e for e in store.entities() if e.entity_type == CAMPAIGN]) == len(first.campaign_ids) == 2
    assert [e.id for e in store.entities() if e.entity_type == VISITOR] == [first.visitor_id]


def test_requiring_a_missing_record_raises():
    with pytest.raises(RuntimeError, match="marketing_visitor was not persisted: nobody"):
        require(MemoryPersistence(), VISITOR, "nobody")


def test_an_unknown_source_and_a_session_in_the_past_are_refused():
    store, entities = run_happy_path(owner_id="marketing-funnel", days=1)
    engine, config = runtime(store)
    with pytest.raises(ValueError, match="unknown campaign source 'tv'"):
        attributed_campaign(store, "tv", engine.context.clock.now)
    past = engine.context.clock.now - config.session_duration
    with pytest.raises(ValueError, match="cannot be planned in the past"):
        plan_session(store, engine, config, entities.visitor_id,
                     SessionPlan(5, past, config.session_duration))
