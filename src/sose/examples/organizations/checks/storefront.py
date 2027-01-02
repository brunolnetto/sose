"""The storefront's own rules: a return line is an item of its order, and of its return's order (#1023)."""

from __future__ import annotations

from sose.examples.organization_run.references import Check

from ._items import is_item


def check(check: Check) -> None:
    returns = check.ids("storefront_return")
    for row in check.rows.get("storefront_return_line", ()):
        check.expect("storefront_return_line.line", row["entity_id"],
                     is_item(check, row["order_id"], row["line"], row["sku"]))
        check.expect("storefront_return_line.order_id=return", row["entity_id"],
                     returns.get(row["return_id"], {}).get("order_id") == row["order_id"])
