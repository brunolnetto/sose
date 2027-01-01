"""Shared by the checks: an order item names a line of its storefront order."""

from __future__ import annotations

from sose.examples.organization_run.references import Check


def is_item(check: Check, order_id: str, line: int, sku: str) -> bool:
    """``(order_id, line)`` is an item of the storefront order, with ``sku``."""
    lines = check.ids("storefront_order").get(order_id, {}).get("lines") or []
    return 0 <= line < len(lines) and lines[line][0] == sku


def expect_items(check: Check, entity_type: str, field: str) -> None:
    """Every item of ``entity_type.field`` is an item of the row's storefront order."""
    for row in check.rows.get(entity_type, ()):
        for item in row[field]:
            check.expect(f"{entity_type}.{field}", row["entity_id"],
                         is_item(check, row["storefront_order_id"], item["line"], item["sku"]))


def expect_same_order_as_shipment(check: Check, entity_type: str) -> None:
    """A row's storefront order is its warehouse shipment's."""
    shipments = check.ids("warehouse_shipment")
    for row in check.rows.get(entity_type, ()):
        shipment = shipments.get(row["warehouse_shipment_id"], {})
        check.expect(f"{entity_type}.storefront_order_id=shipment", row["entity_id"],
                     shipment.get("storefront_order_id") == row["storefront_order_id"])


def shipped_reached(check: Check, entity_type: str, rule: str) -> None:
    """Every shipped warehouse shipment has a row of ``entity_type`` in the same export."""
    reached = check.values(entity_type, "warehouse_shipment_id")
    for row in check.rows.get("warehouse_shipment", ()):
        if row["state"] == "shipped":
            check.expect(rule, row["entity_id"], row["entity_id"] in reached)
