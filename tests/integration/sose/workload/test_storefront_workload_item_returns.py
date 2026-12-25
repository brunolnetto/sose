"""#1023: opt-in promised delivery dates and returns by order item, judged from the export."""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime
from uuid import uuid4

import pytest

from sose.examples.storefront import item_returns as store_returns
from sose.examples.storefront.config import StorefrontConfig
from sose.examples.storefront.foundation import ORDER
from sose.examples.storefront.invariants import violations
from sose.examples.storefront.return_chart import RETURN, RETURN_LINE
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.storefront import COMPRESSED, WORKLOAD, data, job, of_type, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 48  # four hours: every return of the population is requested and received inside the run
# Buying shoppers who often return, with carts of several units, two returns per order often enough,
# and promises around the delivery, so some orders arrive late and some early.
RETURNS = {**COMPRESSED, "delivery_promise": {"days": (0, 1), "missing_probability": 0.2},
           "item_returns": {"second_return_after": "PT30M", "second_return_probability": 0.8,
                            "line_probability": 0.5, "partial_refund_probability": 0.4}}
BUYING = {**WORKLOAD, "arrival": {"kind": "poisson", "rate": 60.0, "per": "PT1H"}, "horizon": {"until": "PT1H"},
          "decisions": {
    "cart": {"keep_browsing": 0.1, "add_viewed": 0.35, "remove_item": 0.05, "checkout": 0.4, "abandon_cart": 0.1},
    "after_purchase": {"keep_order": 0.2, "cancel_order": 0.05, "return_order": 0.75}}}


@pytest.fixture(scope="module")
def population():
    store = MemoryPersistence()
    current = run(store, config=RETURNS, ticks=TICKS, workload=BUYING)
    return store, current


@pytest.fixture(scope="module")
def exported(population, tmp_path_factory):
    _, current = population
    result = export_job(current, tmp_path_factory.mktemp("item_returns_export"))

    def rows(name: str) -> list[dict]:
        entry = next(e for e in result.manifest.datasets if e.schema.name == name)
        return [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]

    rows.schema = lambda name: next(e for e in result.manifest.datasets if e.schema.name == name).schema
    return rows


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_the_invariants_hold_on_the_population(population):
    store, _ = population
    assert of_type(store, RETURN_LINE) and violations(store) == []


def test_lateness_against_the_promise_is_derivable_from_the_export(exported):
    delivered = {r["entity_id"]: _at(r["entered_at"]) for r in exported("state_entry.storefront_order")
                 if r["trigger"] == "deliver"}
    orders = exported("entity.storefront_order")
    assert exported.schema("entity.storefront_order").by_name()["promised_delivery_at"].nullable
    promised = [o for o in orders if o["promised_delivery_at"] is not None]
    assert any(o["promised_delivery_at"] is None for o in orders) and promised  # missing is null, never a default
    assert all(_at(o["promised_delivery_at"]) >= _at(o["placed_at"]) for o in promised)
    late = [o for o in promised if o["entity_id"] in delivered and delivered[o["entity_id"]] > _at(
        o["promised_delivery_at"])]
    on_time = [o for o in promised if o["entity_id"] in delivered and delivered[o["entity_id"]] <= _at(
        o["promised_delivery_at"])]
    assert late and on_time


def _returned_items(exported) -> dict[tuple[str, int], list[dict]]:
    requested = {r["entity_id"]: _at(r["created_at"]) for r in exported("entity.storefront_return")}
    items: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for line in exported("entity.storefront_return_line"):
        items[(line["order_id"], line["line"])].append({**line, "requested_at": requested[line["return_id"]]})
    return items


def test_partial_returns_and_two_returns_of_one_item_come_from_the_process(exported):
    orders = {o["entity_id"]: o for o in exported("entity.storefront_order")}
    items = _returned_items(exported)
    partial = [(order, line) for (order, line), rows in items.items()
               if sum(r["quantity"] for r in rows) < orders[order]["lines"][line][1]]
    twice = [key for key, rows in items.items() if len({r["return_id"] for r in rows}) == 2]
    assert partial and twice
    returns_per_order = defaultdict(set)
    for (order, _line), rows in items.items():
        returns_per_order[order].update(r["return_id"] for r in rows)
    assert {len(ids) for ids in returns_per_order.values()} == {1, 2}


def test_returned_units_never_exceed_the_delivered_units_and_refunds_never_exceed_the_price(exported):
    orders = {o["entity_id"]: o for o in exported("entity.storefront_order")}
    delivered = {r["entity_id"]: _at(r["entered_at"]) for r in exported("state_entry.storefront_order")
                 if r["trigger"] == "deliver"}
    for (order, line), rows in _returned_items(exported).items():
        sku, quantity, price = orders[order]["lines"][line]
        total = 0
        for row in sorted(rows, key=lambda r: r["requested_at"]):
            total += row["quantity"]
            assert delivered[order] < row["requested_at"] and total <= quantity
            assert row["sku"] == sku and row["unit_price_minor"] == price
            assert 0 <= row["refund_due_minor"] <= row["quantity"] * price
    refunds = exported("entity.storefront_return_line")
    assert any(r["refund_due_minor"] < r["quantity"] * r["unit_price_minor"] for r in refunds)
    assert any(r["reason"] is None for r in refunds) and any(r["reason"] for r in refunds)
    assert exported.schema("entity.storefront_return_line").by_name()["reason"].nullable


def test_every_return_and_line_is_requested_at_creation_and_received_after_the_transit(exported):
    entries = defaultdict(dict)
    for name in ("state_entry.storefront_return", "state_entry.storefront_return_line"):
        for row in exported(name):
            entries[row["entity_id"]][row["state"]] = _at(row["entered_at"])
    lines = exported("entity.storefront_return_line")
    transit = StorefrontConfig(**COMPRESSED).return_transit
    rows = (*exported("entity.storefront_return"), *lines)
    for row in rows:
        requested = entries[row["entity_id"]]["requested"]
        assert requested == _at(row["created_at"])
        assert row["state"] == "requested" or entries[row["entity_id"]]["received"] - requested == transit
    assert {row["state"] for row in rows} == {"requested", "received"}  # the last are still in transit
    # ADR-0023: the header carries no totals; units and refund due per return are sums of its lines.
    assert not {"units", "refund_due_minor"} & set(exported.schema("entity.storefront_return").by_name())


def test_an_order_returned_by_item_follows_the_keep_path(population):
    store, _ = population
    returned = {r.attributes["order_id"] for r in of_type(store, RETURN)}
    # Closed when its return window ended inside the run, delivered otherwise; never returning.
    assert returned and {store.entity(ORDER, order).state for order in returned} == {"delivered", "closed"}
    assert not [o for o in of_type(store, ORDER) if o.state in {"returning", "returned"}]


def test_a_late_second_return_is_requested_inside_the_window_and_may_arrive_after_the_close():
    """Spec section 5.4: only the request must fall inside the return window."""
    store = MemoryPersistence()
    late = {**RETURNS, "item_returns": {**RETURNS["item_returns"], "second_return_after": "PT55M",
                                        "second_return_probability": 1.0}}
    # Arrivals in the first 20 minutes and a run long enough for their second returns to arrive.
    run(store, config=late, ticks=64, workload={**BUYING, "horizon": {"until": "PT20M"}})
    closed = {e.entity_id: e.occurred_at for e in store.events()
              if e.name == "entity.state_transition" and e.payload.get("trigger") == "close"}
    received = {e.entity_id: e.occurred_at for e in store.events()
                if e.name == "entity.state_transition" and e.entity_type == RETURN
                and e.payload.get("trigger") == "receive"}
    seconds = [r for r in of_type(store, RETURN) if r.attributes["return_number"] == 2
               and r.attributes["order_id"] in closed]
    assert seconds and all(r.created_at < closed[r.attributes["order_id"]] for r in seconds)
    assert any(received[r.id] > closed[r.attributes["order_id"]] for r in seconds if r.id in received)
    assert violations(store) == []


def test_a_run_restarted_at_every_trigger_equals_a_continuous_one(population):
    store, _ = population
    restarted = MemoryPersistence()
    run(restarted, config=RETURNS, ticks=TICKS, workload=BUYING, restart=True)
    assert data(restarted) == data(store)


def test_a_crash_between_saving_a_return_and_scheduling_its_receipt_recovers(population, monkeypatch):
    store, _ = population
    original, crashed = store_returns.schedule, []

    def schedule(engine, target, event, due_at, **kwargs):
        if target.entity_type == RETURN_LINE and target.id not in crashed:
            crashed.append(target.id)
            raise RuntimeError("process died before scheduling a receipt")
        return original(engine, target, event, due_at, **kwargs)

    monkeypatch.setattr(store_returns, "schedule", schedule)
    recovered = MemoryPersistence()
    current = job(recovered)
    current.initialize(RETURNS, workload=BUYING)
    for index in range(TICKS):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(recovered), True
    assert crashed and data(recovered) == data(store)


def test_without_the_options_nothing_changes():
    store = MemoryPersistence()
    current = run(store, config=COMPRESSED, ticks=12, workload=BUYING)
    assert "item_returns" not in current.state().config_json
    assert "delivery_promise" not in current.state().config_json
    assert not {e.entity_type for e in store.entities()} & {RETURN, RETURN_LINE}
    assert not [o for o in of_type(store, ORDER) if "promised_delivery_at" in o.attributes]


def test_a_promise_alone_returns_whole_orders_and_never_misses_when_told_not_to():
    store = MemoryPersistence()
    run(store, config={**COMPRESSED, "delivery_promise": {"missing_probability": 0.0}}, ticks=TICKS,
        workload=BUYING)
    orders = of_type(store, ORDER)
    assert orders and all(o.attributes["promised_delivery_at"] for o in orders)
    assert [o for o in orders if o.state == "returned"] and not of_type(store, RETURN)


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "storefront_item_returns.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sfr_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_a_restarted_durable_store_holds_the_same_returns_as_a_continuous_memory_run(tmp_path, factory):
    workload, ticks = {**BUYING, "horizon": {"until": "PT20M"}}, 36
    store = MemoryPersistence()
    run(store, config=RETURNS, ticks=ticks, workload=workload)
    durable = factory(tmp_path)
    try:
        run(durable, config=RETURNS, ticks=ticks, workload=workload, restart=True)
        assert of_type(durable, RETURN_LINE)
        assert data(durable) == data(store)
    finally:
        close = getattr(durable, "close", None)
        if callable(close):
            close()
