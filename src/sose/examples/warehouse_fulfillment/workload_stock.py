"""Inventory ledger of warehouse workload orders (#744, ADR-0012).

Stock is a constraint, never a sampled decision. Workload orders allocate from
the domain's own ``warehouse_inventory_lot`` entities through its
``warehouse_allocation`` chart (``committed -> picked -> shipped``, or
``committed -> released``):

- an order allocates as much of its ``units`` as is available, from the
  requested SKU's lot first and then, when ``allow_substitute``, from the
  substitute lot; whatever cannot be allocated is short;
- an order with nothing available is stocked out (every unit short);
- the pick end consumes on-hand and allocated stock; the ship end ships the
  allocations; a cancellation releases them back to the lots.

The workload lots are seeded from the canonical ``primary_on_hand`` and
``substitute_on_hand`` settings under their own keys; there is no replenishment.
"""

from __future__ import annotations

from sose.core.identity import deterministic_id

from .entities import Allocation, InventoryLot
from .records import PRIMARY_SKU, SUBSTITUTE_SKU, _dispatch, _entity

LOT_TYPE = "warehouse_inventory_lot"
ALLOCATION_TYPE = "warehouse_allocation"
KEY_PREFIX = "warehouse-workload"
PRIMARY_LOT = "lot-a"
SUBSTITUTE_LOT = "lot-b"
EPSILON = 1e-9


def lot_id(lot_key: str) -> str:
    return deterministic_id("entity", LOT_TYPE, KEY_PREFIX, lot_key)


def seed_lots(context, config) -> list[InventoryLot]:
    stock = ((PRIMARY_LOT, PRIMARY_SKU, config.primary_on_hand),
             (SUBSTITUTE_LOT, SUBSTITUTE_SKU, config.substitute_on_hand))
    return [
        context.entities.create(
            InventoryLot, key=(KEY_PREFIX, key), state="available",
            attributes={"lot_key": key, "sku": sku, "on_hand": float(on_hand),
                        "initial_on_hand": float(on_hand), "allocated": 0.0},
        )
        for key, sku, on_hand in stock
    ]


def _available(lot) -> float:
    return max(0.0, float(lot.attributes["on_hand"]) - float(lot.attributes["allocated"]))


def _allocations(persistence, case) -> list:
    return [_entity(persistence, ALLOCATION_TYPE, aid) for aid in case.attributes.get("allocation_ids", [])]


def _save(persistence, *entities) -> None:
    with persistence.transaction() as uow:
        for entity in entities:
            uow.save_entity(entity)


def allocate(persistence, engine, case, *, allow_substitute: bool, default_units: float) -> str:
    """Commit the available stock to ``case``; return ``allocate`` or ``stock_out``.

    ``units`` defaults to the canonical ``requested_quantity``. Idempotent: the allocation, the lot projections and the case's quantities are
    saved in one transaction, so a retry finds them and only returns the event.
    """
    if "units_allocated" not in case.attributes:
        keys = (PRIMARY_LOT, SUBSTITUTE_LOT) if allow_substitute else (PRIMARY_LOT,)
        lots = [_entity(persistence, LOT_TYPE, lot_id(key)) for key in keys]
        units = float(case.attributes.setdefault("units", default_units))
        remaining, allocations = units, []
        for lot in lots:
            quantity = round(min(remaining, _available(lot)), 6)
            if quantity <= EPSILON:
                continue
            allocations.append(engine.context.entities.create(
                Allocation, key=(KEY_PREFIX, case.id, lot.id), state="committed",
                attributes={"order_id": case.id, "lot_id": lot.id, "requested_sku": PRIMARY_SKU,
                            "supplied_sku": lot.attributes["sku"], "quantity": quantity,
                            "substituted": lot.attributes["sku"] != PRIMARY_SKU},
            ))
            lot.attributes["allocated"] = round(float(lot.attributes["allocated"]) + quantity, 6)
            remaining = round(remaining - quantity, 6)
        case.attributes.update(
            units_allocated=round(units - remaining, 6), units_short=remaining,
            allocation_ids=[allocation.id for allocation in allocations],
        )
        _save(persistence, case, *lots, *allocations)
    return "allocate" if float(case.attributes["units_allocated"]) > EPSILON else "stock_out"


def _move_stock(persistence, case, *, flag: str, consume: bool) -> None:
    """Take the case's allocations off the lots once; ``consume`` also lowers on-hand."""
    if case.attributes.get(flag):
        return
    lots: dict[str, object] = {}
    for allocation in _allocations(persistence, case):
        lid = str(allocation.attributes["lot_id"])
        lot = lots.setdefault(lid, _entity(persistence, LOT_TYPE, lid))
        quantity = float(allocation.attributes["quantity"])
        if float(lot.attributes["allocated"]) + EPSILON < quantity:
            raise RuntimeError(f"lot {lid} has less allocated stock than allocation {allocation.id}")
        lot.attributes["allocated"] = round(float(lot.attributes["allocated"]) - quantity, 6)
        if consume:
            if float(lot.attributes["on_hand"]) + EPSILON < quantity:
                raise RuntimeError(f"lot {lid} has less on-hand stock than allocation {allocation.id}")
            lot.attributes["on_hand"] = round(float(lot.attributes["on_hand"]) - quantity, 6)
    case.attributes[flag] = True
    _save(persistence, case, *lots.values())


def _advance_allocations(persistence, engine, case, *, source: str, event: str) -> None:
    for allocation in _allocations(persistence, case):
        if allocation.state == source:
            _dispatch(engine, allocation, event, key=(KEY_PREFIX, allocation.id, event))


def consume_picked(persistence, engine, case) -> None:
    """At the pick end: picked units leave the lots; allocations become picked."""
    _move_stock(persistence, case, flag="stock_picked", consume=True)
    _advance_allocations(persistence, engine, case, source="committed", event="pick")


def ship_allocations(persistence, engine, case) -> None:
    """At the ship end: the case's picked allocations are shipped."""
    _advance_allocations(persistence, engine, case, source="picked", event="ship")


def release_cancelled(persistence, engine, case) -> None:
    """A cancelled order's committed stock becomes available again."""
    _move_stock(persistence, case, flag="stock_released", consume=False)
    _advance_allocations(persistence, engine, case, source="committed", event="release")
