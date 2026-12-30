"""#1061: opt-in account closure of the Storefront workload, judged from the export."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from sose.examples.commerce_run import check_references, load_entities
from sose.examples.storefront import accounts as store_accounts
from sose.examples.storefront.account_chart import ACCOUNT
from sose.examples.storefront.accounts import account_violations
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.storefront.return_audit import return_violations
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.storefront import WORKLOAD, data, job, of_type, run

TICKS = 36
# An order lifecycle of under an hour, so accounts buy, see every order end and then close.
LIFECYCLE = {
    "cancellation_window": "PT10M", "cancel_after": "PT5M", "delivery_lead_time": "PT15M",
    "return_window": "PT30M", "return_after": "PT10M", "return_transit": "PT10M",
    "item_returns": {"second_return_after": "PT10M"},
    "accounts": {"size": 3, "link_probability": 0.8, "change_probability": 0.2, "closure_probability": 0.4},
}
BUYING = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 20.0, "per": "PT1H"}, "horizon": {"until": "PT2H30M"},
          "decisions": {
              "cart": {"keep_browsing": 0.15, "add_viewed": 0.1, "remove_item": 0.05, "checkout": 0.6,
                       "abandon_cart": 0.1},
              "after_purchase": {"keep_order": 0.3, "cancel_order": 0.1, "return_order": 0.6}}}


@pytest.fixture(scope="module")
def population():
    store = MemoryPersistence()
    current = run(store, config=LIFECYCLE, ticks=TICKS, workload=BUYING)
    return store, current


@pytest.fixture(scope="module")
def exported(population, tmp_path_factory):
    _, current = population
    result = export_job(current, tmp_path_factory.mktemp("lifecycle_export"))

    def rows(name: str) -> list[dict]:
        entry = next(e for e in result.manifest.datasets if e.schema.name == name)
        return [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]

    rows.path = result.path
    return rows


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _closures(rows) -> dict[str, datetime]:
    return {r["entity_id"]: _at(r["entered_at"]) for r in rows("state_entry.storefront_account")
            if r["state"] == "closed"}


def test_a_closed_account_keeps_its_orders_and_its_last_revision_ends_at_the_closure(exported):
    closed = _closures(exported)
    orders = [o for o in exported("entity.storefront_order") if o["account_id"] in closed]
    assert closed and {o["account_id"] for o in orders}  # some closed accounts bought before closing
    assert all(_at(o["placed_at"]) < closed[o["account_id"]] for o in orders)
    last = {}
    for revision in exported("entity.storefront_account_revision"):
        if revision["account_id"] in closed and revision["revision"] > last.get(revision["account_id"], (0,))[0]:
            last[revision["account_id"]] = (revision["revision"], revision)
    assert {r["state"] for _, r in last.values()} == {"ended"}
    ended = {(r["entity_id"]): _at(r["entered_at"]) for r in exported("state_entry.storefront_account_revision")
             if r["state"] == "ended"}
    assert {account: ended[r["entity_id"]] for account, (_, r) in last.items()} == closed


def test_no_session_order_or_return_of_a_closed_account_follows_its_closure(population, exported):
    store, _ = population
    closed = _closures(exported)
    for session in of_type(store, SESSION):
        account = session.attributes.get("account_id")
        assert account not in closed or _at(session.attributes["started_at"]) < closed[account]
    orders = {o["entity_id"]: o["account_id"] for o in exported("entity.storefront_order")}
    owner = {r["entity_id"]: orders[r["order_id"]] for r in exported("entity.storefront_return")}
    returns = [r for r in exported("state_entry.storefront_return") if owner[r["entity_id"]] in closed]
    assert returns  # the returns of a closed account all ended before it closed
    assert all(_at(r["entered_at"]) <= closed[owner[r["entity_id"]]] for r in returns)
    later = [s for s in of_type(store, SESSION) if "account_id" not in s.attributes
             and any(_at(s.attributes["started_at"]) >= at for at in closed.values())]
    assert later  # visits went on, as guests
    assert account_violations(store) == [] and return_violations(store) == []


def test_every_exported_storefront_reference_still_resolves(exported):
    report = check_references(load_entities([exported.path]), strict=False)
    storefront = {name: rule for name, rule in report["rules"].items() if name.startswith("storefront_")}
    assert storefront["storefront_order.account_id"]["checked"] > 0
    assert all(rule["dangling"] == [] for rule in storefront.values())


def test_a_run_restarted_at_every_trigger_equals_a_continuous_one(population):
    store, _ = population
    restarted = MemoryPersistence()
    run(restarted, config=LIFECYCLE, ticks=TICKS, workload=BUYING, restart=True)
    assert data(restarted) == data(store)


def test_a_crash_inside_a_closure_recovers_to_the_same_data(population, monkeypatch):
    store, _ = population
    crashed: list = []
    original = store_accounts.act

    def act(engine, target, name, **kwargs):
        if name in {"close", "end"} and (target.id, name) not in crashed:
            crashed.append((target.id, name))
            raise RuntimeError(f"process died before {name}")
        return original(engine, target, name, **kwargs)

    monkeypatch.setattr(store_accounts, "act", act)
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(LIFECYCLE, workload=BUYING)
    for index in range(TICKS):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(recovered), True
    assert {name for _, name in crashed} == {"close", "end"}
    assert data(recovered) == data(store)


def test_a_restarted_sqlite_store_closes_the_same_accounts_as_a_continuous_memory_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    config = {**LIFECYCLE, "accounts": {**LIFECYCLE["accounts"], "size": 2, "link_probability": 1.0,
                                        "closure_probability": 0.5}}
    # Shoppers who leave at once: an account closes at a later visit once its sessions ended.
    workload = {**BUYING, "horizon": {"until": "PT1H"},
                "decisions": {"browse": {"view_product": 0.0, "add_to_cart": 0.0, "leave": 1.0}}}
    ticks = 12
    store = MemoryPersistence()
    run(store, config=config, ticks=ticks, workload=workload)
    durable = SQLiteIncrementalPersistence(tmp_path / "storefront_lifecycle.sqlite")
    try:
        run(durable, config=config, ticks=ticks, workload=workload, restart=True)
        assert any(account.state == "closed" for account in of_type(durable, ACCOUNT))
        assert data(durable) == data(store)
    finally:
        durable.close()


def test_without_a_closure_probability_no_account_closes():
    store = MemoryPersistence()
    accounts = {key: value for key, value in LIFECYCLE["accounts"].items() if key != "closure_probability"}
    current = run(store, config={**LIFECYCLE, "accounts": accounts}, ticks=12, workload=BUYING)
    assert "closure_probability" not in current.state().config_json
    assert of_type(store, ACCOUNT) and {a.state for a in of_type(store, ACCOUNT)} == {"registered"}
    assert of_type(store, ORDER)
