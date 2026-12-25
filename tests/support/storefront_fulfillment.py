"""The example population of Storefront orders fulfilled by Warehouse Fulfillment (#1025)."""

from __future__ import annotations

from collections import defaultdict

from sose.examples.storefront.foundation import ORDER
from sose.examples.storefront_fulfillment import StorefrontFulfillment
from sose.examples.warehouse_fulfillment.intake_chart import INTAKE_ORDER_TYPE, SHIPMENT_TYPE
from tests.support.storefront import COMPRESSED, of_type

# Arrivals until the cut, so late orders are released but not yet shipped; carts
# that add the viewed SKU again, so lines of several units can be split.
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 40.0, "per": "PT1H"},
    "horizon": {"until": "PT150M"},
    "decisions": {"cart": {"add_viewed": 0.4, "remove_item": 0.02, "abandon_cart": 0.08}},
}
INTAKE = {"handling_time": "PT10M", "backorder_delay_min": "PT20M", "backorder_delay_max": "PT45M",
          "split_probability": 0.6, "origin_warehouse": "dc-east"}
TRIGGERS = 30  # the cut: two and a half hours of five-minute ticks


def pair(store) -> StorefrontFulfillment:
    return StorefrontFulfillment(store)


def run(store, *, triggers: int = TRIGGERS, restart_with=None) -> StorefrontFulfillment:
    """Run the pair to the cut; ``restart_with(store)`` reopens the store before every trigger."""
    current = pair(store)
    current.initialize(storefront_config=COMPRESSED, storefront_workload=WORKLOAD,
                       fulfillment_config={"storefront_intake": INTAKE})
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            current = pair(store)
        current.run_trigger(f"t{index}")
    return current


def shipped_by_item(store) -> dict[tuple[str, int], list[int]]:
    """Quantities of every shipped shipment, per storefront order item."""
    parts: dict[tuple[str, int], list[int]] = defaultdict(list)
    for shipment in of_type(store, SHIPMENT_TYPE):
        if shipment.state == "shipped":
            for item in shipment.attributes["items"]:
                parts[(shipment.attributes["storefront_order_id"], item["line"])].append(item["quantity"])
    return parts


def ordered_by_item(store) -> dict[tuple[str, int], int]:
    """Ordered quantity of every item of a storefront order the warehouse received."""
    received = {order.attributes["storefront_order_id"] for order in of_type(store, INTAKE_ORDER_TYPE)}
    return {(order.id, line): int(quantity)
            for order in of_type(store, ORDER) if order.id in received
            for line, (_sku, quantity, _price) in enumerate(order.attributes["lines"])}


# The full cut: an order is split and its back-ordered part waits, so the
# ``first_part`` and ``backorder_delay`` draws appear in the seed map too.
SEED_MAP_TRIGGERS = TRIGGERS


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, triggers=SEED_MAP_TRIGGERS)
    return store
