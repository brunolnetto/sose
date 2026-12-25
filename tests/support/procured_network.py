"""The example population of a warehouse network bought by a supplier population (#1028).

``tee`` has two suppliers at once; ``mug`` changes supplier half a day into the
run (``acme`` until ``SWITCH``, ``initech`` from then on); ``poster``'s contract
started before the records and ``hoodie``'s has no end.
"""

from __future__ import annotations

from datetime import timedelta

from sose.examples.procured_network import ProcuredFulfillmentNetwork
from sose.examples.storefront.config import ORIGIN
from tests.support.fulfillment_network import INTAKE, STOREFRONT, WORKLOAD

SWITCH = ORIGIN + timedelta(hours=12)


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
    "adjustment_probability": 0.3,
}
POPULATION = {
    "suppliers": [{"supplier": "acme", "name": "Acme Supply"}, {"supplier": "globex", "name": "Globex Trading"},
                  {"supplier": "initech", "name": "Initech Goods"}],
    "contracts": [
        {"supplier": "acme", "sku": "tee", "unit_price_minor": 850, "currency": "BRL", "lead_time": "PT8H"},
        {"supplier": "globex", "sku": "tee", "unit_price_minor": 820, "currency": "BRL", "lead_time": "PT12H"},
        {"supplier": "acme", "sku": "mug", "unit_price_minor": 410, "currency": "BRL", "lead_time": "PT6H",
         "valid_to": SWITCH.isoformat()},
        {"supplier": "initech", "sku": "mug", "unit_price_minor": 395, "currency": "BRL", "lead_time": "PT10H",
         "valid_from": SWITCH.isoformat()},
        {"supplier": "globex", "sku": "hoodie", "unit_price_minor": 2105, "currency": "BRL", "lead_time": "PT9H",
         "valid_from": ORIGIN.isoformat()},
        {"supplier": "initech", "sku": "poster", "unit_price_minor": 299, "currency": "BRL", "lead_time": "PT7H",
         "valid_to": (ORIGIN + timedelta(days=30)).isoformat()},
    ],
}
TRIGGERS = 16  # the cut: past the switch, both tee suppliers and the first receipt


def quartet(store) -> ProcuredFulfillmentNetwork:
    return ProcuredFulfillmentNetwork(store)


def initialize(store) -> ProcuredFulfillmentNetwork:
    current = quartet(store)
    current.initialize(storefront_config=STOREFRONT, storefront_workload=WORKLOAD,
                       fulfillment_config={"storefront_intake": INTAKE},
                       management_config={"network": NETWORK}, p2p_config={"population": POPULATION})
    return current


def run(store, *, triggers: int = TRIGGERS, restart_with=None, observe=None) -> ProcuredFulfillmentNetwork:
    """Run the four jobs to the cut; ``restart_with(store)`` reopens the store before every trigger.

    ``observe(quartet)`` is called after every trigger.
    """
    current = initialize(store)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            current = quartet(store)
        current.run_trigger(f"t{index}")
        if observe is not None:
            observe(current)
    return current


SEED_MAP_TRIGGERS = 12  # past the first tee purchase, so a supplier is drawn


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store, triggers=SEED_MAP_TRIGGERS)
    return store
