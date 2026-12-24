"""Sellable allocation and reservations: the storefront's one finite resource (#737).

Each listed SKU carries the ``allocation`` of units the inventory owner made
sellable here. A checkout reserves every line against it; a unit is taken while
its reservation is ``held`` (during payment), ``committed`` (to a placed order)
or ``transferred`` (handed to fulfilment), and is free again once ``released``
(a declined, abandoned or cancelled purchase). Availability is derived from the
reservation records, never kept in a counter, so it cannot drift from them.

A shopper does not queue for stock: a checkout that cannot reserve a line is
refused at once (``out_of_stock`` or ``delisted``) and the cart reopens.
Physical stock, restocking and the units of returned goods belong to the
inventory domains; a return does not raise the storefront's allocation.
"""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of

from .foundation import RESERVATION, SKU, require, sku_id

TAKEN = frozenset({"held", "committed", "transferred"})


def taken_units(persistence) -> dict[str, int]:
    """Units of each SKU held by a reservation in a taking state."""
    persistence = entity_reads_of(persistence)
    taken: dict[str, int] = {}
    for entity in persistence.entities():
        if entity.entity_type == RESERVATION and entity.state in TAKEN:
            sku = entity.attributes["sku"]
            taken[sku] = taken.get(sku, 0) + int(entity.attributes["quantity"])
    return taken


def available(persistence, sku: str, taken: dict[str, int] | None = None) -> int:
    listing = require(persistence, SKU, sku_id(sku))
    taken = taken_units(persistence) if taken is None else taken
    return int(listing.attributes["allocation"]) - taken.get(sku, 0)


def refusal(persistence, lines) -> str | None:
    """Why ``lines`` cannot all be reserved now, or ``None`` when they can."""
    taken = taken_units(persistence)
    reason = None
    for sku, quantity, _price in lines:
        if require(persistence, SKU, sku_id(sku)).state != "listed":
            return "delisted"
        if available(persistence, sku, taken) < quantity:
            reason = "out_of_stock"
    return reason
