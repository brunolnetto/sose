"""The example population of Storefront orders shipped from a warehouse network (#1027)."""

from __future__ import annotations

from sose.examples.fulfillment_network import StorefrontFulfillmentNetwork
from tests.support.storefront import COMPRESSED

STOREFRONT = {**COMPRESSED, "tick_step": "PT1H", "step_interval": "PT1H"}
# Few shoppers who buy, over a day and a half, so positions run low and are replenished.
WORKLOAD = {
    "arrival": {"kind": "poisson", "rate": 3.0, "per": "PT1H"},
    "horizon": {"until": "PT30H"},
    "decisions": {"cart": {"add_viewed": 0.4, "remove_item": 0.02, "abandon_cart": 0.05}},
}
INTAKE = {"handling_time": "PT1H", "backorder_delay_min": "PT3H", "backorder_delay_max": "PT8H",
          "split_probability": 0.3}


def _stock(sku: str) -> list[dict]:
    return [
        {"warehouse": "dc-north", "sku": sku, "opening": 6, "reorder_point": 4, "reorder_quantity": 8},
        {"warehouse": "dc-south", "sku": sku, "opening": 3, "reorder_point": 2, "reorder_quantity": 3,
         "replenish_from": "dc-north"},
        {"warehouse": "dc-west", "sku": sku, "opening": 2, "reorder_point": 1, "reorder_quantity": 3},
    ]


NETWORK = {
    "routes": [{"origin": "dc-north", "destination": "dc-south", "hours": 5.0},
               {"origin": "dc-south", "destination": "dc-north", "hours": 5.0}],
    "stock": [line for sku in ("tee", "mug", "hoodie", "poster") for line in _stock(sku)],
    "supplier_lead_time_min": "PT6H", "supplier_lead_time_max": "PT14H",
    "adjustment_probability": 0.3,
}
TRIGGERS = 36  # the cut: a day and a half of hourly ticks


def trio(store) -> StorefrontFulfillmentNetwork:
    return StorefrontFulfillmentNetwork(store)


def initialize(store) -> StorefrontFulfillmentNetwork:
    current = trio(store)
    current.initialize(storefront_config=STOREFRONT, storefront_workload=WORKLOAD,
                       fulfillment_config={"storefront_intake": INTAKE},
                       management_config={"network": NETWORK})
    return current


def run(store, *, triggers: int = TRIGGERS, restart_with=None, observe=None) -> StorefrontFulfillmentNetwork:
    """Run the trio to the cut; ``restart_with(store)`` reopens the store before every trigger.

    ``observe(trio)`` is called after every trigger.
    """
    current = initialize(store)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            current = trio(store)
        current.run_trigger(f"t{index}")
        if observe is not None:
            observe(current)
    return current


SEED_MAP_TRIGGERS = 30  # past the first midnight, so a daily count is drawn


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, triggers=SEED_MAP_TRIGGERS)
    return store
