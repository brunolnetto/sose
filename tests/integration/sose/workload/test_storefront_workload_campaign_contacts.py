"""#1024: opt-in campaign contacts of the Storefront workload, linked to the orders, judged from the export."""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.marketing_funnel.definition import definition as marketing_funnel
from sose.examples.marketing_funnel.foundation import CAMPAIGN
from sose.examples.storefront import campaign_contacts as store_contacts
from sose.examples.storefront import contact_links
from sose.examples.storefront.contact_chart import CONTACT, ORDER_CONTACT
from sose.examples.storefront.foundation import ORDER, SESSION
from sose.examples.storefront.invariants import violations
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.storefront import COMPRESSED, WORKLOAD, data, job, of_type, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 24  # two hours of visits
# The example population: returning accounts and guests, buying shoppers, 0 to 3 contacts a visit.
CONTACTS = {**COMPRESSED, "accounts": {"size": 5, "link_probability": 0.6},
            "campaign_contacts": {"count_weights": (0.3, 0.3, 0.2, 0.2)}}
BUYING = {**WORKLOAD, "decisions": {
    "cart": {"keep_browsing": 0.15, "add_viewed": 0.1, "remove_item": 0.05, "checkout": 0.6, "abandon_cart": 0.1}}}


@pytest.fixture(scope="module")
def population():
    store = MemoryPersistence()
    current = run(store, config=CONTACTS, ticks=TICKS, workload=BUYING)
    return store, current


SMALL_CONFIG = {**COMPRESSED, "accounts": {"size": 2},
                "campaign_contacts": {"count_weights": (0.2, 0.4, 0.4)}}
SMALL_BUYING = {**BUYING, "horizon": {"until": "PT1H"}}


@pytest.fixture(scope="module")
def small():
    store = MemoryPersistence()
    run(store, config=SMALL_CONFIG, ticks=16, workload=SMALL_BUYING)
    assert of_type(store, ORDER_CONTACT)
    return store


def _rows(result):
    def rows(name: str) -> list[dict]:
        entry = next(e for e in result.manifest.datasets if e.schema.name == name)
        return [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]
    return rows


@pytest.fixture(scope="module")
def exported(population, tmp_path_factory):
    _, current = population
    return _rows(export_job(current, tmp_path_factory.mktemp("contacts_export")))


@pytest.fixture(scope="module")
def marketing_campaigns():
    """The identities of the campaigns a default marketing_funnel run records for its export."""
    store = MemoryPersistence()
    current = SimulationJob(job_id="marketing", definition=marketing_funnel, persistence=store,
                            backend_factory=lambda at: SimPyBackend(origin=at))
    current.initialize({})
    current.run_trigger(trigger_id="t0")
    return {(c.attributes["campaign_key"], c.attributes["channel"]) for c in of_type(store, CAMPAIGN)}


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_an_order_reaches_none_one_or_several_campaigns_through_exported_identities(exported, marketing_campaigns):
    campaigns: dict[str, set] = defaultdict(set)
    for link in exported("entity.storefront_order_contact"):
        campaigns[link["order_id"]].add((link["campaign_key"], link["channel"]))
    orders = exported("entity.storefront_order")
    reached = Counter(min(len(campaigns.get(order["entity_id"], ())), 2) for order in orders)
    assert set(reached) == {0, 1, 2} and min(reached.values()) >= 2
    assert set().union(*campaigns.values()) == marketing_campaigns


def test_every_exported_link_resolves_and_its_contact_precedes_the_order(exported, population):
    store, _ = population
    placed = {o["entity_id"]: _at(o["placed_at"]) for o in exported("entity.storefront_order")}
    first = {}
    for row in sorted(exported("state_entry.storefront_order"), key=lambda r: _at(r["entered_at"])):
        first.setdefault(row["entity_id"], _at(row["entered_at"]))
    contacts = {c["entity_id"]: c for c in exported("entity.storefront_campaign_contact")}
    linked = {r["entity_id"]: _at(r["entered_at"]) for r in exported("state_entry.storefront_order_contact")}
    links = exported("entity.storefront_order_contact")
    assert links and set(linked) == {link["entity_id"] for link in links}
    for link in links:
        contact = contacts[link["contact_id"]]  # every link resolves to an exported contact and order
        assert _at(link["contacted_at"]) == _at(contact["contacted_at"]) < placed[link["order_id"]]
        assert linked[link["entity_id"]] == first[link["order_id"]] > placed[link["order_id"]]
        assert (link["campaign_key"], link["channel"]) == (contact["campaign_key"], contact["channel"])
    # Orders placed near the cutoff have neither a transition nor a link yet.
    unexported = [o for o in of_type(store, ORDER) if o.id not in placed]
    assert unexported and all(o.state == "placed" for o in unexported)
    assert not {link.attributes["order_id"] for link in of_type(store, ORDER_CONTACT)} - set(placed)


def test_a_visit_is_brought_by_its_last_contact_and_accounts_collect_several(population):
    store, _ = population
    sessions = {s.id: s for s in of_type(store, SESSION)}
    by_visit: dict[str, list] = defaultdict(list)
    for contact in of_type(store, CONTACT):
        by_visit[contact.attributes["visit_id"]].append(contact)
    assert len(by_visit) < len(sessions)  # some visits came with no campaign
    for contacts in by_visit.values():
        contacts.sort(key=lambda c: c.attributes["sequence"])
        session = sessions[contacts[0].attributes["session_id"]]
        assert [c.attributes["touch"] for c in contacts] == ["prior"] * (len(contacts) - 1) + ["arrival"]
        assert contacts[-1].attributes["contacted_at"] == session.attributes["started_at"]
        assert [c.attributes["contacted_at"] for c in contacts] == sorted(c.attributes["contacted_at"] for c in contacts)
        assert {c.attributes["account_id"] for c in contacts} == {session.attributes.get("account_id")}
    links = of_type(store, ORDER_CONTACT)
    visits = defaultdict(set)
    for link in links:
        visits[link.attributes["order_id"]].add(store.entity(CONTACT, link.attributes["contact_id"]).attributes["visit_id"])
    orders = {o.id: o for o in of_type(store, ORDER)}
    assert any(len(v) >= 2 for v in visits.values())  # an account's earlier visits count too
    for order_id, linked_visits in visits.items():
        if "account_id" not in orders[order_id].attributes:
            assert len(linked_visits) == 1  # a guest's order links only its own visit
    assert violations(store) == []


def test_the_account_is_null_for_a_guest_contact_never_a_default(exported):
    contacts = exported("entity.storefront_campaign_contact")
    accounts = {c["account_id"] for c in contacts}
    assert None in accounts and len(accounts) > 2 and "" not in accounts


def _without_contacts(store) -> list[str]:
    entities = sorted((e for e in store.entities() if e.entity_type not in {CONTACT, ORDER_CONTACT}),
                      key=lambda e: (e.entity_type, e.id))
    events = sorted((e for e in store.events() if e.entity_type not in {CONTACT, ORDER_CONTACT}),
                    key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def test_contacts_change_nothing_else_and_nothing_runs_without_them(small):
    plain = MemoryPersistence()
    config = {name: value for name, value in SMALL_CONFIG.items() if name != "campaign_contacts"}
    current = run(plain, config=config, ticks=16, workload=SMALL_BUYING)
    assert "campaign_contacts" not in current.state().config_json
    assert not {e.entity_type for e in plain.entities()} & {CONTACT, ORDER_CONTACT}
    assert _without_contacts(small) == _without_contacts(plain)


def _crash_before_every(events: set[str], crashed: list, monkeypatch) -> None:
    original = store_contacts.act

    def act(engine, target, name, **kwargs):
        if name in events and (target.id, name) not in crashed:
            crashed.append((target.id, name))
            raise RuntimeError(f"process died before {name}")
        return original(engine, target, name, **kwargs)

    monkeypatch.setattr(store_contacts, "act", act)
    monkeypatch.setattr(contact_links, "act", act)


def test_a_crash_inside_any_contact_step_recovers_to_the_same_data(small, monkeypatch):
    crashed: list = []
    _crash_before_every({"record", "link"}, crashed, monkeypatch)
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(SMALL_CONFIG, workload=SMALL_BUYING)
    for index in range(16):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(recovered), True
    assert {name for _, name in crashed} == {"record", "link"}
    assert data(recovered) == data(small)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "storefront_contacts.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sfc_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_a_restarted_durable_store_holds_the_same_contacts_as_a_continuous_memory_run(tmp_path, factory):
    # The smallest scenario with linked orders: a short cancellation window, seven ticks.
    config, workload, ticks = {**SMALL_CONFIG, "cancellation_window": "PT10M", "cancel_after": "PT5M"}, {
        **SMALL_BUYING, "horizon": {"until": "PT15M"}}, 7
    continuous = MemoryPersistence()
    run(continuous, config=config, ticks=ticks, workload=workload)
    durable = factory(tmp_path)
    try:
        run(durable, config=config, ticks=ticks, workload=workload, restart=True)
        assert of_type(durable, ORDER_CONTACT)
        assert data(durable) == data(continuous)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()
