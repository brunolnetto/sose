"""The example plant whose raw material a supplier population buys (#1077).

``steel`` has two suppliers at once, so the supplier of the requisition is drawn.
"""

from __future__ import annotations

from sose.examples.procured_manufacturing import ProcuredManufacturing

MATERIAL = "steel-lot-a"  # the plant's raw material SKU
POPULATION = {
    "suppliers": [{"supplier": "forge", "name": "Forge Metals"}, {"supplier": "mill", "name": "Mill Steel"}],
    "contracts": [
        {"supplier": "forge", "sku": "steel", "unit_price_minor": 1250, "currency": "BRL", "lead_time": "PT3H30M"},
        {"supplier": "mill", "sku": "steel", "unit_price_minor": 1190, "currency": "BRL", "lead_time": "PT5H"},
    ],
}
INTAKE = {"materials": {MATERIAL: "steel"}}
TRIGGERS = 12  # past the receipt and the order's completion


def initialize(store, *, population=POPULATION) -> ProcuredManufacturing:
    plant = ProcuredManufacturing(store)
    plant.initialize(p2p_config={"population": population, "material_intake": INTAKE})
    return plant


def run(store, *, triggers: int = TRIGGERS, restart_with=None, population=POPULATION) -> ProcuredManufacturing:
    """Run both jobs to the cut; ``restart_with(store)`` reopens the store before every trigger."""
    plant = initialize(store, population=population)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            plant = ProcuredManufacturing(store)
        plant.run_trigger(f"t{index}")
    return plant


def seed_map_run():
    """The chain run of the seed map (``tests.support.seed_map.COMPOSED``)."""
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    run(store)
    return store
