"""#1021: opt-in customer accounts of the Storefront workload, judged from the export."""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from itertools import pairwise
from uuid import uuid4

import pytest

from sose.examples.storefront import accounts as store_accounts
from sose.examples.storefront.account_chart import ACCOUNT, ACCOUNT_REVISION
from sose.examples.storefront.config import StorefrontConfig
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.storefront.invariants import violations
from sose.export.semantics import ATTRIBUTE_SEMANTIC_ID
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job, export_run
from sose.sinks.canonical_export.bindings import partition_bindings
from sose.sinks.canonical_export.contracts import partition_contracts
from tests.support.storefront import COMPRESSED, WORKLOAD, data, job, of_type, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 48  # four hours: the population's returns are received inside the run
# The example population: few accounts that return often, buying shoppers and quick returns, so
# accounts buy twice and change between a purchase and its return.
ACCOUNTS = {**COMPRESSED, "delivery_lead_time": "PT30M", "return_after": "PT20M",
            "accounts": {"size": 6, "change_probability": 0.5}}
BUYING = {**WORKLOAD, "decisions": {
    "cart": {"keep_browsing": 0.15, "add_viewed": 0.1, "remove_item": 0.05, "checkout": 0.6, "abandon_cart": 0.1},
    "after_purchase": {"keep_order": 0.5, "cancel_order": 0.1, "return_order": 0.4}}}


@pytest.fixture(scope="module")
def population():
    store = MemoryPersistence()
    current = run(store, config=ACCOUNTS, ticks=TICKS, workload=BUYING)
    return store, current


@pytest.fixture(scope="module")
def exported(population, tmp_path_factory):
    _, current = population
    result = export_job(current, tmp_path_factory.mktemp("accounts_export"))

    def rows(name: str) -> list[dict]:
        entry = next(e for e in result.manifest.datasets if e.schema.name == name)
        return [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]

    return rows


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _versions(rows) -> dict[str, list[dict]]:
    """SCD2 versions rebuilt from the exported revisions and their state entries alone."""
    entries = {(r["entity_id"], r["state"]): _at(r["entered_at"])
               for r in rows("state_entry.storefront_account_revision")}
    versions: dict[str, list[dict]] = defaultdict(list)
    for revision in sorted(rows("entity.storefront_account_revision"), key=lambda r: r["revision"]):
        versions[revision["account_id"]].append({
            "revision": revision["revision"], "region": revision["region"], "segment": revision["segment"],
            "from": entries[(revision["entity_id"], "effective")],
            "to": entries.get((revision["entity_id"], "superseded"))})
    return versions


def test_the_history_gives_each_account_one_profile_at_any_instant(exported):
    registered = {r["entity_id"]: _at(r["entered_at"]) for r in exported("state_entry.storefront_account")}
    versions = _versions(exported)
    assert set(versions) == set(registered) and len(registered) == 6
    assert any(len(history) >= 3 for history in versions.values())
    for account, history in versions.items():
        assert [v["revision"] for v in history] == list(range(1, len(history) + 1))
        assert history[0]["from"] == registered[account]
        for earlier, later in pairwise(history):
            assert earlier["to"] == later["from"] > earlier["from"]  # no gap, no overlap, no empty version
            assert (earlier["region"], earlier["segment"]) != (later["region"], later["segment"])
        assert history[-1]["to"] is None
        probe = history[-1]["from"]
        assert [v for v in history if v["from"] <= probe and (v["to"] is None or probe < v["to"])] == [history[-1]]


def test_purchasers_repeat_purchase_and_lifetime_orders_are_derivable_from_the_export(exported, population):
    store, _ = population
    orders = exported("entity.storefront_order")
    by_account = Counter(o["account_id"] for o in orders if o["account_id"] is not None)
    purchasers = len(by_account)
    repeaters = sum(1 for count in by_account.values() if count >= 2)
    assert purchasers >= 4 and repeaters >= 2 and 0 < repeaters / purchasers < 1
    assert any(o["account_id"] is None for o in orders)  # guests stay guests
    assert by_account == Counter(o.attributes["account_id"] for o in of_type(store, ORDER)
                                 if "account_id" in o.attributes)


def test_no_linked_order_predates_its_account(exported):
    created = {r["entity_id"]: _at(r["created_at"]) for r in exported("entity.storefront_account")}
    linked = [o for o in exported("entity.storefront_order") if o["account_id"] is not None]
    assert linked and all(_at(o["placed_at"]) >= created[o["account_id"]] for o in linked)


def test_some_accounts_changed_between_a_purchase_and_its_return(exported):
    returns = {r["entity_id"]: _at(r["entered_at"]) for r in exported("state_entry.storefront_order")
               if r["trigger"] == "request_return"}
    versions = _versions(exported)
    changed = [o for o in exported("entity.storefront_order")
               if o["account_id"] is not None and o["entity_id"] in returns and any(
                   _at(o["placed_at"]) < v["from"] <= returns[o["entity_id"]]
                   for v in versions[o["account_id"]])]
    assert len(changed) >= 2


def test_the_birth_year_is_null_when_missing_never_zero(exported, tmp_path):
    years = [r["birth_year"] for r in exported("entity.storefront_account")]
    assert all(y is None or 1950 <= y <= 2007 for y in years)
    store = MemoryPersistence()
    current = run(store, config={**COMPRESSED, "accounts": {"size": 3, "birth_year_missing_probability": 1.0}},
                  ticks=6, workload=WORKLOAD)
    assert of_type(store, ACCOUNT) and {a.attributes["birth_year"] for a in of_type(store, ACCOUNT)} == {None}
    result = export_job(current, tmp_path)
    entry = next(e for e in result.manifest.datasets if e.schema.name == "entity.storefront_account")
    assert entry.schema.by_name()["birth_year"].nullable
    rows = [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]
    assert rows and {row["birth_year"] for row in rows} == {None}


def test_the_sessions_and_orders_carry_the_account_and_invariants_hold(population):
    store, _ = population
    sessions = {s.id: s for s in of_type(store, SESSION)}
    for order in of_type(store, ORDER):
        assert order.attributes.get("account_id") == sessions[order.attributes["session_id"]].attributes.get(
            "account_id")
    assert violations(store) == []


def test_a_run_restarted_at_every_trigger_equals_a_continuous_one(population):
    store, _ = population
    restarted = MemoryPersistence()
    run(restarted, config=ACCOUNTS, ticks=TICKS, workload=BUYING, restart=True)
    assert data(restarted) == data(store)


def _crash_before_every(events: set[str], crashed: list, monkeypatch) -> None:
    original = store_accounts.act

    def act(engine, target, name, **kwargs):
        if name in events and (target.id, name) not in crashed:
            crashed.append((target.id, name))
            raise RuntimeError(f"process died before {name}")
        return original(engine, target, name, **kwargs)

    monkeypatch.setattr(store_accounts, "act", act)


def test_a_crash_inside_any_account_step_recovers_to_the_same_data(population, monkeypatch):
    store, _ = population
    crashed: list = []
    _crash_before_every({"register", "take_effect", "supersede"}, crashed, monkeypatch)
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(ACCOUNTS, workload=BUYING)
    for index in range(TICKS):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(recovered), True
    assert {name for _, name in crashed} == {"register", "take_effect", "supersede"}
    assert data(recovered) == data(store)


def test_without_accounts_nothing_changes(population):
    store = MemoryPersistence()
    current = run(store, config=COMPRESSED, ticks=12, workload=WORKLOAD)
    assert "accounts" not in current.state().config_json
    assert "accounts" not in StorefrontConfig().model_dump_json()
    types = {e.entity_type for e in store.entities()}
    assert not types & {ACCOUNT, ACCOUNT_REVISION}
    assert not [e for e in store.entities() if "account_id" in e.attributes]
    _, engine = current.definition.build_runtime(store, StorefrontConfig(), StorefrontConfig().start_at, 0, "x")
    assert not engine.registry.supports(ACCOUNT)


@pytest.fixture(scope="module")
def one_account():
    store = MemoryPersistence()
    busy = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 60.0, "per": "PT1H"}, "horizon": {"until": "PT1H"}}
    run(store, config={**COMPRESSED, "accounts": {"size": 1, "link_probability": 1.0, "change_probability": 1.0}},
        ticks=14, workload=busy)
    return store


def test_an_order_at_the_instant_of_a_change_belongs_to_the_new_version(one_account):
    """Spec section 5.3, tie rule: versions are half-open, whatever the event-log order of the boundary."""
    store = one_account
    log = {(e.entity_id, e.payload.get("trigger")): (position, e.occurred_at)
           for position, e in enumerate(store.events()) if e.name == "entity.state_transition"}
    revisions = sorted(of_type(store, ACCOUNT_REVISION), key=lambda r: r.attributes["revision"])
    spans = [(log[(r.id, "take_effect")][1], log.get((r.id, "supersede"), (None, None))[1], r) for r in revisions]

    def version_at(at):
        [found] = [r for start, end, r in spans if start <= at and (end is None or at < end)]
        return found

    ties = []
    for order in of_type(store, ORDER):
        placed, at = log[(order.attributes["checkout_id"], "complete")]
        changed = [r for start, _, r in spans if start == at and r.attributes["revision"] > 1]
        if changed:
            assert version_at(at) is changed[0]
            ties.append(placed < log[(changed[0].id, "take_effect")][0])
    assert True in ties  # some ties were logged before the change, and still belong to the new version


def test_one_account_with_many_visits_takes_at_most_one_revision_per_instant(one_account):
    store = one_account
    revisions = of_type(store, ACCOUNT_REVISION)
    instants = Counter(r.created_at for r in revisions)
    assert len(revisions) > 2 and max(instants.values()) == 1
    assert len({s.attributes["account_id"] for s in of_type(store, SESSION)}) == 1
    assert len(of_type(store, SESSION)) > len(revisions)  # visits in a tick that already changed
    assert violations(store) == []


def test_a_single_label_dimension_never_changes_and_the_share_picks_the_dimension():
    store = MemoryPersistence()
    accounts = {"size": 2, "link_probability": 1.0, "change_probability": 1.0, "regions": {"north": 1.0},
                "region_change_share": 1.0}
    run(store, config={**COMPRESSED, "accounts": accounts}, ticks=14, workload=WORKLOAD)
    assert {r.attributes["cause"] for r in of_type(store, ACCOUNT_REVISION)} == {"registration"}
    store = MemoryPersistence()
    run(store, config={**COMPRESSED, "accounts": {**accounts, "region_change_share": 0.0}}, ticks=14,
        workload=WORKLOAD)
    assert {r.attributes["cause"] for r in of_type(store, ACCOUNT_REVISION)} == {"registration", "segment_change"}


def test_no_visit_links_without_a_link_probability():
    store = MemoryPersistence()
    run(store, config={**COMPRESSED, "accounts": {"link_probability": 0.0}}, ticks=8, workload=WORKLOAD)
    assert of_type(store, SESSION) and not of_type(store, ACCOUNT)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "storefront_accounts.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sfa_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_a_restarted_durable_store_holds_the_same_accounts_as_a_continuous_memory_run(tmp_path, factory):
    workload, ticks = {**WORKLOAD, "horizon": {"until": "PT1H"}}, 24
    config = {**COMPRESSED, "accounts": {"size": 4, "change_probability": 0.5}}
    store = MemoryPersistence()
    run(store, config=config, ticks=ticks, workload=workload)
    durable = factory(tmp_path)
    try:
        run(durable, config=config, ticks=ticks, workload=workload, restart=True)
        assert len(of_type(durable, ACCOUNT_REVISION)) > len(of_type(durable, ACCOUNT)) > 1
        assert data(durable) == data(store)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()


def _tree(root) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_with_accounts_the_bindings_give_account_id_its_semantics(population, tmp_path):
    """#1041: account_id is declared when_observed, so a run with accounts binds it exactly."""
    _, current = population
    result = export_job(current, tmp_path / "export")
    bindings = partition_bindings(result.path, current.definition.export_attributes)
    for dataset in (f"entity.{ORDER}", f"entity.{SESSION}"):
        binding = next(b for d in bindings["datasets"] if d["name"] == dataset
                       for b in d["bindings"] if b["column"] == "account_id")
        assert (binding["semantic_id"], binding["value_kind"], binding["fidelity"], binding["nullable"]) == (
            ATTRIBUTE_SEMANTIC_ID, "identifier", "exact", True), dataset
        prop = next(p for p in partition_contracts(result.path, bindings)[dataset]["schema"][0]["properties"]
                    if p["name"] == "account_id")
        assert {c["property"]: c["value"] for c in prop["customProperties"]}["valueKind"] == "identifier"


def test_without_accounts_the_export_is_the_one_before_the_declaration(tmp_path):
    """#1041: a run without the opt-in features exports byte for byte as without its when_observed columns."""
    store = MemoryPersistence()
    current = run(store, config=COMPRESSED, ticks=12, workload=BUYING)
    declared = current.definition.export_attributes
    # The opt-in columns of orders and sessions; a cart's last_removal (#1068) is data, not a feature.
    before = tuple(c for c in declared if c.emit != "when_observed" or c.entity_type not in {ORDER, SESSION})
    assert len(before) < len(declared)
    for root, columns in ((tmp_path / "declared", declared), (tmp_path / "before", before)):
        result = export_run(current.persistence, current.domain_persistence, job_id=current.job_id, root=root,
                            attribute_columns=columns)
        assert {f"entity.{ORDER}", f"entity.{SESSION}"} <= set(result.manifest.schemas())
    assert _tree(tmp_path / "declared") == _tree(tmp_path / "before")
