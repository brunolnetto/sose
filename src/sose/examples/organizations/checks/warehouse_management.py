"""Warehouse Management's own rule: a movement's cause names a row of its cause type (#1027, #1062)."""

from __future__ import annotations

from sose.examples.organization_run.references import Check


def check(check: Check) -> None:
    """A movement's ``cause_id`` names a row of its ``cause_type``; an adjustment has none, or its count."""
    for row in check.rows.get("warehouse_stock_movement", ()):
        if row["cause_type"] is None:
            check.expect("warehouse_stock_movement.cause_id", row["entity_id"], row["cause_id"] is None)
            continue
        check.expect("warehouse_stock_movement.cause_id", row["entity_id"],
                     row["cause_id"] in check.ids(row["cause_type"]))
