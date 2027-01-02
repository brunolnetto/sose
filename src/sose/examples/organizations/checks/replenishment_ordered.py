"""Rules of ``warehouse_management.replenishment_ordered`` (#1028): a purchase order buys its reorder."""

from __future__ import annotations

from sose.examples.organization_run.references import Check


def check(check: Check) -> None:
    reorders = check.ids("warehouse_replenishment")
    for row in check.rows.get("p2p_purchase_order", ()):
        reorder = reorders.get(row["replenishment_id"], {})
        check.expect("p2p_purchase_order=replenishment", row["entity_id"],
                     (reorder.get("warehouse"), reorder.get("sku")) == (row["warehouse"], row["sku"]))
    # A reorder of the cut's last tick may wait for the next P2P tick.
    purchased = check.values("p2p_purchase_order", "replenishment_id")
    check.may_wait("reordered_in_the_last_tick")
    for row in check.rows.get("warehouse_replenishment", ()):
        check.expect_or_wait("warehouse_replenishment bought by p2p", "reordered_in_the_last_tick",
                             row, row["entity_id"] in purchased, row["ordered_at"])
