"""#1061: opt-in account closure and profile changes at checkout of the Storefront workload."""
from __future__ import annotations

import copy
import json
from collections import Counter
from datetime import datetime

import pytest

from sose.examples.commerce_run import check_references, load_entities
from sose.examples.storefront import accounts as store_accounts
from sose.examples.storefront.account_chart import ACCOUNT, ACCOUNT_REVISION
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
    "accounts": {"size": 3, "link_probability": 0.8, "change_probability": 0.2, "closure_probability": 0.4,
                 "checkout_change_probability": 0.5},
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


def _version_spans(rows) -> dict[str, list[tuple]]:
    """Each account's versions as half-open spans ``[effective, superseded or ended)``, from the export."""
    entries = {(r["entity_id"], r["state"]): _at(r["entered_at"])
               for r in rows("state_entry.storefront_account_revision")}
    spans: dict[str, list[tuple]] = {}
    for revision in sorted(rows("entity.storefront_account_revision"), key=lambda r: r["revision"]):
        rid = revision["entity_id"]
        end = entries.get((rid, "superseded"), entries.get((rid, "ended")))
        spans.setdefault(revision["account_id"], []).append((entries[(rid, "effective")], end, revision))
    return spans


def test_an_order_can_change_the_profile_at_its_placement_and_belongs_to_the_new_version(exported):
    spans = _version_spans(exported)
    orders = [o for o in exported("entity.storefront_order") if o["account_id"] is not None]
    at_change = []
    for order in orders:
        placed = _at(order["placed_at"])
        history = spans[order["account_id"]]
        [current] = [r for start, end, r in history if start <= placed and (end is None or placed < end)]
        if current["cause"].startswith("checkout_") and history[current["revision"] - 1][0] == placed:
            previous = history[current["revision"] - 2]
            assert previous[1] == placed  # the previous version ends where the new one begins
            at_change.append((order, current))
    assert "checkout_segment_change" in {current["cause"] for _, current in at_change}
    changes = [r for r in exported("entity.storefront_account_revision") if r["cause"].startswith("checkout_")]
    assert sorted(r["entity_id"] for _, r in at_change) == sorted(r["entity_id"] for r in changes)
    for account, history in spans.items():
        starts = [start for start, _, _ in history]
        assert len(set(starts)) == len(starts), account  # at most one revision begins at an instant


def test_one_account_buying_often_takes_at_most_one_revision_per_instant():
    store = MemoryPersistence()
    busy = {**BUYING, "arrival": {"kind": "poisson", "rate": 60.0, "per": "PT1H"}, "horizon": {"until": "PT30M"}}
    accounts = {"size": 1, "link_probability": 1.0, "change_probability": 0.0, "checkout_change_probability": 1.0}
    run(store, config={**LIFECYCLE, "accounts": accounts}, ticks=10, workload=busy)
    revisions = of_type(store, ACCOUNT_REVISION)
    placements = Counter(o.attributes["placed_at"] for o in of_type(store, ORDER))
    assert max(placements.values()) > 1  # two orders of the account at one instant: one change only
    assert len(revisions) == 1 + len(placements)
    assert {r.created_at.isoformat() for r in revisions if r.attributes["revision"] > 1} == set(placements)
    assert account_violations(store) == []


def test_with_leave_a_visit_that_picks_a_closed_account_leaves_without_buying(tmp_path):
    from sose.examples.storefront.foundation import CART, CHECKOUT

    store = MemoryPersistence()
    config = {**LIFECYCLE, "accounts": {**LIFECYCLE["accounts"], "closed_account_visits": "leave"}}
    current = run(store, config=config, ticks=TICKS, workload=BUYING)
    closed = {a.id for a in of_type(store, ACCOUNT) if a.state == "closed"}
    assert closed & {o.attributes.get("account_id") for o in of_type(store, ORDER)}  # closed with earlier orders
    leaving = {s.id: s for s in of_type(store, SESSION) if "closed_account_id" in s.attributes}
    assert leaving and {s.attributes["closed_account_id"] for s in leaving.values()} <= closed
    assert {s.state for s in leaving.values()} == {"ended"} and not any("account_id" in s.attributes
                                                                         for s in leaving.values())
    for entity_type in (CART, CHECKOUT, ORDER):
        assert not [e for e in of_type(store, entity_type) if e.attributes["session_id"] in leaving]
    assert account_violations(store) == []
    report = check_references(load_entities([export_job(current, tmp_path).path]), strict=False)
    assert report["rules"]["storefront_session.closed_account_id"]["checked"] > 0
    assert all(rule["dangling"] == [] for name, rule in report["rules"].items() if name.startswith("storefront_"))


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


def test_a_crash_inside_a_closure_or_a_checkout_change_recovers_to_the_same_data(population, monkeypatch):
    store, _ = population
    crashed: list = []
    original = store_accounts.act

    def act(engine, target, name, **kwargs):
        checkout = name == "take_effect" and target.attributes.get("cause", "").startswith("checkout_")
        if (checkout or name in {"close", "end"}) and (target.id, name) not in crashed:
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
    assert {name for _, name in crashed} == {"close", "end", "take_effect"}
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


def test_without_the_options_no_account_closes_or_changes_at_checkout():
    store = MemoryPersistence()
    accounts = {key: value for key, value in LIFECYCLE["accounts"].items()
                if key not in {"closure_probability", "checkout_change_probability"}}
    current = run(store, config={**LIFECYCLE, "accounts": accounts}, ticks=12, workload=BUYING)
    assert "closure_probability" not in current.state().config_json
    assert "checkout_change_probability" not in current.state().config_json
    assert of_type(store, ACCOUNT) and {a.state for a in of_type(store, ACCOUNT)} == {"registered"}
    assert of_type(store, ORDER)
    assert not [r for r in of_type(store, ACCOUNT_REVISION) if r.attributes["cause"].startswith("checkout_")]


def test_the_commerce_export_takes_both_options_with_no_dangling_reference(tmp_path):
    from sose.examples.commerce_run import generate_commerce_export, verify_commerce_export
    from tests.support.commerce_run import TINY

    config = copy.deepcopy(TINY)
    config["storefront"]["accounts"] = {**config["storefront"]["accounts"], "size": 6, "closure_probability": 0.5,
                                        "checkout_change_probability": 0.5, "closed_account_visits": "leave"}
    assert generate_commerce_export(config, tmp_path, commit="0" * 40).complete
    manifest = verify_commerce_export(tmp_path)  # raises on a dangling reference
    assert manifest["references"]["dangling"] == 0
    rows = load_entities(tmp_path / component["partition"] for component in manifest["components"])
    assert "closed" in {row["state"] for row in rows["storefront_account"]}
    assert {row["cause"] for row in rows["storefront_account_revision"]} >= {"checkout_segment_change"}
