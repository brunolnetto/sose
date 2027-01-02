"""Rules and wiring of ``warehouse_fulfillment.shipment_shipped`` (#1026, #1027), by destination."""

from __future__ import annotations

from collections import defaultdict

from sose.examples.organization_run.references import Check

from ._items import expect_items, expect_same_order_as_shipment, shipped_reached
from .order_released import RELEASED

_DELIVERED = RELEASED - {"released"}


def _ahead_of_carrier(check: Check) -> list[str]:
    """Orders the storefront delivered with fewer units delivered by the carrier."""
    settled: dict[str, int] = defaultdict(int)
    for row in check.rows.get("logistics_delivery", ()):
        if row["state"] == "delivered":
            settled[row["storefront_order_id"]] += int(row["units"])
    return check.ids_where("storefront_order", lambda row: row["state"] in _DELIVERED
                           and settled[row["entity_id"]] < int(row["units"]))


def check_carrier(check: Check) -> None:
    """To Logistics: each shipped shipment is a delivery of the same order and items."""
    expect_items(check, "logistics_delivery", "items")
    expect_same_order_as_shipment(check, "logistics_delivery")
    shipped_reached(check, "logistics_delivery", "shipped warehouse_shipment reached logistics")
    # The storefront does not consume the delivery notice: its order can be delivered
    # before the carrier delivered every shipment. Counted, never a failure.
    check.limitation("storefront_delivered_before_carrier", _ahead_of_carrier(check))


def check_network(check: Check) -> None:
    """To Warehouse Management: each shipped shipment is a pick of the same order and items."""
    expect_items(check, "warehouse_stock_pick", "lines")
    expect_same_order_as_shipment(check, "warehouse_stock_pick")
    shipped_reached(check, "warehouse_stock_pick", "shipped warehouse_shipment reached the network")
    # No fulfillment exception is fed back to the storefront (#1054). Counted, never a failure.
    check.limitation("short_pick_not_fed_back",
                     check.ids_where("warehouse_stock_pick", lambda row: row["units_short"]), issue=1054)


def origin_warehouses(producer: dict, consumer: dict, *, producer_id: str, consumer_id: str) -> None:
    """Shipments leave from the network's warehouses unless the intake names its own."""
    from sose.examples.warehouse_management.definition import definition

    intake = dict(producer.get("storefront_intake") or {})
    intake.setdefault("origin_warehouses", [w.name for w in definition.parse_config(consumer).network.warehouses])
    producer["storefront_intake"] = intake
