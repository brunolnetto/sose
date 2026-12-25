"""Invariants of the opt-in delivery promise and item returns (#1023).

- **SF-09** At every return, the units returned so far of an order item (all its
  returns requested up to that instant) are at most the units of the item
  delivered by then: none before the order's delivery, its quantity after.
- **SF-10** A return line names an item of its order, with the item's SKU, at
  least one unit, and a refund due between 0 and the price of its units.
- **SF-11** A promised delivery date, when an order has one, is not before the
  order's placement.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sose.core.entity_reads import entity_reads_of

from .foundation import ORDER
from .return_chart import RETURN, RETURN_LINE

TRANSITION = "entity.state_transition"


def _deliveries(reads) -> dict[str, datetime]:
    return {event.entity_id: event.occurred_at for event in reads.events()
            if event.name == TRANSITION and event.entity_type == ORDER
            and event.payload.get("trigger") == "deliver"}


def _names_item(line, order) -> bool:
    index, lines = line.attributes["line"], order.attributes["lines"]
    return 0 <= index < len(lines) and lines[index][0] == line.attributes["sku"]


def _line_problems(line, order) -> list[str]:
    if not _names_item(line, order):
        return [f"SF-10 return line {line.id} names no item of order {order.id}"]
    index, lines = line.attributes["line"], order.attributes["lines"]
    quantity, refund = int(line.attributes["quantity"]), int(line.attributes["refund_due_minor"])
    if quantity < 1 or not 0 <= refund <= quantity * int(lines[index][2]):
        return [f"SF-10 return line {line.id} refunds {refund} for {quantity} units"]
    return []


def _item_problems(order, returns: list, delivered_at: datetime | None) -> list[str]:
    returned: dict[int, int] = defaultdict(int)
    problems = []
    for requested_at, line in sorted(returns, key=lambda pair: (pair[0], pair[1].id)):
        index = line.attributes["line"]
        returned[index] += int(line.attributes["quantity"])
        delivered = 0 if delivered_at is None or delivered_at > requested_at else int(
            order.attributes["lines"][index][1])
        if returned[index] > delivered:
            problems.append(f"SF-09 order {order.id} line {index} has {returned[index]} units returned "
                            f"and {delivered} delivered at {requested_at.isoformat()}")
    return problems


def _promise_problems(order) -> list[str]:
    promised = order.attributes.get("promised_delivery_at")
    if promised is not None and datetime.fromisoformat(promised) < datetime.fromisoformat(
            order.attributes["placed_at"]):
        return [f"SF-11 order {order.id} is promised before its placement"]
    return []


def _records(reads) -> tuple[dict, dict, list]:
    """Orders by id, the request time of each return, and the return lines."""
    orders, requested, lines = {}, {}, []
    for entity in reads.entities():
        if entity.entity_type == ORDER:
            orders[entity.id] = entity
        elif entity.entity_type == RETURN:
            requested[entity.id] = entity.created_at
        elif entity.entity_type == RETURN_LINE:
            lines.append(entity)
    return orders, requested, lines


def return_violations(persistence) -> list[str]:
    """SF-09, SF-10 and SF-11 of the persisted run; empty when sound or not configured."""
    reads = entity_reads_of(persistence)
    orders, requested, lines = _records(reads)
    problems = [problem for order in orders.values() for problem in _promise_problems(order)]
    by_order: dict[str, list] = defaultdict(list)
    for line in lines:
        order = orders[line.attributes["order_id"]]
        problems.extend(_line_problems(line, order))
        if _names_item(line, order):
            by_order[order.id].append((requested[line.attributes["return_id"]], line))
    delivered = _deliveries(reads) if by_order else {}
    for order_id, returns in sorted(by_order.items()):
        problems.extend(_item_problems(orders[order_id], returns, delivered.get(order_id)))
    return problems
