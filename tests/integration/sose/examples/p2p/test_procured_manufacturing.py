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
from sose.examples.manufacturing import material_intake
from sose.examples.manufacturing.material_request_handoff import (
    SOURCE,
    SOURCE_DOMAIN,
    publish_material_requests,
)
from sose.examples.organization_run import load_entities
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
from tests.support.organization_run import declared_check
from tests.support.storefront import data, of_type, transitions

# The exports are checked by the contracts and domains the organization declares (#1078).
check_references = declared_check("industrial_manufacturer")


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
    (request,) = _messages(store, CONTRACT_NAME)
    assert request.message_id == material_request_message_id(SOURCE_DOMAIN, "manufacturing", order.id)
    assert (request.source_domain, request.destination_domain, request.contract_version) == (
        "manufacturing", "p2p", 1)
    assert request.causation_kind == "event"
    (requisition,) = of_type(store, REQUISITION_TYPE)
    values = requisition.attributes
    assert requisition.id == requisition_id("p2p", SOURCE_DOMAIN, "manufacturing", order.id)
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


def test_the_receipt_stocks_the_lot_and_releases_the_waiting_order_to_completion(plant):
    store, _jobs = plant
    (order,) = of_type(store, "production_order")
    (requisition,) = of_type(store, REQUISITION_TYPE)
    (receipt,) = _messages(store, RECEIVED_CONTRACT_NAME)
    assert order.state == "completed"
    values = order.attributes
    assert (values["material_requisition_id"], values["material_outcome"], values["material_retry_at"]) == (
        requisition.id, "received", None)
    # Published after P2P's tick that received it, consumed at the plant's next tick and
    # released at that same tick.
    settled = datetime.fromisoformat(values["material_settled_at"])
    assert receipt.produced_at < settled <= receipt.produced_at + timedelta(hours=2)
    history = transitions(store, order.id)
    triggers = [trigger for trigger, _ in history]
    assert triggers[triggers.index("wait_for_material") + 1] == "material_ready"
    assert dict(history)["material_ready"] == settled
    assert triggers.count("wait_for_material") == 1


def test_the_export_references_resolve(plant, tmp_path):
    _store, jobs = plant
    partitions = [export_job(job, tmp_path / job.job_id).path for job in jobs.jobs]
    rows = load_entities(partitions)
    assert rows[REQUISITION_TYPE]
    report = check_references(rows)
    assert report["dangling"] == 0
    assert report["rules"]["p2p_requisition.demand_id"]["checked"] == 1
    assert report["rules"]["p2p_requisition.contract_id"]["checked"] == 1
    assert report["rules"]["production_order.material_requisition_id"]["checked"] == 1
    assert report["rules"]["production_order material outcome is its requisition's"]["checked"] == 1
    assert report["rules"]["production_order left waiting with its receipt"]["checked"] == 1


def test_a_release_without_its_receipt_is_a_dangling_reference(plant, tmp_path):
    _store, jobs = plant
    rows = load_entities([export_job(job, tmp_path / job.job_id).path for job in jobs.jobs])
    rows["production_order"] = [{**row, "material_requisition_id": None, "material_outcome": None}
                                for row in rows["production_order"]]
    report = check_references(rows, strict=False)
    assert report["rules"]["production_order left waiting with its receipt"]["dangling"] == [
        rows["production_order"][0]["entity_id"]]


def test_a_demand_without_a_contract_in_force_is_declined_back_to_the_requester():
    store = MemoryPersistence()
    later = datetime.fromisoformat("2026-03-01T00:00:00+00:00")
    population = {**plant_run.POPULATION, "contracts": [
        {**plant_run.POPULATION["contracts"][0], "valid_from": later.isoformat()}]}
    plant_run.run(store, population=population, triggers=4)
    (requisition,) = of_type(store, REQUISITION_TYPE)
    (order,) = of_type(store, "production_order")
    # The decline cancels the waiting order; the P2P retry time stays on it.
    assert order.state == "cancelled"
    assert (order.attributes["material_outcome"], order.attributes["material_retry_at"],
            order.attributes["material_requisition_id"]) == ("declined", later.isoformat(), requisition.id)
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


def _interrupt(monkeypatch, module, mode):
    """Fail ``module``'s first consumption right after it commits: before its announcements
    (``announce``) or before the rest of the tick (``tick``)."""
    original = module.consume_delivery

    def interrupted(persistence, engine, *args, **kwargs):
        def crash(item):
            raise RuntimeError("crash after the consumption committed")

        if mode == "announce":
            engine.dispatch_scheduled = crash
        consumed = original(persistence, engine, *args, **kwargs)
        if mode == "tick":
            raise RuntimeError("crash after the consumption committed")
        return consumed

    monkeypatch.setattr(module, "consume_delivery", interrupted)


def _due(store, domain, now):
    with store.transaction() as uow:
        return any(d.destination_domain == domain and d.status.name != "CONSUMED"
                   and uow.get_boundary_message(d.message_id).produced_at <= now
                   for d in uow.boundary_deliveries())


def _step(store, job, trigger_id, domain, crash, monkeypatch):
    """Run ``job``'s trigger; with ``crash`` = (module, mode, crashed list), crash its first consumption once."""
    if crash is not None and not crash[2] and _due(store, domain, job.state().logical_time + timedelta(hours=1)):
        crash[2].append(trigger_id)
        _interrupt(monkeypatch, crash[0], crash[1])
        with pytest.raises(RuntimeError, match="crash after the consumption"):
            job.run_trigger(trigger_id=trigger_id)
        monkeypatch.undo()
        job.run_trigger(trigger_id=trigger_id, recover=True)
    else:
        job.run_trigger(trigger_id=trigger_id)


def _crash_run(root, monkeypatch, crash, *, population=plant_run.POPULATION):
    """The plant run; ``crash`` is None or (job, module, mode) for the consumption that crashes."""
    store = MemoryPersistence()
    plant = plant_run.initialize(store, population=population)
    crashes = {"manufacturing": None, "p2p": None}
    if crash is not None:
        crashes[crash[0]] = (crash[1], crash[2], [])
    for index in range(plant_run.TRIGGERS):
        _step(store, plant.manufacturing, f"t{index}", "manufacturing", crashes["manufacturing"], monkeypatch)
        publish_material_requests(store, owner_id="manufacturing", until=plant.manufacturing.state().logical_time)
        _step(store, plant.p2p, f"t{index}:p2p", "p2p", crashes["p2p"], monkeypatch)
        for publish in (publish_material_receipts, publish_material_declines):
            publish(store, owner_id="p2p", until=plant.p2p.state().logical_time, destination="manufacturing")
    if crash is not None:
        assert crashes[crash[0]][2], "the run never crashed"
    rows = load_entities([export_job(job, root / job.job_id).path for job in plant.jobs])
    return store, rows


DECLINING = {**plant_run.POPULATION, "contracts": [
    {**plant_run.POPULATION["contracts"][0], "valid_from": "2026-03-01T00:00:00+00:00"}]}


@pytest.mark.parametrize("crash, population", [
    (("p2p", requisition_tick, "announce"), plant_run.POPULATION),
    (("manufacturing", material_intake, "tick"), plant_run.POPULATION),
    (("manufacturing", material_intake, "announce"), DECLINING),
], ids=["purchase", "receipt-before-stocking", "decline-before-cancel"])
def test_a_crash_after_a_consumption_leaves_the_history_of_an_uncrashed_run(monkeypatch, tmp_path, crash,
                                                                             population):
    """Follow-up work of a consumption is durable (scheduled work, or the recorded receipt the
    tick stocks from): the recovered tick does it at the same instant as the uncrashed run."""
    clean, clean_rows = _crash_run(tmp_path / "clean", monkeypatch, None, population=population)
    (order,) = of_type(clean, "production_order")
    assert order.state == ("completed" if population is plant_run.POPULATION else "cancelled")
    crashed, crashed_rows = _crash_run(tmp_path / "crashed", monkeypatch, crash, population=population)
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


def test_a_sqlite_run_that_declines_restarts_to_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    plant_run.run(continuous, population=DECLINING, triggers=4)
    path = tmp_path / "declined.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = plant_run.run(SQLiteIncrementalPersistence(path), restart_with=reopen, population=DECLINING,
                            triggers=4).persistence
    try:
        assert [o.state for o in of_type(durable, "production_order")] == ["cancelled"]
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


def test_two_jobs_of_one_domain_with_the_same_demand_id_are_two_demands_two_requisitions():
    """Regression (ADR-0017): identities are owner-qualified, so plant-b's demand is not
    dropped as a duplicate of plant-a's, and each outcome is routed to its own job."""
    from sose.domain.entity import Entity
    from sose.examples.fulfillment_network import _simpy
    from sose.examples.p2p.definition import definition as p2p_definition
    from sose.examples.p2p.material_request import MaterialDemandSource, publish_material_requests
    from sose.examples.p2p.requisition import requisition_id as owned_requisition_id
    from sose.jobs.runner import SimulationJob

    store = MemoryPersistence()
    start = datetime.fromisoformat("2026-02-01T08:00:00+00:00")
    procurement = SimulationJob(job_id="p2p", definition=p2p_definition, persistence=store, backend_factory=_simpy)
    procurement.initialize({"start_at": start.isoformat(), "population": plant_run.POPULATION,
                            "material_intake": {"sources": ["plant"], "materials": {plant_run.MATERIAL: "steel"}}})
    with store.transaction() as uow:
        uow.save_entity(Entity(id="po-1", entity_type="plant_order", state="waiting"))
        for owner, quantity in (("plant-a", 5), ("plant-b", 9)):
            uow.append_event(DomainEvent(
                event_id=f"{owner}-wait", name="entity.state_transition", entity_type="plant_order", entity_id="po-1",
                occurred_at=start, payload={"trigger": "wait", "quantity": quantity}, correlation_id=owner,
                owner_id=owner))
    source = MaterialDemandSource(domain="plant", entity_type="plant_order", trigger="wait",
                                  demand=lambda uow, entity, event: MaterialDemand(
                                      material=plant_run.MATERIAL, quantity=event.payload["quantity"]))
    published = [message for owner in ("plant-a", "plant-b")
                 for message in publish_material_requests(store, source, owner_id=owner, until=start)]
    assert len({m.message_id for m in published}) == 2
    assert [m.payload()["quantity"] for m in published] == [5, 9]
    procurement.run_trigger(trigger_id="t0")
    requisitions = {r.attributes["requester_owner"]: r for r in of_type(store, REQUISITION_TYPE)}
    assert {owner: r.attributes["quantity"] for owner, r in requisitions.items()} == {"plant-a": 5, "plant-b": 9}
    for owner, requisition in requisitions.items():
        assert requisition.id == owned_requisition_id("p2p", "plant", owner, "po-1")
    for _ in range(6):
        procurement.run_trigger(trigger_id=f"t{_ + 1}")
    receipts = publish_material_receipts(store, owner_id="p2p", until=procurement.state().logical_time,
                                         destination="plant")
    assert sorted((m.payload()["requester_owner"], m.payload()["quantity"]) for m in receipts) == [
        ("plant-a", 5), ("plant-b", 9)]
