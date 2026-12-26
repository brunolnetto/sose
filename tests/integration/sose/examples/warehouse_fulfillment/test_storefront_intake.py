"""#1025: Warehouse Fulfillment ships the orders the storefront releases, in parts."""
from __future__ import annotations

from collections import Counter
from datetime import datetime

import pytest

from sose.composition.model import DeliveryStatus
from sose.examples.storefront.config import DEFAULT_SKUS
from sose.examples.storefront.foundation import ORDER
from sose.examples.storefront.release_handoff import CONTRACT_NAME, publish_releases
from sose.examples.warehouse_fulfillment.intake_chart import INTAKE_ORDER_TYPE, SHIPMENT_TYPE
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import data, of_type, transitions
from tests.support.storefront_fulfillment import INTAKE, ordered_by_item, run, shipped_by_item

SHORT = 18  # the restart comparison runs a shorter cut


@pytest.fixture(scope="module")
def reference():
    store = MemoryPersistence()
    return store, run(store)


def _releases(store) -> dict[str, datetime]:
    return {e.entity_id: e.occurred_at for e in store.events()
            if e.entity_type == ORDER and e.payload.get("trigger") == "release"}


def _shipped_at(store, shipment_id: str) -> datetime:
    return dict(transitions(store, shipment_id))["ship"]


def test_every_release_up_to_the_cut_is_received_once_by_boundary_message(reference):
    store, current = reference
    releases = _releases(store)
    orders = of_type(store, INTAKE_ORDER_TYPE)
    assert len(releases) > 10
    assert sorted(o.attributes["storefront_order_id"] for o in orders) == sorted(releases)
    with store.transaction() as uow:
        deliveries = [d for d in uow.boundary_deliveries() if d.contract_name == CONTRACT_NAME]
        messages = {d.message_id: uow.get_boundary_message(d.message_id) for d in deliveries}
    assert {d.status for d in deliveries} == {DeliveryStatus.CONSUMED}
    assert {d.consumer_effect_id for d in deliveries} == {o.id for o in orders}
    events = {e.event_id: e for e in store.events()}
    for order in orders:
        message = messages[order.attributes["message_id"]]
        cause = events[message.causation_id]
        assert (message.causation_kind, cause.entity_id, cause.payload["trigger"]) == (
            "event", order.attributes["storefront_order_id"], "release")
    # Publishing again is a no-op: every release is already a durable message.
    assert publish_releases(store, owner_id=current.storefront.job_id,
                            until=current.fulfillment.state().logical_time) == ()


def test_every_shipment_points_to_an_existing_storefront_order_item(reference):
    store, _ = reference
    storefront = {o.id: o.attributes["lines"] for o in of_type(store, ORDER)}
    skus = {sku.key for sku in DEFAULT_SKUS}
    shipments = of_type(store, SHIPMENT_TYPE)
    assert shipments
    for shipment in shipments:
        lines = storefront[shipment.attributes["storefront_order_id"]]
        assert shipment.attributes["origin_warehouse"] == INTAKE["origin_warehouse"]
        assert shipment.attributes["units"] == sum(i["quantity"] for i in shipment.attributes["items"])
        for item in shipment.attributes["items"]:
            assert lines[item["line"]][0] == item["sku"] and item["sku"] in skus
            assert item["quantity"] >= 1


def test_the_shipped_sum_per_item_never_exceeds_the_ordered_quantity(reference):
    store, _ = reference
    ordered, shipped = ordered_by_item(store), shipped_by_item(store)
    assert set(shipped) <= set(ordered)
    assert all(sum(parts) <= ordered[item] for item, parts in shipped.items())
    planned: Counter = Counter()
    for shipment in of_type(store, SHIPMENT_TYPE):
        for item in shipment.attributes["items"]:
            planned[(shipment.attributes["storefront_order_id"], item["line"])] += item["quantity"]
    assert dict(planned) == ordered  # every unit is planned, none twice


def test_no_shipment_leaves_before_its_order_is_released(reference):
    store, _ = reference
    releases = _releases(store)
    for order in of_type(store, INTAKE_ORDER_TYPE):
        released = releases[order.attributes["storefront_order_id"]]
        assert datetime.fromisoformat(order.attributes["released_at"]) == released
        assert order.created_at >= released
    for shipment in of_type(store, SHIPMENT_TYPE):
        released = releases[shipment.attributes["storefront_order_id"]]
        assert shipment.created_at >= released
        if shipment.state == "shipped":
            shipped_at = _shipped_at(store, shipment.id)
            assert shipped_at == datetime.fromisoformat(shipment.attributes["planned_ship_at"])
            assert shipped_at >= released


def test_the_population_has_an_item_shipped_in_parts_and_one_not_shipped_at_the_cut(reference):
    store, _ = reference
    ordered, shipped = ordered_by_item(store), shipped_by_item(store)
    assert any(len(parts) >= 2 for parts in shipped.values())
    assert any(sum(shipped.get(item, [])) < quantity for item, quantity in ordered.items())
    assert any(len(o.attributes["items"]) >= 2 for o in of_type(store, INTAKE_ORDER_TYPE))


def test_an_order_is_shipped_when_all_its_shipments_left_and_partially_before(reference):
    store, current = reference
    cut = current.fulfillment.state().logical_time
    shipments = {s.id: s for s in of_type(store, SHIPMENT_TYPE)}
    states = Counter()
    for order in of_type(store, INTAKE_ORDER_TYPE):
        left = [shipments[sid].state == "shipped" for sid in order.attributes["shipment_ids"]]
        expected = "shipped" if all(left) else ("partially_shipped" if any(left) else "received")
        if datetime.fromisoformat(order.attributes["received_at"]) == cut:
            # #1029: received in the last tick, its receive and plan run at the next one.
            expected = "pending"
            assert {shipments[sid].state for sid in order.attributes["shipment_ids"]} == {"pending"}
        assert order.state == expected
        states[order.state] += 1
    assert states["shipped"] and states["received"]


def test_every_order_and_shipment_has_a_transition_from_the_tick_after_its_receipt(reference):
    """#1029: the export carries an entity from its first transition; none waits for its departure."""
    store, current = reference
    cut = current.fulfillment.state().logical_time
    moved = {e.entity_id for e in store.events()
             if e.name == "entity.state_transition" and e.payload.get("trigger") in {"receive", "plan"}}
    orders = of_type(store, INTAKE_ORDER_TYPE)
    for order in orders:
        if datetime.fromisoformat(order.attributes["received_at"]) < cut:
            assert {order.id, *order.attributes["shipment_ids"]} <= moved


def test_a_restarted_sqlite_run_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT)
    path = tmp_path / "storefront_fulfillment.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen).persistence
    try:
        assert of_type(durable, SHIPMENT_TYPE)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
