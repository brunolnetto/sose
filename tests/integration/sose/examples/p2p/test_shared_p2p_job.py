"""#1077: one P2P job buys a warehouse network's reorders and a plant's material at once.

The warehouse keeps its own contract (``warehouse_management.replenishment_ordered``)
and the plant uses the generic one (``p2p.material_requested``); each side's
purchases are those of a run without the other, and each outcome goes back to its
own requester.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sose.backends.simpy import SimPyBackend
from sose.examples.manufacturing.definition import definition as manufacturing_definition
from sose.examples.manufacturing.material_request_handoff import publish_material_requests
from sose.examples.p2p.definition import definition as p2p_definition
from sose.examples.p2p.population_chart import PURCHASE_TYPE
from sose.examples.p2p.receipt_handoff import publish_declines, publish_receipts
from sose.examples.p2p.requisition import REQUISITION_TYPE
from sose.examples.p2p.requisition_handoff import (
    publish_material_declines,
    publish_material_receipts,
)
from sose.examples.warehouse_management.definition import definition as management_definition
from sose.examples.warehouse_management.network_chart import REPLENISHMENT_TYPE
from sose.examples.warehouse_management.replenishment_handoff import publish_replenishments
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import of_type

T0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
STOCK = [{"warehouse": "a", "sku": "tee", "opening": 0, "reorder_point": 0, "reorder_quantity": 5},
         {"warehouse": "a", "sku": "mug", "opening": 0, "reorder_point": 0, "reorder_quantity": 4}]
NETWORK = {"warehouses": [{"name": "a", "country": "BR"}], "routes": [], "stock": STOCK,
           "adjustment_probability": 0.0, "purchasing": "p2p"}
TEE = {"supplier": "s1", "sku": "tee", "unit_price_minor": 105, "currency": "BRL", "lead_time": "PT2H30M"}
POPULATION = {"suppliers": [{"supplier": "s1", "name": "One"}, {"supplier": "s2", "name": "Two"}],
              "contracts": [TEE, {**TEE, "supplier": "s2", "unit_price_minor": 99},
                            {**TEE, "sku": "mug"}, {**TEE, "sku": "steel", "unit_price_minor": 1200},
                            {**TEE, "sku": "steel", "supplier": "s2", "unit_price_minor": 1150}]}
TRIGGERS = 10


def _backend(at):
    return SimPyBackend(origin=at)


def _run(*, warehouse: bool, plant: bool):
    store = MemoryPersistence()
    procurement = SimulationJob(job_id="p2p", definition=p2p_definition, persistence=store, backend_factory=_backend)
    config = {"start_at": T0.isoformat(), "population": POPULATION}
    if plant:
        config["material_intake"] = {"sources": ["manufacturing"], "materials": {"steel-lot-a": "steel"}}
    procurement.initialize(config)
    network = SimulationJob(job_id="wm", definition=management_definition, persistence=store,
                            backend_factory=_backend)
    factory = SimulationJob(job_id="plant", definition=manufacturing_definition, persistence=store,
                            backend_factory=_backend)
    if warehouse:
        network.initialize({"network": NETWORK})
    if plant:
        factory.initialize({"start_at": T0.isoformat(), "purchasing": "p2p", "auto_seed_material": False})
    for index in range(TRIGGERS):
        if plant:
            factory.run_trigger(trigger_id=f"t{index}:plant")
            publish_material_requests(store, owner_id="plant", until=factory.state().logical_time)
        if warehouse:
            publish_replenishments(store, owner_id="wm", until=network.state().logical_time)
        procurement.run_trigger(trigger_id=f"t{index}:p2p")
        until = procurement.state().logical_time
        if plant:
            for publish in (publish_material_receipts, publish_material_declines):
                publish(store, owner_id="p2p", until=until, destination="manufacturing")
        if warehouse:
            for publish in (publish_receipts, publish_declines):
                publish(store, owner_id="p2p", until=until)
            network.run_trigger(trigger_id=f"t{index}")
    return store


def _facts(store, entity_type):
    return [(e.id, e.state, e.attributes) for e in of_type(store, entity_type)]


def test_one_p2p_job_buys_the_warehouse_and_the_plant_each_as_alone():
    both = _run(warehouse=True, plant=True)
    warehouse_only = _run(warehouse=True, plant=False)
    plant_only = _run(warehouse=False, plant=True)
    assert of_type(both, PURCHASE_TYPE) and of_type(both, REQUISITION_TYPE)
    assert _facts(both, PURCHASE_TYPE) == _facts(warehouse_only, PURCHASE_TYPE)
    assert _facts(both, REPLENISHMENT_TYPE) == _facts(warehouse_only, REPLENISHMENT_TYPE)
    assert _facts(both, REQUISITION_TYPE) == _facts(plant_only, REQUISITION_TYPE)
    assert _facts(both, "production_order") == _facts(plant_only, "production_order")
    # Each outcome went back to its own requester, and was consumed there.
    assert {r.state for r in of_type(both, REPLENISHMENT_TYPE)} == {"received"}
    (order,) = of_type(both, "production_order")
    assert order.state != "waiting_material" and order.attributes["material_outcome"] == "received"
    with both.transaction() as uow:
        routes = {(d.contract_name, d.destination_domain) for d in uow.boundary_deliveries()}
    assert routes == {("warehouse_management.replenishment_ordered", "p2p"), ("p2p.goods_received", "warehouse_management"),
                      ("p2p.material_requested", "p2p"), ("p2p.material_received", "manufacturing")}
    assert datetime.fromisoformat(order.attributes["material_settled_at"]) > T0 + timedelta(hours=1)
