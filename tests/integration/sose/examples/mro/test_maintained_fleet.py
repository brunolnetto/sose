"""#1077: an asset owner asks MRO for maintenance; here an aircraft rotation.

Two real jobs on one persistence: an Aviation job whose failed inspections ground
the aircraft, with ``maintenance_provider``, and an MRO job with
``maintenance_intake``. The request crosses as ``mro.maintenance_requested`` v1 and
the completion comes back as ``mro.maintenance_completed`` v1, which returns the
aircraft to service.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from sose.composition.boundary import BoundaryService
from sose.core.events import DomainEvent
from sose.examples.aviation import maintenance_handoff as aviation_intake
from sose.examples.aviation.maintenance_handoff import publish_maintenance_requests
from sose.examples.mro import maintenance_intake as mro_intake
from sose.examples.mro.maintenance_handoff import CONTRACT_NAME as COMPLETED
from sose.examples.mro.maintenance_handoff import (
    completion_message_id,
    pending_completions,
    publish_completions,
)
from sose.examples.mro.maintenance_intake import ORDER_TYPE, maintenance_order_id
from sose.examples.mro.maintenance_request import (
    CONTRACT_NAME as REQUESTED,
)
from sose.examples.mro.maintenance_request import (
    MaintenanceRequest,
    maintenance_request_message,
    maintenance_request_message_id,
    pending_maintenance_requests,
)
from sose.examples.organization_run import load_entities
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support import maintained_fleet as fleet_run
from tests.support.organization_run import declared_check
from tests.support.storefront import data, of_type, transitions

# The exports are checked by the contracts and domains the organization declares (#1078).
check_references = declared_check("airport_ecosystem")

REPAIR = timedelta(hours=7, minutes=30)


@pytest.fixture(scope="module")
def fleet():
    store = MemoryPersistence()
    return store, fleet_run.run(store)


def _messages(store, contract_name):
    with store.transaction() as uow:
        return sorted((uow.get_boundary_message(d.message_id) for d in uow.boundary_deliveries()
                       if d.contract_name == contract_name), key=lambda m: m.produced_at)


def test_each_failed_inspection_opens_one_work_order_that_completes_after_its_repair_time(fleet):
    store, _ = fleet
    inspections = [i for i in of_type(store, "aviation_inspection") if i.state == "failed"]
    assert len(inspections) == 2
    requests = _messages(store, REQUESTED)
    assert sorted(m.message_id for m in requests) == sorted(
        maintenance_request_message_id("aviation", "aviation", i.id) for i in inspections)
    (aircraft,) = of_type(store, "aviation_aircraft")
    orders = sorted(of_type(store, ORDER_TYPE), key=lambda o: o.attributes["opened_at"])
    assert [o.state for o in orders] == ["completed", "completed"]
    for order, request in zip(orders, requests, strict=True):
        values = order.attributes
        assert order.id == maintenance_order_id("mro", "aviation", "aviation", values["request_id"])
        assert (values["requester_domain"], values["request_type"], values["asset_id"], values["asset_type"]) == (
            "aviation", "aviation_inspection", aircraft.id, "aviation_aircraft")
        assert (values["kind"], values["reason"], values["message_id"]) == ("failure", "failed_inspection",
                                                                             request.message_id)
        assert datetime.fromisoformat(values["due_at"]) == datetime.fromisoformat(values["opened_at"]) + REPAIR
        assert datetime.fromisoformat(values["opened_at"]) >= request.produced_at


def test_the_completion_returns_the_aircraft_to_service_in_causal_order(fleet):
    store, _ = fleet
    (aircraft,) = of_type(store, "aviation_aircraft")
    completions = _messages(store, COMPLETED)
    orders = {o.id: o for o in of_type(store, ORDER_TYPE)}
    assert [m.message_id for m in completions] == [
        completion_message_id(m.payload()["maintenance_order_id"], destination="aviation") for m in completions]
    history = transitions(store, aircraft.id)
    triggers = [trigger for trigger, _ in history]
    assert triggers.count("mark_aog") == 2 and triggers.count("finish_maintenance") == 2
    # No in-house work order: MRO replaces the local owner, it does not mirror it.
    assert of_type(store, "aviation_maintenance_work_order") == []
    grounded = [at for trigger, at in history if trigger == "mark_aog"]
    returned = [at for trigger, at in history if trigger == "start_maintenance"]
    for completion, aog, back in zip(completions, grounded, returned, strict=True):
        order = orders[completion.payload()["maintenance_order_id"]]
        assert completion.payload()["completed_at"] == order.attributes["due_at"]
        # Grounded, then requested and opened, completed, and only then back in service.
        assert aog <= datetime.fromisoformat(order.attributes["opened_at"]) < completion.produced_at <= back
    assert [f.state for f in of_type(store, "aviation_flight")] == ["released", "released"]


def test_publishing_again_is_a_no_op(fleet):
    store, jobs = fleet
    assert publish_maintenance_requests(store, owner_id="aviation", until=jobs.aviation.state().logical_time) == ()
    until = jobs.mro.state().logical_time
    assert publish_completions(store, owner_id="mro", until=until, destination="aviation") == ()
    assert pending_completions(store, owner_id="mro", until=until, destination="aviation") == ()
    assert pending_maintenance_requests(store, aviation_intake.SOURCE, owner_id="aviation", until=until) == ()
    # A completion for another asset owner is never built from aviation's work orders.
    assert publish_completions(store, owner_id="mro", until=until, destination="transit") == ()


def test_the_export_references_resolve(fleet, tmp_path):
    _store, jobs = fleet
    rows = load_entities([export_job(job, tmp_path / job.job_id).path for job in jobs.jobs])
    report = check_references(rows)
    assert report["dangling"] == 0
    assert report["rules"]["mro_maintenance_order.request_id"]["checked"] == 2
    assert report["rules"]["mro_maintenance_order.asset_id"]["checked"] == 2


def test_a_scheduled_request_uses_its_own_repair_time_and_an_unknown_kind_is_refused():
    store = MemoryPersistence()
    jobs = fleet_run.initialize(store)
    jobs.mro.run_trigger(trigger_id="t0:mro")
    now = jobs.mro.state().logical_time
    event = DomainEvent(event_id="transit-evt", name="entity.state_transition", entity_type="transit_vehicle",
                        entity_id="bus-1", occurred_at=now, correlation_id="transit", owner_id="transit")
    with store.transaction() as uow:
        uow.append_event(event)
    request = MaintenanceRequest(asset_id="bus-1", asset_type="transit_vehicle", kind="scheduled", reason="due")
    BoundaryService(store).publish(maintenance_request_message("aviation", "transit_vehicle", "plan-1", request,
                                                               event))
    jobs.mro.run_trigger(trigger_id="t1:mro")
    order = store.entity(ORDER_TYPE, maintenance_order_id("mro", "aviation", "transit", "plan-1"))
    assert order.state == "opened" and order.attributes["kind"] == "scheduled"
    assert datetime.fromisoformat(order.attributes["due_at"]) - datetime.fromisoformat(
        order.attributes["opened_at"]) == timedelta(hours=4)
    with pytest.raises(ValueError, match="one of"):
        MaintenanceRequest(asset_id="bus-1", asset_type="transit_vehicle", kind="whim", reason="due")


def test_a_completion_that_answers_no_failed_inspection_is_refused():
    from sose.composition.model import BoundaryMessage

    store = MemoryPersistence()
    jobs = fleet_run.initialize(store)
    jobs.aviation.run_trigger(trigger_id="t0")
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name=COMPLETED, contract_version=1, source_domain="mro", source_identity="forged",
        destination_domain="aviation", occurrence_key="complete", correlation_id="forged", causation_id=None,
        produced_at=jobs.aviation.state().logical_time,
        payload={"maintenance_order_id": "forged", "requester_owner": "aviation", "request_id": "nope", "asset_id": "nope",
                 "asset_type": "aviation_aircraft", "kind": "failure", "completed_at": "x"}))
    with pytest.raises(ValueError, match="not a failed inspection"):
        jobs.aviation.run_trigger(trigger_id="t1")


def _interrupt(monkeypatch, module):
    """Fail the first consumption of ``module`` right after it commits, before its announcements."""
    original = module.consume_delivery

    def interrupted(persistence, engine, *args, **kwargs):
        def crash(item):
            raise RuntimeError("crash after the consumption committed")

        engine.dispatch_scheduled = crash
        return original(persistence, engine, *args, **kwargs)

    monkeypatch.setattr(module, "consume_delivery", interrupted)


def _has_delivery(store, contract_name, destination, now):
    with store.transaction() as uow:
        return any(d.contract_name == contract_name and d.destination_domain == destination
                   and d.status.name != "CONSUMED" and uow.get_boundary_message(d.message_id).produced_at <= now
                   for d in uow.boundary_deliveries())


def _step(store, job, trigger_id, module, contract_name, domain, monkeypatch, crashed):
    """Run ``job``'s trigger, crashing its first consumption once when ``crashed`` is still empty."""
    due = _has_delivery(store, contract_name, domain, job.state().logical_time + timedelta(hours=1))
    if crashed is not None and not crashed and due:
        crashed.append(trigger_id)
        _interrupt(monkeypatch, module)
        with pytest.raises(RuntimeError, match="crash after the consumption"):
            job.run_trigger(trigger_id=trigger_id)
        monkeypatch.undo()
        job.run_trigger(trigger_id=trigger_id, recover=True)
    else:
        job.run_trigger(trigger_id=trigger_id)


def _crash_run(root, monkeypatch, crash):
    """The fleet run; ``crash`` names the job whose first consumption crashes, or None."""
    store = MemoryPersistence()
    jobs = fleet_run.initialize(store)
    crashed = {"aviation": None, "mro": None}
    if crash is not None:
        crashed[crash] = []
    for index in range(fleet_run.TRIGGERS):
        _step(store, jobs.aviation, f"t{index}", aviation_intake, COMPLETED, "aviation", monkeypatch,
              crashed["aviation"])
        publish_maintenance_requests(store, owner_id="aviation", until=jobs.aviation.state().logical_time)
        _step(store, jobs.mro, f"t{index}:mro", mro_intake, REQUESTED, "mro", monkeypatch, crashed["mro"])
        publish_completions(store, owner_id="mro", until=jobs.mro.state().logical_time, destination="aviation")
    if crash is not None:
        assert crashed[crash], "the run never crashed"
    return store, load_entities([export_job(job, root / job.job_id).path for job in jobs.jobs])


@pytest.mark.parametrize("crash", ["mro", "aviation"], ids=["open", "return-to-service"])
def test_a_crash_after_a_consumption_leaves_the_history_of_an_uncrashed_run(monkeypatch, tmp_path, crash):
    clean, clean_rows = _crash_run(tmp_path / "clean", monkeypatch, None)
    crashed, crashed_rows = _crash_run(tmp_path / "crashed", monkeypatch, crash)
    assert [o.state for o in of_type(clean, ORDER_TYPE)] == ["completed", "completed"]
    assert data(crashed) == data(clean)
    assert crashed_rows == clean_rows


def test_a_restarted_sqlite_run_equals_a_continuous_run(fleet, tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous, _ = fleet
    path = tmp_path / "fleet.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = fleet_run.run(SQLiteIncrementalPersistence(path), restart_with=reopen).persistence
    try:
        assert of_type(durable, ORDER_TYPE)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()
