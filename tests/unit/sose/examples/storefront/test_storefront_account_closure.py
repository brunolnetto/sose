"""#1061: the opt-in account closure and checkout change: configuration, what keeps an account open, SF-08, SF-13."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sose.examples.storefront.account_chart import ACCOUNT, ACCOUNT_REVISION
from sose.examples.storefront.account_closure import closure_violations, has_open_activity
from sose.examples.storefront.accounts import account_violations, latest_revision, revision_id
from sose.examples.storefront.config import AccountPopulation, StorefrontConfig
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.storefront.return_chart import RETURN, RETURN_LINE
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, WORKLOAD, of_type, run

T0 = datetime(2027, 6, 7, 9, tzinfo=UTC)


def test_the_closure_is_opt_in_and_omitted_when_unset():
    assert AccountPopulation().closure_probability is None
    assert "closure_probability" not in StorefrontConfig(accounts={}).model_dump_json()
    assert StorefrontConfig(accounts={"closure_probability": 0.25}).model_dump()["accounts"][
        "closure_probability"] == 0.25


@pytest.mark.parametrize("value", [0.0, -0.1, 1.5, float("nan")])
def test_a_closure_probability_that_closes_nothing_or_is_no_probability_is_refused(value):
    with pytest.raises(ValidationError, match="closure_probability"):
        StorefrontConfig(accounts={"closure_probability": value})


def test_the_checkout_change_is_opt_in_and_omitted_when_unset():
    assert AccountPopulation().checkout_change_probability is None
    assert "checkout_change_probability" not in StorefrontConfig(accounts={}).model_dump_json()
    accounts = StorefrontConfig(accounts={"checkout_change_probability": 0.5}).model_dump()["accounts"]
    assert accounts["checkout_change_probability"] == 0.5 and "closure_probability" not in accounts


@pytest.mark.parametrize("accounts", [
    {"checkout_change_probability": 0.0},
    {"checkout_change_probability": 0.5, "regions": {"north": 1.0}, "segments": {"consumer": 1.0}},
    {"checkout_change_probability": 0.5, "regions": {"north": 1.0}, "region_change_share": 1.0},
    {"checkout_change_probability": 0.5, "segments": {"consumer": 1.0, "corporate": 0.0},
     "region_change_share": 0.0},
])
def test_a_checkout_change_that_could_change_nothing_is_refused(accounts):
    with pytest.raises(ValidationError, match="checkout_change_probability"):
        StorefrontConfig(accounts=accounts)


@pytest.mark.parametrize(("name", "value"), [("closure_probability", 0.5), ("checkout_change_probability", 0.5),
                                           ("closed_account_visits", "guest")])
def test_an_option_without_a_signed_in_visit_is_refused(name, value):
    with pytest.raises(ValidationError, match=f"{name}: no visit signs in"):
        StorefrontConfig(accounts={"link_probability": 0.0, name: value})


def test_the_closed_account_visits_default_to_guests_and_leave_needs_a_closure():
    assert AccountPopulation().closed_account_visits is None
    assert "closed_account_visits" not in StorefrontConfig(accounts={}).model_dump_json()
    leave = {"closure_probability": 0.1, "closed_account_visits": "leave"}
    assert StorefrontConfig(accounts=leave).model_dump()["accounts"]["closed_account_visits"] == "leave"
    with pytest.raises(ValidationError, match="closed_account_visits: 'leave' needs closure_probability"):
        StorefrontConfig(accounts={"closed_account_visits": "leave"})
    with pytest.raises(ValidationError, match="closed_account_visits"):
        StorefrontConfig(accounts={"closure_probability": 0.1, "closed_account_visits": "stay"})


def test_sf13_a_checkout_or_order_of_a_visit_that_left_a_closed_account_is_reported():
    from sose.examples.storefront.foundation import CHECKOUT

    records = [_entity(SESSION, "s", "ended", started_at=T0.isoformat(), closed_account_id="a"),
               _entity(SESSION, "g", "ended", started_at=T0.isoformat()),
               _entity(CHECKOUT, "c", "completed", session_id="s"),
               _entity(ORDER, "o", "placed", session_id="s", placed_at=T0.isoformat()),
               _entity(ORDER, "p", "placed", session_id="g", placed_at=T0.isoformat())]
    assert closure_violations(_Reads(records), {"a": T0 - timedelta(hours=1)}) == [
        f"SF-13 {CHECKOUT} c of a visit that picked closed account a",
        f"SF-13 {ORDER} o of a visit that picked closed account a"]


def test_a_checkout_change_with_one_changeable_dimension_is_accepted():
    accounts = StorefrontConfig(accounts={"checkout_change_probability": 0.5, "regions": {"north": 1.0},
                                          "region_change_share": 0.0}).accounts
    assert accounts.checkout_change_probability == 0.5


def _entity(entity_type, entity_id, state, **attributes):
    return SimpleNamespace(entity_type=entity_type, id=entity_id, state=state, attributes=attributes)


class _Reads:
    def __init__(self, entities, events=()):
        self._entities, self._events = list(entities), list(events)

    def entities(self):
        return iter(self._entities)

    def events(self):
        return iter(self._events)


@pytest.mark.parametrize(("records", "open_"), [
    ([], False),
    ([_entity(SESSION, "own", "browsing", account_id="a")], False),
    ([_entity(SESSION, "s", "browsing", account_id="a")], True),
    ([_entity(SESSION, "s", "browsing", account_id="b")], False),
    ([_entity(SESSION, "s", "ended", account_id="a"), _entity(ORDER, "o", "delivered", account_id="a")], True),
    ([_entity(ORDER, "o", "closed", account_id="a"), _entity(RETURN, "r", "requested", order_id="o")], True),
    ([_entity(ORDER, "o", "closed", account_id="a"), _entity(RETURN_LINE, "l", "received", order_id="o")], False),
    ([_entity(ORDER, "o", "returned", account_id="a"), _entity(RETURN, "r", "requested", order_id="x")], False),
])
def test_an_account_stays_open_while_a_session_an_order_or_a_return_of_it_is_open(records, open_):
    assert has_open_activity(_Reads(records), "a", "own") is open_


def _transition(entity_type, entity_id, at):
    return SimpleNamespace(name="entity.state_transition", entity_type=entity_type, entity_id=entity_id,
                           occurred_at=at)


def test_sf13_reports_what_starts_or_acts_after_the_closure():
    after = (T0 + timedelta(minutes=5)).isoformat()
    records = [
        _entity(SESSION, "s", "ended", account_id="a", started_at=after),
        _entity(ORDER, "o", "closed", account_id="a", placed_at=(T0 - timedelta(hours=1)).isoformat()),
        _entity(ORDER, "g", "closed", placed_at=after),
        _entity(RETURN, "r", "received", order_id="o"),
        _entity(RETURN_LINE, "l", "received", order_id="g"),
    ]
    events = [_transition(ORDER, "o", T0), _transition(RETURN, "r", T0 + timedelta(minutes=1)),
              _transition(RETURN_LINE, "l", T0 + timedelta(hours=1)),
              SimpleNamespace(name="other", entity_type=ORDER, entity_id="o", occurred_at=T0 + timedelta(hours=1))]
    assert closure_violations(_Reads(records, events), {}) == []
    assert closure_violations(_Reads(records, events), {"a": T0}) == [
        f"SF-13 {SESSION} s starts after account a closed",
        "SF-13 storefront_return r acts after account a closed"]


@pytest.fixture(scope="module")
def closed_store():
    """Shoppers who leave at once, so the accounts close at a later visit."""
    store = MemoryPersistence()
    accounts = {"size": 2, "link_probability": 1.0, "closure_probability": 0.5}
    contacts = {"count_weights": [0.0, 1.0]}
    leave = {**WORKLOAD, "horizon": {"until": "PT1H"},
             "decisions": {"browse": {"view_product": 0.0, "add_to_cart": 0.0, "leave": 1.0}}}
    run(store, config={**COMPRESSED, "accounts": accounts, "campaign_contacts": contacts}, ticks=12,
        workload=leave)
    assert account_violations(store) == []
    return store


def _closed(store):
    return next(a for a in of_type(store, ACCOUNT) if a.state == "closed")


def _copy(store, *, entity=lambda e: e, keep_event=lambda e: True) -> MemoryPersistence:
    copied = MemoryPersistence()
    with copied.transaction() as uow:
        for item in store.entities():
            uow.save_entity(entity(item))
        for event in store.events():
            if keep_event(event):
                uow.append_event(event)
    return copied


def test_a_closed_account_signs_no_visit_in_and_its_last_revision_ended(closed_store):
    account = _closed(closed_store)
    last = closed_store.entity(ACCOUNT_REVISION, revision_id(account.id, latest_revision(closed_store, account.id)))
    assert last.state == "ended"
    sessions = of_type(closed_store, SESSION)
    assert any("account_id" not in s.attributes for s in sessions)


def test_sf08_a_closure_that_did_not_end_the_last_revision_is_reported(closed_store):
    account = _closed(closed_store)
    last = revision_id(account.id, latest_revision(closed_store, account.id))
    broken = _copy(closed_store, keep_event=lambda e: not (e.entity_id == last and e.payload.get("trigger") == "end"))
    assert account_violations(broken) == [f"SF-08 account {account.id} did not end its last revision at its closure"]

    def reopen(entity):
        if entity.id == last:
            entity.state = "effective"
        return entity

    assert account_violations(_copy(closed_store, entity=reopen)) == [
        f"SF-08 account {account.id} has no single effective revision per instant"]


def test_sf13_a_guest_session_signed_in_to_a_closed_account_is_reported(closed_store):
    account = _closed(closed_store)
    closed_at = next(e.occurred_at for e in closed_store.events()
                     if e.entity_id == account.id and e.payload.get("trigger") == "close")
    guest = next(s for s in of_type(closed_store, SESSION) if "account_id" not in s.attributes
                 and datetime.fromisoformat(s.attributes["started_at"]) >= closed_at)

    def sign_in(entity):
        if entity.id == guest.id:
            entity.attributes = {**entity.attributes, "account_id": account.id}
        return entity

    assert account_violations(_copy(closed_store, entity=sign_in)) == [
        f"SF-13 {SESSION} {guest.id} starts after account {account.id} closed"]


def test_sf13_a_guest_contact_naming_a_closed_account_is_reported(closed_store):
    from sose.examples.storefront.contact_chart import CONTACT

    account = _closed(closed_store)
    closed_at = next(e.occurred_at for e in closed_store.events()
                     if e.entity_id == account.id and e.payload.get("trigger") == "close")
    contact = next(c for c in of_type(closed_store, CONTACT)
                   if c.attributes["account_id"] is None and c.created_at >= closed_at)

    def sign_in(entity):
        if entity.id == contact.id:
            entity.attributes = {**entity.attributes, "account_id": account.id}
        return entity

    assert account_violations(_copy(closed_store, entity=sign_in)) == [
        f"SF-13 {CONTACT} {contact.id} starts after account {account.id} closed"]
