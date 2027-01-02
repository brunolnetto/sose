"""Rules of ``storefront.order_released`` (#1025): shipped items are order items; a release reaches fulfillment."""

from __future__ import annotations

from sose.examples.organization_run.references import Check

from ._items import expect_items

# Order states the storefront reaches only after the release.
RELEASED = frozenset({"released", "delivered", "returning", "returned", "closed"})


def check(check: Check) -> None:
    expect_items(check, "warehouse_shipment", "items")
    # A producer and its consumer run in the same trigger, but the consumer's first
    # transition runs at the next tick: a release of the cut's last tick may wait.
    intake = check.values("warehouse_storefront_order", "storefront_order_id")
    check.may_wait("released_in_the_last_tick")
    for row in check.rows.get("storefront_order", ()):
        if row["state"] in RELEASED:
            released_at = row["updated_at"] if row["state"] == "released" else None
            check.expect_or_wait("released storefront_order reached fulfillment", "released_in_the_last_tick",
                                 row, row["entity_id"] in intake, released_at)
