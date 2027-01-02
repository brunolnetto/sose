"""Rules and wiring of ``p2p.goods_received`` (#1028): a received purchase order is booked by the network."""

from __future__ import annotations

from sose.examples.organization_run.references import Check


def check(check: Check) -> None:
    booked = {row["cause_id"] for row in check.rows.get("warehouse_stock_movement", ()) if row["kind"] == "receipt"}
    for row in check.rows.get("p2p_purchase_order", ()):
        if row["state"] == "received":
            check.expect("received p2p_purchase_order booked by the network", row["entity_id"],
                         row["replenishment_id"] in booked)


def purchasing(producer: dict, consumer: dict, *, producer_id: str, consumer_id: str) -> None:
    """The network's supplier reorders are purchased through the producing P2P job."""
    consumer["network"] = {**(consumer.get("network") or {}), "purchasing": producer_id}
