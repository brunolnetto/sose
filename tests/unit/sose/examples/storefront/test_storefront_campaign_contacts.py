"""#1024: the campaign contact configuration, the keyed contact plan and invariant SF-12."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sose.examples.storefront.campaign_contacts import contact_count, contact_id, plan
from sose.examples.storefront.config import StorefrontConfig
from sose.examples.storefront.contact_chart import CONTACT, ORDER_CONTACT
from sose.examples.storefront.contact_config import (
    DEFAULT_CONTACT_CAMPAIGNS,
    CampaignContacts,
    ContactCampaign,
)
from sose.examples.storefront.contact_links import contact_violations, order_contact_id
from sose.examples.storefront.foundation import ORDER
from sose.persistence.memory import MemoryPersistence
from sose.workload.spec import WorkloadSpec
from tests.support.storefront import COMPRESSED, WORKLOAD, of_type, run


def test_the_contacts_are_opt_in_and_omitted_when_unset():
    assert StorefrontConfig().campaign_contacts is None
    assert "campaign_contacts" not in StorefrontConfig().model_dump()
    contacts = StorefrontConfig(campaign_contacts={}).campaign_contacts
    assert contacts == CampaignContacts() and contacts.campaigns == DEFAULT_CONTACT_CAMPAIGNS
    assert "campaign_contacts" in StorefrontConfig(campaign_contacts={}).model_dump()


def test_the_default_campaigns_are_the_identities_marketing_funnel_exports():
    from sose.examples.marketing_funnel.config import DEFAULT_CAMPAIGNS

    assert {(c.key, c.channel) for c in DEFAULT_CONTACT_CAMPAIGNS} == {
        (c.key, c.channel) for c in DEFAULT_CAMPAIGNS}
    copied = ContactCampaign.of(DEFAULT_CAMPAIGNS[0], weight=2.0)
    assert (copied.key, copied.channel, copied.weight) == ("paid_search_spring", "paid_search", 2.0)


@pytest.mark.parametrize(("contacts", "message"), [
    ({"campaigns": ()}, "non-empty set of unique keys"),
    ({"campaigns": [{"key": "a", "channel": "email"}, {"key": "a", "channel": "display"}]}, "unique keys"),
    ({"campaigns": [{"key": "a", "channel": "email", "weight": 0.0}]}, "positive weight"),
    ({"campaigns": [{"key": "A", "channel": "email"}]}, "String should match pattern"),
    ({"count_weights": ()}, "1 to 11"),
    ({"count_weights": (0.0, 0.0)}, "positive total"),
    ({"count_weights": (1.0, -1.0)}, "non-negative"),
    ({"count_weights": (1.0, float("inf"))}, "finite"),
    ({"count_weights": (1.0, float("nan"))}, "finite"),
    ({"count_weights": (1.0,) * 12}, "1 to 11"),
    ({"prior_window": "PT0S"}, "greater than"),
    ({"unknown": 1}, "Extra inputs"),
])
def test_an_inconsistent_contact_configuration_is_refused(contacts, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(campaign_contacts=contacts)


def test_contact_count_maps_the_draw_onto_the_weights():
    assert [contact_count(u, (1.0, 1.0, 2.0)) for u in (0.0, 0.24, 0.25, 0.5, 0.999)] == [0, 0, 1, 2, 2]
    assert contact_count(0.7, (0.0, 0.0, 1.0)) == 2


def _run(seed: int = 3):
    spec = WorkloadSpec.model_validate({**WORKLOAD, "seed": seed})
    return SimpleNamespace(spec=spec, domain="storefront")


START = datetime(2027, 6, 7, 9, tzinfo=UTC)


def test_the_plan_is_keyed_ordered_and_ends_at_the_session_start():
    contacts = CampaignContacts(count_weights=(0.0, 0.0, 0.0, 1.0), prior_window=timedelta(hours=2))
    for index in range(20):
        planned = plan(_run(), contacts, index, START)
        assert planned == plan(_run(), contacts, index, START)
        instants = [at for _, _, at in planned]
        assert len(planned) == 3 and instants == sorted(instants) and instants[-1] == START
        assert all(START - timedelta(hours=2) <= at <= START and at.microsecond == 0 for at in instants)
        assert {(key, channel) for key, channel, _ in planned} <= {
            ("paid_search_spring", "paid_search"), ("lifecycle_nurture", "email")}
    assert plan(_run(), CampaignContacts(count_weights=(1.0,)), 0, START) == []


@pytest.fixture(scope="module")
def sound():
    store = MemoryPersistence()
    buying = {**WORKLOAD, "decisions": {"cart": {"keep_browsing": 0.1, "add_viewed": 0.1, "remove_item": 0.0,
                                                 "checkout": 0.8, "abandon_cart": 0.0}}}
    run(store, config={**COMPRESSED, "accounts": {"size": 2, "link_probability": 0.5},
                       "campaign_contacts": {"count_weights": (0.2, 0.4, 0.4)}}, ticks=16, workload=buying)
    assert of_type(store, ORDER_CONTACT) and contact_violations(store) == []
    return store


def _copy(store, change) -> MemoryPersistence:
    copied = MemoryPersistence()
    with copied.transaction() as uow:
        for item in store.entities():
            changed = change(item)
            if changed is not None:
                uow.save_entity(changed)
        for event in store.events():
            uow.append_event(event)
    return copied


def _set(target_id: str, **values):
    def change(entity):
        if entity.id == target_id:
            entity.attributes = {**entity.attributes, **values}
        return entity
    return change


def _link(store, *, guest: bool | None = None):
    for link in of_type(store, ORDER_CONTACT):
        order = store.entity(ORDER, link.attributes["order_id"])
        if guest is None or ("account_id" not in order.attributes) == guest:
            return link, order, store.entity(CONTACT, link.attributes["contact_id"])
    raise AssertionError("no such link")


def test_sf12_a_contact_after_its_order_is_reported(sound):
    _, order, contact = _link(sound)
    late = (datetime.fromisoformat(order.attributes["placed_at"]) + timedelta(minutes=1)).isoformat()
    broken = _copy(sound, _set(contact.id, contacted_at=late))
    assert contact_violations(broken) == [f"SF-12 contact {contact.id} does not precede order {order.id}"]


def _incomplete(order, actual: int, expected: int, state: str | None = None) -> str:
    return (f"SF-12 order {order.id} ({state or order.state}) is linked to {actual} contacts, "
            f"not the {expected} recorded before its placement")


def _links_of(store, order) -> int:
    return sum(1 for link in of_type(store, ORDER_CONTACT) if link.attributes["order_id"] == order.id)


def test_sf12_a_contact_of_another_account_or_visit_is_reported(sound):
    _, order, contact = _link(sound, guest=True)
    broken = _copy(sound, _set(contact.id, session_id="someone-else"))
    assert contact_violations(broken) == [
        f"SF-12 contact {contact.id} belongs to neither the account nor the visit of {order.id}"]
    _, _, contact = _link(sound, guest=False)
    broken = _copy(sound, _set(contact.id, account_id="someone-else"))
    # An account's contact precedes each of the account's later orders.
    orders = [sound.entity(ORDER, link.attributes["order_id"]) for link in of_type(sound, ORDER_CONTACT)
              if link.attributes["contact_id"] == contact.id]
    assert sorted(contact_violations(broken)) == sorted(
        [f"SF-12 contact {contact.id} belongs to neither the account nor the visit of {o.id}" for o in orders]
        + [_incomplete(o, _links_of(sound, o), _links_of(sound, o) - 1) for o in orders])


def test_sf12_a_dropped_link_and_a_link_before_the_first_transition_are_reported(sound):
    for guest in (True, False):
        link, order, _ = _link(sound, guest=guest)
        count = _links_of(sound, order)
        assert contact_violations(_copy(sound, lambda e, gone=link.id: None if e.id == gone else e)) == [
            _incomplete(order, count - 1, count)]

    def unreleased(entity):
        if entity.id == order.id:
            entity.state = "placed"
        return entity

    assert contact_violations(_copy(sound, unreleased)) == [_incomplete(order, count, 0, "placed")]


def test_sf12_a_link_naming_another_campaign_or_a_missing_record_is_reported(sound):
    link, _, contact = _link(sound)
    assert link.id == order_contact_id(link.attributes["order_id"], contact.id)
    assert contact.id == contact_id(contact.attributes["visit_id"], contact.attributes["sequence"])
    broken = _copy(sound, _set(link.id, channel="display"))
    assert contact_violations(broken) == [f"SF-12 link {link.id} names another campaign than its contact"]
    gone = _copy(sound, lambda e: None if e.id == contact.id else e)
    assert f"SF-12 link {link.id} names a missing order or contact" in contact_violations(gone)


def test_the_contact_charts_are_registered_only_with_contacts():
    from sose.examples.catalog import metric_domain_catalog
    from sose.examples.storefront.contact_chart import (
        StorefrontCampaignContactChart,
        StorefrontOrderContactChart,
    )
    from sose.statecharts.topology import graph_from_statechart

    def edges(chart):
        return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}

    assert edges(StorefrontCampaignContactChart) == {("pending", "record", "recorded")}
    assert edges(StorefrontOrderContactChart) == {("pending", "link", "linked")}
    definition = metric_domain_catalog().get("storefront")
    assert not {entry.name for entry in definition.registered_entity_types} & {CONTACT, ORDER_CONTACT}
    _, engine = definition.build_runtime(MemoryPersistence(), StorefrontConfig(), START, 0, "x")
    assert not engine.registry.supports(CONTACT)
    _, engine = definition.build_runtime(MemoryPersistence(), StorefrontConfig(campaign_contacts={}), START, 0,
                                         "x")
    assert engine.registry.supports(CONTACT) and engine.registry.supports(ORDER_CONTACT)
