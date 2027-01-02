"""#1077: the configuration and contract refusals of the material and maintenance boundaries."""
from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from sose.examples.aviation.config import AviationConfig
from sose.examples.manufacturing.material_request_handoff import production_order_demand
from sose.examples.mro.config import MROConfig
from sose.examples.mro.maintenance_intake import MaintenanceIntake
from sose.examples.p2p.config import P2PConfig
from sose.examples.p2p.material_request import MaterialDemand
from sose.examples.p2p.requisition_config import MaterialIntake

INTAKE = {"sources": ["manufacturing"]}


def _backend(at):
    from sose.backends.simpy import SimPyBackend

    return SimPyBackend(origin=at)


def test_material_intake_needs_a_population_and_is_omitted_when_unset():
    with pytest.raises(ValidationError, match="material_intake needs population"):
        P2PConfig.model_validate({"material_intake": INTAKE})
    assert "material_intake" not in P2PConfig().model_dump()
    config = P2PConfig.model_validate({"population": {}, "material_intake": {**INTAKE, "materials": {"x-1": "x"}}})
    assert config.material_intake.sku("x-1") == "x" and config.material_intake.sku("y") == "y"


@pytest.mark.parametrize("intake, match", [
    ({"sources": []}, "at least 1"),
    ({"sources": ["a", "a"]}, "repeat"),
    ({"sources": ["Bad"]}, "names a domain"),
    ({"sources": ["a"], "materials": {"m": "Not-A-Sku"}}, "not a SKU"),
])
def test_material_intake_refuses_bad_sources_and_materials(intake, match):
    with pytest.raises(ValidationError, match=match):
        MaterialIntake.model_validate(intake)


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True])
def test_a_material_demand_asks_for_a_positive_whole_quantity(quantity):
    with pytest.raises(ValueError, match="positive whole quantity"):
        MaterialDemand(material="steel", quantity=quantity)
    with pytest.raises(ValueError, match="names its material"):
        MaterialDemand(material="", quantity=1)


def test_a_production_order_with_a_fractional_quantity_cannot_request_material():
    class Order:
        id = "po-1"
        attributes = {"quantity": 2.5}

    with pytest.raises(ValueError, match="whole units"):
        production_order_demand(None, Order(), None)
    Order.attributes = {"quantity": 3.0}
    assert production_order_demand(None, Order(), None) == MaterialDemand(material="steel-lot-a", quantity=3)


def test_maintenance_intake_replaces_the_reference_work_order_and_is_omitted_when_unset():
    assert "maintenance_intake" not in MROConfig().model_dump()
    config = MROConfig.model_validate({"maintenance_intake": {"sources": ["aviation"]}})
    assert config.maintenance_intake.repair_time("failure").total_seconds() == 8 * 3600
    with pytest.raises(ValidationError, match="maintenance_intake ignores quantity"):
        MROConfig.model_validate({"maintenance_intake": {"sources": ["aviation"]}, "quantity": 2.0})
    for intake, match in (({"sources": []}, "at least 1"), ({"sources": ["x", "x"]}, "repeat"),
                          ({"sources": ["X"]}, "names a domain"),
                          ({"sources": ["x"], "failure_repair_time": "PT0S"}, "greater than")):
        with pytest.raises(ValidationError, match=match):
            MaintenanceIntake.model_validate(intake)


def test_maintenance_intake_runs_without_a_workload():
    from sose.examples.mro.definition import definition
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    job = SimulationJob(job_id="mro", definition=definition, persistence=MemoryPersistence(),
                        backend_factory=_backend)
    with pytest.raises(ValueError, match="runs without a workload"):
        job.initialize({"maintenance_intake": {"sources": ["aviation"]}},
                       workload={"arrival": {"kind": "poisson", "rate": 1.0},
                                 "horizon": {"until": "PT2H", "max_cases": 1}})


def test_a_maintenance_provider_needs_a_failed_inspection_and_the_in_house_part_is_not_read():
    assert "maintenance_provider" not in AviationConfig().model_dump()
    with pytest.raises(ValidationError, match="maintenance_provider needs inspection_fail"):
        AviationConfig.model_validate({"maintenance_provider": "mro"})
    with pytest.raises(ValidationError, match="maintenance_provider ignores auto_seed_aog_part"):
        AviationConfig.model_validate({"maintenance_provider": "mro", "inspection_fail": True,
                                       "auto_seed_aog_part": False})
    assert AviationConfig.model_validate({"maintenance_provider": "mro", "inspection_fail": True}).model_dump()[
        "maintenance_provider"] == "mro"


def test_a_requisition_of_a_non_positive_quantity_is_refused():
    from sose.composition.boundary import BoundaryService
    from sose.composition.model import BoundaryMessage
    from sose.examples.p2p.definition import definition
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    job = SimulationJob(job_id="p2p", definition=definition, persistence=store, backend_factory=_backend)
    start = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
    job.initialize({"start_at": start.isoformat(), "population": {}, "material_intake": INTAKE})
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name="p2p.material_requested", contract_version=1, source_domain="manufacturing",
        source_identity="forged", destination_domain="p2p", occurrence_key="request", correlation_id="forged",
        causation_id=None, produced_at=start,
        payload={"demand_id": "forged", "demand_type": "production_order", "site": None, "material": "tee",
                 "quantity": 0, "requested_at": start.isoformat()}))
    with pytest.raises(ValueError, match="positive whole quantity"):
        job.run_trigger(trigger_id="t0")


def test_a_maintenance_request_of_an_unknown_kind_is_refused():
    from sose.composition.boundary import BoundaryService
    from sose.composition.model import BoundaryMessage
    from sose.examples.mro.definition import definition
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    job = SimulationJob(job_id="mro", definition=definition, persistence=store, backend_factory=_backend)
    start = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
    job.initialize({"start_at": start.isoformat(), "maintenance_intake": {"sources": ["transit"]}})
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name="mro.maintenance_requested", contract_version=1, source_domain="transit",
        source_identity="forged", destination_domain="mro", occurrence_key="request", correlation_id="forged",
        causation_id=None, produced_at=start,
        payload={"request_id": "r", "request_type": "t", "asset_id": "a", "asset_type": "v", "kind": "whim",
                 "reason": "x", "requested_at": start.isoformat()}))
    with pytest.raises(ValueError, match="not one of"):
        job.run_trigger(trigger_id="t0")


def test_purchasing_needs_the_plant_not_to_stock_its_own_material_and_runs_without_a_workload():
    from sose.examples.manufacturing.config import ManufacturingConfig
    from sose.examples.manufacturing.definition import definition
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    assert "purchasing" not in ManufacturingConfig().model_dump()
    with pytest.raises(ValidationError, match="purchasing needs auto_seed_material false"):
        ManufacturingConfig.model_validate({"purchasing": "p2p"})
    job = SimulationJob(job_id="plant", definition=definition, persistence=MemoryPersistence(),
                        backend_factory=_backend)
    with pytest.raises(ValueError, match="runs without a workload"):
        job.initialize({"purchasing": "p2p", "auto_seed_material": False},
                       workload={"arrival": {"kind": "poisson", "rate": 1.0},
                                 "horizon": {"until": "PT2H", "max_cases": 1}})


@pytest.mark.parametrize("change, match", [({"demand_id": "nope"}, "not a production order waiting"),
                                           ({"quantity": 3}, "reports 3 units")])
def test_a_material_outcome_that_does_not_answer_the_waiting_order_is_refused(change, match):
    from sose.composition.boundary import BoundaryService
    from sose.composition.model import BoundaryMessage
    from sose.examples.manufacturing.definition import definition
    from sose.jobs.runner import SimulationJob
    from sose.persistence.memory import MemoryPersistence

    store = MemoryPersistence()
    job = SimulationJob(job_id="plant", definition=definition, persistence=store, backend_factory=_backend)
    job.initialize({"purchasing": "p2p", "auto_seed_material": False})
    for index in range(2):
        job.run_trigger(trigger_id=f"t{index}")
    (order,) = [e for e in store.entities() if e.entity_type == "production_order"]
    assert order.state == "waiting_material"
    payload = {"requisition_id": "r", "requester_owner": "plant", "demand_id": order.id, "site": None,
               "material": "steel-lot-a",
               "sku": "steel", "quantity": 10, "supplier": "s", "received_at": "x", **change}
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name="p2p.material_received", contract_version=1, source_domain="p2p", source_identity="forged",
        destination_domain="manufacturing", occurrence_key="receive", correlation_id="forged", causation_id=None,
        produced_at=job.state().logical_time, payload=payload))
    with pytest.raises(ValueError, match=match):
        job.run_trigger(trigger_id="t2")


def test_request_and_work_order_identities_are_owner_qualified():
    from sose.examples.mro.maintenance_intake import maintenance_order_id
    from sose.examples.mro.maintenance_request import maintenance_request_message_id
    from sose.examples.p2p.material_request import material_request_message_id

    assert material_request_message_id("plant", "a", "po-1") != material_request_message_id("plant", "b", "po-1")
    assert maintenance_request_message_id("fleet", "a", "i-1") != maintenance_request_message_id("fleet", "b", "i-1")
    assert maintenance_order_id("mro", "fleet", "a", "i-1") != maintenance_order_id("mro", "fleet", "b", "i-1")
    assert maintenance_order_id("mro-1", "fleet", "a", "i-1") != maintenance_order_id("mro-2", "fleet", "a", "i-1")
