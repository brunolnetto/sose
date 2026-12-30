"""#1021: the account configuration, the keyed label choice and invariants SF-07 and SF-08."""
from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.examples.storefront.account_chart import ACCOUNT, ACCOUNT_REVISION
from sose.examples.storefront.accounts import account_violations, choose, revision_id
from sose.examples.storefront.config import AccountPopulation, StorefrontConfig
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, WORKLOAD, of_type, run


def test_the_accounts_are_opt_in_and_default_to_an_assumed_population():
    assert StorefrontConfig().accounts is None
    accounts = StorefrontConfig(accounts={}).accounts
    assert accounts == AccountPopulation() and accounts.size == 40
    assert "accounts" in StorefrontConfig(accounts={}).model_dump()


@pytest.mark.parametrize(("accounts", "message"), [
    ({"regions": {"North": 1.0}}, "snake_case"),
    ({"segments": {}}, "positive, finite total"),
    ({"regions": {"north": 0.0}}, "positive, finite total"),
    ({"regions": {"north": -1.0, "south": 2.0}}, "positive, finite total"),
    ({"segments": {"consumer": float("inf")}}, "finite total"),
    ({"birth_years": (2000, 1990)}, "ordered pair"),
    ({"birth_years": (1800, 1990)}, "ordered pair"),
    ({"size": 0}, "greater than or equal"),
    ({"link_probability": 1.5}, "less than or equal"),
    ({"unknown": 1}, "Extra inputs"),
])
def test_an_inconsistent_account_population_is_refused(accounts, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(accounts=accounts)


def test_choose_skips_zero_weights_and_the_excluded_label():
    weights = {"b": 1.0, "a": 1.0, "z": 0.0}
    assert [choose(u, weights) for u in (0.0, 0.49, 0.5, 0.999)] == ["a", "a", "b", "b"]
    assert choose(0.0, weights, exclude="a") == "b"
    assert choose(0.5, {"a": 1.0}, exclude="a") is None


@pytest.fixture(scope="module")
def sound():
    store = MemoryPersistence()
    run(store, config={**COMPRESSED, "accounts": {"size": 3, "link_probability": 1.0, "change_probability": 0.6}},
        ticks=30, workload=WORKLOAD)
    assert account_violations(store) == []
    return store


def _copy(store, *, entity=lambda e: e, keep_event=lambda e: True) -> MemoryPersistence:
    copied = MemoryPersistence()
    with copied.transaction() as uow:
        for item in store.entities():
            changed = entity(item)
            if changed is not None:
                uow.save_entity(changed)
        for event in store.events():
            if keep_event(event):
                uow.append_event(event)
    return copied


def _linked_order(store):
    return next(o for o in of_type(store, ORDER) if "account_id" in o.attributes)


def _with_attribute(target, name, value):
    def change(entity):
        if entity.id == target.id:
            entity.attributes = {**entity.attributes, name: value}
        return entity
    return change


def test_sf05_an_order_naming_an_unknown_account_is_reported(sound):
    order = _linked_order(sound)
    broken = _copy(sound, entity=_with_attribute(order, "account_id", "nobody"))
    assert account_violations(broken) == [f"SF-07 order {order.id} names an unregistered account"]


def test_sf05_an_order_before_its_account_is_reported(sound):
    order = _linked_order(sound)
    account = sound.entity(ACCOUNT, order.attributes["account_id"])
    early = (account.created_at - timedelta(minutes=1)).isoformat()
    broken = _copy(sound, entity=_with_attribute(order, "placed_at", early))
    assert account_violations(broken) == [f"SF-07 order {order.id} predates its account"]


def test_sf05_a_session_naming_another_account_is_reported(sound):
    order = _linked_order(sound)
    session = sound.entity(SESSION, order.attributes["session_id"])
    broken = _copy(sound, entity=_with_attribute(session, "account_id", "other"))
    assert account_violations(broken) == [f"SF-07 order {order.id} and its session name different accounts"]


def _changed_account(store) -> str:
    return next(r.attributes["account_id"] for r in of_type(store, ACCOUNT_REVISION) if r.attributes["revision"] == 2)


def test_sf06_a_missing_revision_is_reported(sound):
    account = _changed_account(sound)
    first = revision_id(account, 1)
    broken = _copy(sound, entity=lambda e: None if e.id == first else e)
    [problem] = account_violations(broken)
    assert problem.startswith(f"SF-08 account {account} has revisions [2")


def test_sf06_a_revision_never_superseded_is_reported(sound):
    account = _changed_account(sound)
    first = revision_id(account, 1)
    broken = _copy(sound, keep_event=lambda e: not (e.entity_id == first and e.payload.get("trigger") == "supersede"))
    assert account_violations(broken) == [f"SF-08 account {account} has a gap or an overlap between its revisions"]


def test_sf06_a_history_without_an_effective_last_revision_is_reported(sound):
    account = _changed_account(sound)
    revisions = [r for r in of_type(sound, ACCOUNT_REVISION) if r.attributes["account_id"] == account]
    last = max(revisions, key=lambda r: r.attributes["revision"])

    def supersede(entity):
        if entity.id == last.id:
            entity.state = "superseded"
        return entity

    assert account_violations(_copy(sound, entity=supersede)) == [
        f"SF-08 account {account} has no single effective revision per instant"]


def test_the_account_charts_are_registered_only_with_accounts():
    from sose.examples.catalog import metric_domain_catalog
    from sose.examples.storefront.account_chart import (
        StorefrontAccountChart,
        StorefrontAccountRevisionChart,
    )
    from sose.statecharts.topology import graph_from_statechart

    def edges(chart):
        return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}

    assert edges(StorefrontAccountChart) == {("pending", "register", "registered"),
                                             ("registered", "close", "closed")}
    assert edges(StorefrontAccountRevisionChart) == {("pending", "take_effect", "effective"),
                                                     ("effective", "supersede", "superseded"),
                                                     ("effective", "end", "ended")}
    names = {entry.name for entry in metric_domain_catalog().get("storefront").registered_entity_types}
    assert not names & {ACCOUNT, ACCOUNT_REVISION}
