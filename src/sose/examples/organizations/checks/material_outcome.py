"""Rules of ``p2p.material_received`` and ``p2p.material_declined`` (#1077).

A production order consumed the outcome of its own requisition, and left waiting
for material only with its receipt.
"""

from __future__ import annotations

from sose.examples.organization_run.references import Check

# Order states a production order reaches before it requests material, or without it.
_BEFORE_MATERIAL = frozenset({"planned", "waiting_material", "cancelled"})
# A requisition's state for each outcome the production order consumed.
_SETTLED = {"received": "received", "declined": "unsourced"}


def _settles(order: dict, requisition: dict) -> bool:
    """The order consumed its own requisition's outcome; a decline cancelled it."""
    outcome = order["material_outcome"]
    return (requisition["demand_id"] == order["entity_id"] and requisition["state"] == _SETTLED.get(outcome)
            and (outcome != "declined" or order["state"] == "cancelled"))


def check(check: Check) -> None:
    requisitions, orders = check.ids("p2p_requisition"), check.ids("production_order")
    for row in orders.values():
        requisition = requisitions.get(row.get("material_requisition_id"))
        if requisition is not None:
            check.expect("production_order material outcome is its requisition's", row["entity_id"],
                         _settles(row, requisition))
    for requisition in requisitions.values():
        order = orders.get(requisition["demand_id"]) if requisition["demand_type"] == "production_order" else None
        if order is not None and order["state"] not in _BEFORE_MATERIAL:
            check.expect("production_order left waiting with its receipt", order["entity_id"],
                         order.get("material_requisition_id") == requisition["entity_id"]
                         and order.get("material_outcome") == "received")
