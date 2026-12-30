"""#1027: the warehouse network's configuration, ledger rules and boundary edges."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.backends.simpy import SimPyBackend
from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.examples.warehouse_fulfillment.config import WarehouseFulfillmentConfig
from sose.examples.warehouse_fulfillment.intake_config import StorefrontIntake
from sose.examples.warehouse_fulfillment.storefront_intake import origin_warehouse
from sose.examples.warehouse_management import network_counts as counting
from sose.examples.warehouse_management import network_stock as ledger
from sose.examples.warehouse_management.config import WarehouseManagementConfig
from sose.examples.warehouse_management.definition import definition
from sose.examples.warehouse_management.network_chart import (
    MOVEMENT_TYPE,
    PICK_TYPE,
    POSITION_TYPE,
    REPLENISHMENT_TYPE,
    TRANSFER_TYPE,
)
from sose.examples.warehouse_management.network_config import WarehouseNetwork
from sose.examples.warehouse_management.network_intake import (
    CONTRACT,
    DOMAIN,
    SOURCE_DOMAIN,
    due_deliveries,
    pick_shipment,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

H = timedelta(hours=1)
WAREHOUSES = [{"name": "a", "country": "BR", "substitute": "b"}, {"name": "b", "country": "BR"},
              {"name": "c", "country": "AR"}]
ROUTES = [{"origin": "a", "destination": "b", "hours": 3}, {"origin": "b", "destination": "a", "hours": 3}]
STOCK = [{"warehouse": "a", "sku": "tee", "opening": 2, "reorder_point": 0, "reorder_quantity": 5},
         {"warehouse": "b", "sku": "tee", "opening": 3, "reorder_point": 0, "reorder_quantity": 2,
          "replenish_from": "a"},
         {"warehouse": "c", "sku": "mug", "opening": 0, "reorder_point": 0, "reorder_quantity": 4}]
NETWORK = {"warehouses": WAREHOUSES, "routes": ROUTES, "stock": STOCK, "adjustment_probability": 0.0,
           "supplier_lead_time_min": "PT2H", "supplier_lead_time_max": "PT4H"}


def test_the_network_is_omitted_from_the_canonical_configuration():
    canonical = WarehouseManagementConfig()
    assert "network" not in canonical.model_dump(mode="json")
    assert "network" not in canonical.model_dump_json()
    assert definition.describe_config()["defaults"]["network"] is None
    opted = WarehouseManagementConfig(network={})
    assert [w["name"] for w in opted.model_dump(mode="json")["network"]["warehouses"]] == [
        "dc-north", "dc-south", "dc-west"]


def test_the_default_network_has_a_cycle_and_a_warehouse_without_legs():
    network = WarehouseNetwork()
    legs = {(r.origin, r.destination) for r in network.routes}
    assert ("dc-north", "dc-south") in legs and ("dc-south", "dc-north") in legs
    assert not any("dc-west" in leg for leg in legs)
    assert network.route("dc-north", "dc-south").hours == 20.0


@pytest.mark.parametrize("change", [
    {"warehouses": []},
    {"warehouses": [*WAREHOUSES, WAREHOUSES[0]]},
    {"warehouses": [{"name": "a", "country": "BR", "substitute": "a"}, *WAREHOUSES[1:]]},
    {"warehouses": [{"name": "a", "country": "BR", "substitute": "z"}, *WAREHOUSES[1:]]},
    {"warehouses": [{"name": "a", "country": "Brazil"}, *WAREHOUSES[1:]]},
    {"routes": [*ROUTES, ROUTES[0]]},
    {"routes": [{"origin": "a", "destination": "a", "hours": 1}]},
    {"routes": [{"origin": "a", "destination": "z", "hours": 1}]},
    {"routes": [{"origin": "a", "destination": "b", "hours": 0}]},
    {"stock": []},
    {"stock": [*STOCK, STOCK[0]]},
    {"stock": [{**STOCK[0], "warehouse": "z"}]},
    {"stock": [STOCK[0], {**STOCK[1], "replenish_from": "c"}]},
    {"stock": [STOCK[0], {**STOCK[2], "replenish_from": None}, {**STOCK[1], "sku": "mug"}]},
    {"stock": [{**STOCK[0], "opening": -1}]},
    {"supplier_lead_time_min": "PT5H", "supplier_lead_time_max": "PT4H"},
    {"adjustment_probability": 1.5},
])
def test_inconsistent_networks_are_rejected(change):
    with pytest.raises(ValidationError):
        WarehouseNetwork(**{**NETWORK, **change})


def test_the_origin_is_one_network_warehouse_drawn_per_order():
    assert "origin_warehouses" not in StorefrontIntake().model_dump(mode="json")
    assert "origin_warehouses" not in WarehouseFulfillmentConfig(storefront_intake={}).model_dump_json()
    fixed = StorefrontIntake(origin_warehouse="dc-east")
    assert origin_warehouse(fixed, storefront_order_id="o", seed=1) == "dc-east"
    network = StorefrontIntake(origin_warehouses=("a", "b", "c"))
    drawn = Counter(origin_warehouse(network, storefront_order_id=f"o{i}", seed=1) for i in range(300))
    assert set(drawn) == {"a", "b", "c"} and min(drawn.values()) > 60
    assert origin_warehouse(network, storefront_order_id="o7", seed=1) == origin_warehouse(
        network, storefront_order_id="o7", seed=1)
    for origins in ((), ("a", "a"), ("A",)):
        with pytest.raises(ValidationError):
            StorefrontIntake(origin_warehouses=origins)


def _job(store, network=None, *, step=H):
    job = SimulationJob(job_id="wm", definition=definition, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"tick_step": f"PT{int(step / H)}H", "network": NETWORK if network is None else network})
    return job


def _engine(store, job):
    position = store.simulation_position(owner_id=job.job_id)
    parsed = definition.config_model.model_validate_json(job.state().config_json)
    _, engine = definition.build_runtime(store, parsed, position.logical_time, position.logical_tick, job.job_id)
    return engine, parsed


def _of(store, entity_type):
    return sorted((e for e in store.entities() if e.entity_type == entity_type), key=lambda e: e.id)


def _position(store, warehouse, sku):
    return store.entity(POSITION_TYPE, ledger.position_id(warehouse, sku))


def test_supplier_replenishment_and_transfer_are_booked_at_their_due_instants():
    store = MemoryPersistence()
    job = _job(store)
    for index in range(6):
        job.run_trigger(trigger_id=f"t{index}")
    # c holds no mug: ordered from the supplier at the first tick, received 2-4 hours later.
    (order,) = [o for o in _of(store, REPLENISHMENT_TYPE) if o.attributes["warehouse"] == "c"]
    assert order.state == "received" and order.attributes["received_at"] == order.attributes["due_at"]
    assert _position(store, "c", "mug").attributes["on_hand"] == 4
    kinds = Counter(m.attributes["kind"] for m in _of(store, MOVEMENT_TYPE))
    assert kinds["receipt"] >= 1
    assert {m.state for m in _of(store, MOVEMENT_TYPE)} == {"recorded"}


def test_a_transfer_takes_only_what_its_source_holds_and_waits_when_it_holds_nothing():
    store = MemoryPersistence()
    stock = [{**STOCK[0], "opening": 1}, {**STOCK[1], "opening": 0, "reorder_quantity": 3}, STOCK[2]]
    job = _job(store, {**NETWORK, "stock": stock})
    job.run_trigger(trigger_id="t0")
    (transfer,) = _of(store, TRANSFER_TYPE)
    assert transfer.state == "in_transit" and transfer.attributes["quantity"] == 1
    assert _position(store, "a", "tee").attributes["on_hand"] == 0
    assert _position(store, "b", "tee").attributes["in_transit"] == 1
    for index in range(1, 4):
        job.run_trigger(trigger_id=f"t{index}")
    (transfer,) = [t for t in _of(store, TRANSFER_TYPE) if t.id == transfer.id]
    assert transfer.state == "arrived"
    assert _position(store, "b", "tee").attributes["on_hand"] == 1
    # a is empty and itself on order, so b's next transfer waits for a's receipt.
    assert all(t.attributes["quantity"] > 0 for t in _of(store, TRANSFER_TYPE))


def test_a_cycle_count_never_takes_a_position_below_zero():
    network = WarehouseNetwork(**{**NETWORK, "adjustment_probability": 1.0, "adjustment_max_units": 3})
    drawn = [counting._difference(network, 5, ("p", day), 1) for day in range(200)]
    assert min(drawn) == -1 and max(drawn) == 3 and 0 not in drawn
    empty = [counting._difference(network, 5, ("p", day), 0) for day in range(200)]
    assert min(empty) == 0 and max(empty) > 0
    never = WarehouseNetwork(**NETWORK)
    assert {counting._difference(never, 5, ("p", day), 9) for day in range(50)} == {0}


def test_daily_counts_are_booked_once_at_midnight():
    store = MemoryPersistence()
    job = _job(store, {**NETWORK, "adjustment_probability": 1.0}, step=6 * H)
    for index in range(9):
        job.run_trigger(trigger_id=f"t{index}")
    counts = [m for m in _of(store, MOVEMENT_TYPE) if m.attributes["kind"] == "adjustment"]
    instants = {m.attributes["moved_at"] for m in counts}
    assert instants == {"2026-01-02T00:00:00+00:00", "2026-01-03T00:00:00+00:00"}
    engine, config = _engine(store, job)
    counting.cycle_count(store, engine, config, datetime.fromisoformat("2026-01-02T00:00:00+00:00"))
    assert len([m for m in _of(store, MOVEMENT_TYPE) if m.attributes["kind"] == "adjustment"]) == len(counts)


def _message(index: int, origin: str, items, shipped_at, extra: int = 0) -> BoundaryMessage:
    return BoundaryMessage.create(
        contract_name=CONTRACT[0], contract_version=CONTRACT[1], source_domain=SOURCE_DOMAIN,
        source_identity=f"shipment-{index}", destination_domain=DOMAIN, occurrence_key="ship",
        correlation_id="c", causation_id=None, produced_at=shipped_at,
        payload={"warehouse_shipment_id": f"shipment-{index}", "storefront_order_id": f"order-{index}",
                 "sequence": 1, "origin_warehouse": origin, "shipped_at": shipped_at.isoformat(),
                 "units": sum(item["quantity"] for item in items) + extra, "items": items})


def test_picks_use_the_origin_then_its_substitute_and_record_the_rest_as_short():
    store = MemoryPersistence()
    job = _job(store, {**NETWORK, "stock": [{**STOCK[0], "reorder_point": 0}, {**STOCK[1], "opening": 2}, STOCK[2]]})
    job.run_trigger(trigger_id="t0")
    at = datetime.fromisoformat("2026-01-01T01:30:00+00:00")
    service = BoundaryService(store)
    service.publish(_message(1, "a", [{"line": 0, "sku": "tee", "quantity": 5}], at))
    service.publish(_message(2, "nowhere", [{"line": 0, "sku": "tee", "quantity": 1}], at))
    service.publish(_message(3, "c", [{"line": 0, "sku": "tee", "quantity": 1}], at))
    assert len(due_deliveries(store, at)) == 3 and due_deliveries(store, at - H) == []
    job.run_trigger(trigger_id="t1")
    picks = {p.attributes["warehouse_shipment_id"]: p for p in _of(store, PICK_TYPE)}
    (line,) = picks["shipment-1"].attributes["lines"]
    assert (line["from_origin"], line["from_substitute"], line["short"]) == (2, 2, 1)
    assert picks["shipment-1"].attributes["substitute_warehouse"] == "b"
    assert picks["shipment-2"].attributes["units_short"] == 1
    assert picks["shipment-2"].attributes["substitute_warehouse"] is None
    assert picks["shipment-3"].attributes["units_short"] == 1
    assert {p.state for p in picks.values()} == {"picked"}
    moved = [m for m in _of(store, MOVEMENT_TYPE) if m.attributes["kind"] == "pick"]
    assert sorted(m.attributes["quantity"] for m in moved) == [-2, -2]
    assert {m.attributes["moved_at"] for m in moved} == {at.isoformat()}


def test_a_late_fact_is_booked_at_the_last_movement_instant_and_never_below_zero():
    store = MemoryPersistence()
    job = _job(store)
    for index in range(4):
        job.run_trigger(trigger_id=f"t{index}")
    engine, config = _engine(store, job)
    last = max(datetime.fromisoformat(m.attributes["moved_at"]) for m in _of(store, MOVEMENT_TYPE))
    BoundaryService(store).publish(_message(9, "c", [{"line": 0, "sku": "mug", "quantity": 1}], last - 3 * H))
    (delivery,) = [d for _at, d in due_deliveries(store, engine.context.clock.now)]
    pick_shipment(store, engine, config, delivery)
    (movement,) = [m for m in _of(store, MOVEMENT_TYPE) if m.attributes["kind"] == "pick"]
    assert movement.attributes["moved_at"] == last.isoformat()
    with store.transaction() as uow:
        book = ledger.Book(engine, uow)
        position = book.position("c", "mug")
        with pytest.raises(RuntimeError, match="would leave"):
            book.move(position, -99, kind="pick", at=last, cause=None)
        with pytest.raises(RuntimeError, match="would leave"):
            book.move(position, 0, kind="pick", at=last, cause=None)


def test_an_arrival_and_an_announcement_are_booked_once():
    store = MemoryPersistence()
    job = _job(store)
    for index in range(6):
        job.run_trigger(trigger_id=f"t{index}")
    engine, _ = _engine(store, job)
    received = [o for o in _of(store, REPLENISHMENT_TYPE) if o.state == "received"]
    before = len(_of(store, MOVEMENT_TYPE))
    ledger.apply_arrival(store, engine, REPLENISHMENT_TYPE, received[0].id)
    ledger.announce(store, engine)
    assert len(_of(store, MOVEMENT_TYPE)) == before
    # A record left pending by an interrupted tick is announced by the next one.
    with store.transaction() as uow:
        book = ledger.Book(engine, uow)
        book.move(book.position("c", "mug"), 1, kind="adjustment", at=engine.context.clock.now, cause=None)
        book.save()
    (pending,) = [m for m in _of(store, MOVEMENT_TYPE) if m.state == "pending"]
    job.run_trigger(trigger_id="t6")
    assert store.entity(MOVEMENT_TYPE, pending.id).state == "recorded"


def test_a_shipment_whose_units_disagree_with_its_items_is_refused():
    store = MemoryPersistence()
    job = _job(store)
    job.run_trigger(trigger_id="t0")
    at = datetime.fromisoformat("2026-01-01T01:30:00+00:00")
    BoundaryService(store).publish(_message(1, "a", [{"line": 0, "sku": "tee", "quantity": 1}], at, extra=1))
    with pytest.raises(ValueError, match="declares 2 units"):
        job.run_trigger(trigger_id="t1")


def test_a_paused_network_is_refused():
    with pytest.raises(ValidationError, match="network requires auto_progress_transfer"):
        WarehouseManagementConfig(network={}, auto_progress_transfer=False)
    assert WarehouseManagementConfig(auto_progress_transfer=False).network is None


def _exported_rows(job, root) -> dict[str, list[dict]]:
    import json

    from sose.sinks.canonical_export import export_job

    result = export_job(job, root)
    return {entry.schema.name: [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]
            for entry in result.manifest.datasets}


def _network_run(root, *, crash: bool, monkeypatch):
    """Three six-hour ticks (lead times are 2-4 hours); ``crash`` fails the first tick once,
    right after its first reorder commits and before the order is announced, then recovers it."""
    from sose.examples.warehouse_management import network as tick

    store = MemoryPersistence()
    job = _job(store, step=6 * H)
    if crash:
        def interrupted(persistence, engine, config, line):
            if ledger._place(persistence, engine, config, line) is not None:
                raise RuntimeError("crash after the reorder committed")

        monkeypatch.setattr(tick, "reorder", interrupted)
        with pytest.raises(RuntimeError, match="crash after the reorder"):
            job.run_trigger(trigger_id="t0")
        monkeypatch.undo()
        assert {o.state for o in _of(store, REPLENISHMENT_TYPE)} == {"pending"}
        job.run_trigger(trigger_id="t0", recover=True)
    else:
        job.run_trigger(trigger_id="t0")
    for index in (1, 2):
        job.run_trigger(trigger_id=f"t{index}")
    return store, _exported_rows(job, root)


def test_a_crash_between_reorder_and_announcement_leaves_the_history_of_an_uncrashed_run(
        monkeypatch, tmp_path):
    """The order's announcement is scheduled with the order, ahead of its receipt, so the
    crashed run keeps the ``order`` event at the reorder instant, like the uncrashed one."""
    from tests.support.storefront import data

    clean, clean_rows = _network_run(tmp_path / "clean", crash=False, monkeypatch=monkeypatch)
    crashed, crashed_rows = _network_run(tmp_path / "crashed", crash=True, monkeypatch=monkeypatch)
    received = [o for o in _of(clean, REPLENISHMENT_TYPE) if o.state == "received"]
    assert received
    for order in received:
        triggers = [(e.payload["trigger"], e.occurred_at.isoformat()) for e in clean.events()
                    if e.entity_id == order.id and e.name == "entity.state_transition"]
        assert triggers == [("order", order.attributes["ordered_at"]), ("receive", order.attributes["due_at"])]
    assert data(crashed) == data(clean)
    assert crashed_rows.keys() == clean_rows.keys()
    for name in clean_rows:
        assert crashed_rows[name] == clean_rows[name], name


@pytest.mark.parametrize(("calendars", "message"), [
    ([], "count_calendars must hold at least one calendar"),
    ([{"warehouse": "a", "every_days": 2}, {"warehouse": "a", "every_days": 3}], r"count_calendars\[1\].warehouse repeats"),
    ([{"warehouse": "nowhere", "every_days": 2}], r"count_calendars\[0\].warehouse holds no stock"),
    ([{"warehouse": "a", "every_days": 0}], "every_days"),
    ([{"warehouse": "a", "every_days": 1, "first_day": 0}], "first_day"),
])
def test_inconsistent_count_calendars_are_rejected(calendars, message):
    with pytest.raises(ValidationError, match=message):
        WarehouseNetwork(**{**NETWORK, "count_calendars": calendars})


def test_count_calendars_are_omitted_when_unset_and_count_the_others_daily():
    assert "count_calendars" not in WarehouseNetwork(**NETWORK).model_dump(mode="json")
    network = WarehouseNetwork(**{**NETWORK, "count_calendars": [{"warehouse": "a", "every_days": 3,
                                                                  "first_day": 2}]})
    assert network.model_dump(mode="json")["count_calendars"] == [
        {"warehouse": "a", "every_days": 3, "first_day": 2}]
    assert [day for day in range(1, 10) if network.counts_on("a", day)] == [2, 5, 8]
    assert all(network.counts_on("b", day) for day in range(1, 10))
