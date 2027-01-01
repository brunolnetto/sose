"""#1077: any domain requests material from P2P; here a manufacturing plant.

Two real jobs on one persistence: a Manufacturing job whose production order waits
for raw material, and a P2P job with a supplier population and ``material_intake``.
The demand crosses as ``p2p.material_requested`` v1 and the receipt comes back as
``p2p.material_received`` v1.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from sose.composition.boundary import BoundaryService
from sose.core.events import DomainEvent
from sose.examples.commerce_run.references import check_references, load_entities
from sose.examples.manufacturing.material_request_handoff import (
    SOURCE,
    SOURCE_DOMAIN,
    publish_material_requests,
)
from sose.examples.p2p import requisition as requisition_tick
from sose.examples.p2p.material_request import (
    CONTRACT_NAME,
    MaterialDemand,
    material_request_message,
    material_request_message_id,
    pending_material_requests,
)
from sose.examples.p2p.requisition import REQUISITION_TYPE, requisition_id
from sose.examples.p2p.requisition_handoff import (
    DECLINED_CONTRACT_NAME,
    RECEIVED_CONTRACT_NAME,
    pending_material_receipts,
    publish_material_declines,
    publish_material_receipts,
)
from sose.examples.procured_manufacturing import ProcuredManufacturing
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support import procured_manufacturing as plant_run
from tests.support.storefront import data, of_type


@pytest.fixture(scope="module")
def plant():
    store = MemoryPersistence()
    return store, plant_run.run(store)


def _messages(store, contract_name):
    with store.transaction() as uow:
        return [uow.get_boundary_message(d.message_id) for d in uow.boundary_deliveries()
                if d.contract_name == contract_name]


def test_the_waiting_order_is_requested_once_and_bought_under_a_contract(plant):
    store, _jobs = plant
    (order,) = of_type(store, "production_order")
    assert order.state == "waiting_material"
    (request,) = _messages(store, CONTRACT_NAME)
    assert request.message_id == material_request_message_id(SOURCE_DOMAIN, order.id)
    assert (request.source_domain, request.destination_domain, request.contract_version) == (
        "manufacturing", "p2p", 1)
    assert request.causation_kind == "event"
    (requisition,) = of_type(store, REQUISITION_TYPE)
    values = requisition.attributes
    assert requisition.id == requisition_id(SOURCE_DOMAIN, order.id)
    assert requisition.state == "received"
    assert (values["demand_id"], values["demand_type"], values["requester_domain"]) == (
        order.id, "production_order", "manufacturing")
    assert (values["material"], values["sku"], values["quantity"]) == (plant_run.MATERIAL, "steel", 10)
    assert values["supplier"] in {"forge", "mill"}
    assert values["amount_minor"] == values["unit_price_minor"] * 10 and isinstance(values["amount_minor"], int)
    assert values["message_id"] == request.message_id
    # Causal order: requested when the order waited, bought at that same tick, received after.
    waited = next(e for e in store.events() if e.entity_id == order.id and e.payload.get("trigger") == "wait_for_material")
    assert datetime.fromisoformat(values["requested_at"]) == waited.occurred_at
    assert datetime.fromisoformat(values["ordered_at"]) >= waited.occurred_at
    assert datetime.fromisoformat(values["due_at"]) > datetime.fromisoformat(values["ordered_at"])


def test_the_receipt_flows_back_to_the_requester_and_publishing_again_is_a_no_op(plant):
    store, jobs = plant
    (receipt,) = _messages(store, RECEIVED_CONTRACT_NAME)
    (requisition,) = of_type(store, REQUISITION_TYPE)
    assert (receipt.source_domain, receipt.destination_domain) == ("p2p", "manufacturing")
    payload = receipt.payload()
    assert (payload["requisition_id"], payload["demand_id"]) == (requisition.id, requisition.attributes["demand_id"])
    assert payload["received_at"] == requisition.attributes["due_at"]
    assert _messages(store, DECLINED_CONTRACT_NAME) == []
    until = jobs.p2p.state().logical_time
    assert publish_material_requests(store, owner_id="manufacturing", until=until) == ()
    assert pending_material_requests(store, SOURCE, owner_id="manufacturing", until=until) == ()
    assert pending_material_receipts(store, owner_id="p2p", until=until, destination="manufacturing") == ()
    assert publish_material_receipts(store, owner_id="p2p", until=until, destination="manufacturing") == ()
    # A receipt for another requester is never built from this one's requisitions.
    assert publish_material_receipts(store, owner_id="p2p", until=until, destination="construction") == ()


def test_the_export_references_resolve(plant, tmp_path):
    _store, jobs = plant
    partitions = [export_job(job, tmp_path / job.job_id).path for job in jobs.jobs]
    rows = load_entities(partitions)
    assert rows[REQUISITION_TYPE]
    report = check_references(rows)
    assert report["dangling"] == 0
    assert report["rules"]["p2p_requisition.demand_id"]["checked"] == 1
    assert report["rules"]["p2p_requisition.contract_id"]["checked"] == 1


def test_a_demand_without_a_contract_in_force_is_declined_back_to_the_requester():
    store = MemoryPersistence()
    later = datetime.fromisoformat("2026-03-01T00:00:00+00:00")
    population = {**plant_run.POPULATION, "contracts": [
        {**plant_run.POPULATION["contracts"][0], "valid_from": later.isoformat()}]}
    plant_run.run(store, population=population, triggers=4)
    (requisition,) = of_type(store, REQUISITION_TYPE)
    assert requisition.state == "unsourced"
    assert requisition.attributes["retry_at"] == later.isoformat()
    assert requisition.attributes["supplier"] is None and requisition.attributes["amount_minor"] is None
    (decline,) = _messages(store, DECLINED_CONTRACT_NAME)
    assert decline.destination_domain == "manufacturing"
    assert decline.payload()["retry_at"] == later.isoformat()


def test_demands_of_two_sources_are_taken_in_production_order():
    """Causal order across requesters: the earlier demand comes first, whatever its source."""
    store = MemoryPersistence()
    service = BoundaryService(store)
    start = datetime.fromisoformat("2026-02-01T08:00:00+00:00")
    for source, minutes in (("construction", 30), ("hospitals", 20)):
        event = DomainEvent(event_id=f"{source}-evt", name="entity.state_transition", entity_type="demand",
                            entity_id=f"{source}-1", occurred_at=start + timedelta(minutes=minutes),
                            correlation_id=source, owner_id=source)
        with store.transaction() as uow:
            uow.append_event(event)
        service.publish(material_request_message(source, "demand", f"{source}-1",
                                                 MaterialDemand(material=plant_run.MATERIAL, quantity=2), event))
    deliveries = requisition_tick.due_deliveries_from(
        store, start + timedelta(hours=1), domain="p2p", contract=requisition_tick.CONTRACT,
        sources=("construction", "hospitals"))
    with store.transaction() as uow:
        sources = [uow.get_boundary_message(d.message_id).source_domain for _, d in deliveries]
    assert sources == ["hospitals", "construction"]
    assert requisition_tick.due_deliveries_from(store, start, domain="p2p", contract=requisition_tick.CONTRACT,
                                                sources=("construction", "hospitals")) == []


def _interrupt_consumption(monkeypatch):
    """Fail the first consumption right after it commits, before its announcement."""
    original = requisition_tick.consume_delivery

    def interrupted(persistence, engine, *args, **kwargs):
        def crash(item):
            raise RuntimeError("crash after the consumption committed")

        engine.dispatch_scheduled = crash
        return original(persistence, engine, *args, **kwargs)

    monkeypatch.setattr(requisition_tick, "consume_delivery", interrupted)


def _crash_run(root, monkeypatch, crash_at):
    store = MemoryPersistence()
    plant = plant_run.initialize(store)
    for index in range(plant_run.TRIGGERS):
        plant.manufacturing.run_trigger(trigger_id=f"t{index}")
        publish_material_requests(store, owner_id="manufacturing", until=plant.manufacturing.state().logical_time)
        if index == crash_at:
            _interrupt_consumption(monkeypatch)
            with pytest.raises(RuntimeError, match="crash after the consumption"):
                plant.p2p.run_trigger(trigger_id=f"t{index}:p2p")
            monkeypatch.undo()
            plant.p2p.run_trigger(trigger_id=f"t{index}:p2p", recover=True)
        else:
            plant.p2p.run_trigger(trigger_id=f"t{index}:p2p")
        for publish in (publish_material_receipts, publish_material_declines):
            publish(store, owner_id="p2p", until=plant.p2p.state().logical_time, destination="manufacturing")
    rows = load_entities([export_job(job, root / job.job_id).path for job in plant.jobs])
    return store, rows


def test_a_crash_after_the_consumption_leaves_the_history_of_an_uncrashed_run(monkeypatch, tmp_path):
    """The announcement is durable work scheduled with the consumption: the recovered tick
    fires it at the same instant as the uncrashed run."""
    clean, clean_rows = _crash_run(tmp_path / "clean", monkeypatch, None)
    (requisition,) = of_type(clean, REQUISITION_TYPE)
    assert requisition.state == "received"
    start = datetime.fromisoformat("2026-02-01T08:00:00+00:00")
    bought_at = int((datetime.fromisoformat(requisition.attributes["ordered_at"]) - start) / timedelta(hours=1)) - 1
    crashed, crashed_rows = _crash_run(tmp_path / "crashed", monkeypatch, bought_at)
    assert data(crashed) == data(clean)
    assert crashed_rows == clean_rows


def test_a_restarted_sqlite_run_equals_a_continuous_run(plant, tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous, _ = plant
    path = tmp_path / "plant.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable_plant = plant_run.run(SQLiteIncrementalPersistence(path), restart_with=reopen)
    durable = durable_plant.persistence
    try:
        assert of_type(durable, REQUISITION_TYPE)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()


def test_the_plant_refuses_to_stock_its_own_material():
    with pytest.raises(ValueError, match="manufacturing_config.auto_seed_material"):
        ProcuredManufacturing(MemoryPersistence()).initialize(manufacturing_config={"auto_seed_material": True})


def test_a_demand_claimed_by_another_owner_is_left_alone():
    store = MemoryPersistence()
    plant = plant_run.initialize(store)
    for index in range(2):
        plant.manufacturing.run_trigger(trigger_id=f"t{index}")
    (message,) = publish_material_requests(store, owner_id="manufacturing",
                                           until=plant.manufacturing.state().logical_time)
    assert BoundaryService(store).claim_next(
        owner_id="someone-else", now=message.produced_at, lease_duration=timedelta(days=1), destination_domain="p2p",
        accepted_contracts=frozenset({requisition_tick.CONTRACT}), message_id=message.message_id) is not None
    plant.p2p.run_trigger(trigger_id="t0:p2p")
    plant.p2p.run_trigger(trigger_id="t1:p2p")
    assert of_type(store, REQUISITION_TYPE) == []
