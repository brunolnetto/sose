"""#1028: a warehouse network and a supplier population, linked by boundary messages.

Two jobs on one persistence, without a storefront: the network's empty positions
reorder at the first tick, P2P buys each reorder at the next one and the network
books the receipt P2P reports.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage
from sose.examples.p2p import population as p2p_tick
from sose.examples.p2p.definition import definition as p2p_definition
from sose.examples.p2p.population_chart import CONTRACT_TYPE, PURCHASE_TYPE, SUPPLIER_TYPE
from sose.examples.p2p.receipt_handoff import CONTRACT_NAME, publish_declines, publish_receipts
from sose.examples.warehouse_management import network as network_tick
from sose.examples.warehouse_management.definition import definition as management_definition
from sose.examples.warehouse_management.network_chart import MOVEMENT_TYPE, REPLENISHMENT_TYPE
from sose.examples.warehouse_management.replenishment_handoff import publish_replenishments
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.storefront import data, of_type

T0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
H = timedelta(hours=1)
STOCK = [{"warehouse": "a", "sku": "tee", "opening": 0, "reorder_point": 0, "reorder_quantity": 5},
         {"warehouse": "b", "sku": "tee", "opening": 0, "reorder_point": 0, "reorder_quantity": 3},
         {"warehouse": "a", "sku": "mug", "opening": 0, "reorder_point": 0, "reorder_quantity": 4},
         {"warehouse": "b", "sku": "hoodie", "opening": 0, "reorder_point": 0, "reorder_quantity": 2}]
NETWORK = {"warehouses": [{"name": "a", "country": "BR"}, {"name": "b", "country": "BR"}], "routes": [],
           "stock": STOCK, "adjustment_probability": 0.0, "purchasing": "p2p"}
# Lead times off the hour, so a receipt falls between ticks.
TEE = {"supplier": "s1", "sku": "tee", "unit_price_minor": 105, "currency": "BRL", "lead_time": "PT2H30M"}
HOODIE_FROM = T0 + 3 * H
# tee: two suppliers at once; mug: s1 until the first purchase, s2 from then on;
# hoodie: no contract until HOODIE_FROM, so its first reorders are declined.
POPULATION = {"suppliers": [{"supplier": "s1", "name": "One"}, {"supplier": "s2", "name": "Two"}],
              "contracts": [TEE, {**TEE, "supplier": "s2", "unit_price_minor": 99, "lead_time": "PT3H30M"},
                            {**TEE, "sku": "mug", "valid_to": (T0 + H).isoformat()},
                            {**TEE, "sku": "mug", "supplier": "s2", "unit_price_minor": 77,
                             "valid_from": (T0 + H).isoformat()},
                            {**TEE, "sku": "hoodie", "supplier": "s2", "unit_price_minor": 2100,
                             "valid_from": HOODIE_FROM.isoformat()}]}
TRIGGERS = 7


def _backend(at):
    return SimPyBackend(origin=at)


def _jobs(store):
    return (SimulationJob(job_id="wm", definition=management_definition, persistence=store, backend_factory=_backend),
            SimulationJob(job_id="p2p", definition=p2p_definition, persistence=store, backend_factory=_backend))


def _initialize(store):
    network, procurement = _jobs(store)
    procurement.initialize({"start_at": T0.isoformat(), "population": POPULATION})
    network.initialize({"network": NETWORK})
    return network, procurement


def _p2p_trigger(store, network, procurement, index, *, recover=False):
    publish_replenishments(store, owner_id=network.job_id, until=network.state().logical_time)
    procurement.run_trigger(trigger_id=f"t{index}:p2p", recover=recover)


def _network_trigger(store, network, procurement, index, *, recover=False):
    for publish in (publish_receipts, publish_declines):
        publish(store, owner_id=procurement.job_id, until=procurement.state().logical_time)
    network.run_trigger(trigger_id=f"t{index}", recover=recover)


def _run(store, *, triggers=TRIGGERS, restart_with=None):
    network, procurement = _initialize(store)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            network, procurement = _jobs(store)
        _p2p_trigger(store, network, procurement, index)
        _network_trigger(store, network, procurement, index)
    return store, network, procurement


@pytest.fixture(scope="module")
def pair():
    return _run(MemoryPersistence())


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _rows(job, root) -> dict[str, list[dict]]:
    result = export_job(job, root)
    return {entry.schema.name: [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]
            for entry in result.manifest.datasets}


def test_the_population_is_announced_and_every_purchase_order_points_to_a_reorder(pair):
    store, _, _ = pair
    assert {e.state for e in of_type(store, SUPPLIER_TYPE)} == {"registered"}
    assert len(of_type(store, CONTRACT_TYPE)) == 5
    assert {e.state for e in of_type(store, CONTRACT_TYPE)} == {"signed"}
    replenishments = {r.id: r for r in of_type(store, REPLENISHMENT_TYPE)}
    orders = of_type(store, PURCHASE_TYPE)
    assert sorted(o.attributes["replenishment_id"] for o in orders) == sorted(replenishments)
    for order in orders:
        reorder = replenishments[order.attributes["replenishment_id"]]
        values = order.attributes
        assert (values["warehouse"], values["sku"], values["quantity"]) == (
            reorder.attributes["warehouse"], reorder.attributes["sku"], reorder.attributes["quantity"])
        # Bought at the tick after the reorder.
        assert datetime.fromisoformat(values["ordered_at"]) == datetime.fromisoformat(values["reordered_at"]) + H


def test_purchases_follow_the_contracts_in_force_and_amounts_are_exact_minor_units(pair):
    store, _, _ = pair
    orders = {(o.attributes["warehouse"], o.attributes["sku"]): o for o in of_type(store, PURCHASE_TYPE)}
    contracts = {c.id: c for c in of_type(store, CONTRACT_TYPE)}
    assert orders[("a", "mug")].attributes["supplier"] == "s2"  # bought at T0 + 1h, when s1's contract ended
    assert orders[("a", "mug")].attributes["amount_minor"] == 77 * 4
    for order in orders.values():
        values = order.attributes
        if order.state == "unsourced":
            continue
        contract = contracts[values["contract_id"]]
        ordered_at = datetime.fromisoformat(values["ordered_at"])
        valid_from, valid_to = contract.attributes["valid_from"], contract.attributes["valid_to"]
        assert valid_from is None or datetime.fromisoformat(valid_from) <= ordered_at
        assert valid_to is None or ordered_at < datetime.fromisoformat(valid_to)
        assert (contract.attributes["supplier"], contract.attributes["sku"]) == (values["supplier"], values["sku"])
        assert values["amount_minor"] == contract.attributes["unit_price_minor"] * values["quantity"]
        assert isinstance(values["amount_minor"], int)
        lead = timedelta(hours=contract.attributes["lead_time_hours"])
        assert datetime.fromisoformat(values["due_at"]) == ordered_at + lead


def test_a_declined_reorder_waits_for_the_next_contract_start_then_is_replenished(pair):
    """Exactly one decline: the position is held until the contract starts, then reorders."""
    store, _, _ = pair
    hoodies = sorted((o for o in of_type(store, PURCHASE_TYPE) if o.attributes["sku"] == "hoodie"),
                     key=lambda o: o.attributes["ordered_at"])
    assert [o.state for o in hoodies] == ["unsourced", "received"]
    declined, bought = hoodies
    assert declined.attributes["retry_at"] == HOODIE_FROM.isoformat()
    assert bought.attributes["retry_at"] is None
    # The reorder is placed at the contract start, and bought at the next tick.
    assert datetime.fromisoformat(bought.attributes["reordered_at"]) == HOODIE_FROM
    for name in ("supplier", "supplier_id", "contract_id", "unit_price_minor", "currency", "amount_minor",
                 "due_at"):
        assert declined.attributes[name] is None, name
    reorder = store.entity(REPLENISHMENT_TYPE, declined.attributes["replenishment_id"])
    # Cancelled at the purchase instant, when the decline reaches the network.
    assert reorder.state == "cancelled" and reorder.attributes["due_at"] is None
    assert reorder.attributes["cancelled_at"] == declined.attributes["ordered_at"]
    assert reorder.attributes["retry_at"] == HOODIE_FROM.isoformat()
    assert reorder.attributes["received_at"] is None
    assert [e.payload["trigger"] for e in store.events()
            if e.entity_id == reorder.id and e.name == "entity.state_transition"] == ["order", "cancel"]
    assert len([r for r in of_type(store, REPLENISHMENT_TYPE) if r.attributes["sku"] == "hoodie"]) == 2
    position = next(p for p in of_type(store, "warehouse_stock_position") if p.attributes["sku"] == "hoodie")
    assert (position.attributes["on_hand"], position.attributes["on_order"]) == (2, 0)


def test_a_decline_without_a_later_contract_start_holds_the_position_for_good():
    """Hoodie's only contract ended before the first purchase: one decline, then no more orders."""
    store = MemoryPersistence()
    network, procurement = _jobs(store)
    ended = [c if c["sku"] != "hoodie" else {**c, "valid_from": None, "valid_to": (T0 + H / 2).isoformat()}
             for c in POPULATION["contracts"]]
    procurement.initialize({"start_at": T0.isoformat(), "population": {**POPULATION, "contracts": ended}})
    network.initialize({"network": NETWORK})
    for index in range(5):
        _p2p_trigger(store, network, procurement, index)
        _network_trigger(store, network, procurement, index)
    (declined,) = [o for o in of_type(store, PURCHASE_TYPE) if o.attributes["sku"] == "hoodie"]
    assert declined.state == "unsourced" and declined.attributes["retry_at"] is None
    (reorder,) = [r for r in of_type(store, REPLENISHMENT_TYPE) if r.attributes["sku"] == "hoodie"]
    assert reorder.state == "cancelled" and reorder.attributes["retry_at"] is None
    position = next(p for p in of_type(store, "warehouse_stock_position") if p.attributes["sku"] == "hoodie")
    assert (position.attributes["on_hand"], position.attributes["on_order"]) == (0, 0)


def test_every_receipt_reconciles_with_the_network_receipt_movement(pair, tmp_path):
    store, network, procurement = pair
    p2p_rows = _rows(procurement, tmp_path / "p2p")
    wm_rows = _rows(network, tmp_path / "wm")
    received = [o for o in p2p_rows[f"entity.{PURCHASE_TYPE}"] if o["state"] == "received"]
    assert len(received) == 4
    cancelled = [r for r in wm_rows[f"entity.{REPLENISHMENT_TYPE}"] if r["state"] == "cancelled"]
    assert len(cancelled) == 1 and all(r["cancelled_at"] for r in cancelled)
    movements = {m["cause_id"]: m for m in wm_rows[f"entity.{MOVEMENT_TYPE}"] if m["kind"] == "receipt"}
    replenishments = {r["entity_id"]: r for r in wm_rows[f"entity.{REPLENISHMENT_TYPE}"]}
    assert sorted(movements) == sorted(o["replenishment_id"] for o in received)
    for order in received:
        movement = movements[order["replenishment_id"]]
        reorder = replenishments[order["replenishment_id"]]
        assert movement["quantity"] == order["quantity"]
        assert (movement["warehouse"], movement["sku"]) == (order["warehouse"], order["sku"])
        # Booked at P2P's receipt time, or later if another movement came first (see the clamp test).
        assert movement["moved_at"] == reorder["received_at"] and order["due_at"] == reorder["due_at"]
        assert _at(movement["moved_at"]) >= _at(order["due_at"])
        assert reorder["state"] == "received"
    assert {p["on_order"] for p in wm_rows["entity.warehouse_stock_position"]} == {0}
    # Publishing again is a no-op: every reorder, receipt and decline is already a durable message.
    assert publish_replenishments(store, owner_id="wm", until=network.state().logical_time) == ()
    assert publish_receipts(store, owner_id="p2p", until=procurement.state().logical_time) == ()
    assert publish_declines(store, owner_id="p2p", until=procurement.state().logical_time) == ()


def _receipt(store, order_id: str, **change) -> BoundaryMessage:
    order = store.entity(PURCHASE_TYPE, order_id)
    payload = {"purchase_order_id": order.id, "replenishment_id": order.attributes["replenishment_id"],
               "warehouse": order.attributes["warehouse"], "sku": order.attributes["sku"],
               "quantity": order.attributes["quantity"], "supplier": "s1", "received_at": T0.isoformat(), **change}
    return BoundaryMessage.create(contract_name=CONTRACT_NAME, contract_version=1, source_domain="p2p",
                                  source_identity=f"forged-{order_id}-{sorted(change)}",
                                  destination_domain="warehouse_management", occurrence_key="receive",
                                  correlation_id="forged", causation_id=None, produced_at=T0, payload=payload)


@pytest.mark.parametrize("change, match", [({"quantity": 1}, "reports"), ({"replenishment_id": "nope"}, "no open order")])
def test_a_receipt_that_does_not_match_its_open_reorder_is_refused(change, match):
    store = MemoryPersistence()
    network, procurement = _initialize(store)
    for index in range(2):
        _p2p_trigger(store, network, procurement, index)
        _network_trigger(store, network, procurement, index)
    order = next(o for o in of_type(store, PURCHASE_TYPE) if o.state == "placed")
    BoundaryService(store).publish(_receipt(store, order.id, **change))
    with pytest.raises(ValueError, match=match):
        network.run_trigger(trigger_id="t2")


def test_a_receipt_of_a_replenishment_not_bought_through_p2p_is_refused():
    store = MemoryPersistence()
    network, procurement = _initialize(store)
    _p2p_trigger(store, network, procurement, 0)
    _network_trigger(store, network, procurement, 0)
    _p2p_trigger(store, network, procurement, 1)
    order = next(o for o in of_type(store, PURCHASE_TYPE) if o.state == "placed")
    with store.transaction() as uow:
        reorder = uow.get_entity(REPLENISHMENT_TYPE, order.attributes["replenishment_id"])
        reorder.attributes["due_at"] = T0.isoformat()
        uow.save_entity(reorder)
    BoundaryService(store).publish(_receipt(store, order.id))
    with pytest.raises(ValueError, match="not purchased through p2p"):
        network.run_trigger(trigger_id="t1")


def _interrupt(monkeypatch, module, name):
    """Fail the first call of ``module.name`` right after its consumption commits, before its transition."""
    original = getattr(module, name)

    def interrupted(persistence, engine, *args):
        def crash(item):
            raise RuntimeError("crash after the consumption committed")

        engine.dispatch_scheduled = crash
        original(persistence, engine, *args)

    monkeypatch.setattr(module, name, interrupted)


def _crash_run(root, monkeypatch, crash):
    store = MemoryPersistence()
    network, procurement = _initialize(store)
    for index in range(TRIGGERS):
        for step, (module, name), trigger in ((0, (p2p_tick, "purchase"), _p2p_trigger),
                                              (1, (network_tick, "settle_purchase"), _network_trigger)):
            if crash == (index, step):
                _interrupt(monkeypatch, module, name)
                with pytest.raises(RuntimeError, match="crash after the consumption"):
                    trigger(store, network, procurement, index)
                monkeypatch.undo()
                trigger(store, network, procurement, index, recover=True)
            else:
                trigger(store, network, procurement, index)
    return store, {**_rows(network, root / "wm"), **_rows(procurement, root / "p2p")}


@pytest.mark.parametrize("crash", [(1, 0), (1, 1), (4, 1)], ids=["purchase", "network-cancel", "network-receipt"])
def test_a_crash_after_a_consumption_leaves_the_history_of_an_uncrashed_run(monkeypatch, tmp_path, crash):
    """The transition that follows a consumption is durable work scheduled with it, so the
    recovered tick fires it at the same instant as the uncrashed run; after a cancel, the
    recovered tick also places the position's next reorder at the same instant."""
    clean, clean_rows = _crash_run(tmp_path / "clean", monkeypatch, None)
    crashed, crashed_rows = _crash_run(tmp_path / "crashed", monkeypatch, crash)
    assert [o.state for o in of_type(clean, PURCHASE_TYPE)].count("received") == 4
    assert [r.state for r in of_type(clean, REPLENISHMENT_TYPE)].count("cancelled") == 1
    assert data(crashed) == data(clean)
    assert crashed_rows == clean_rows


def test_a_restarted_sqlite_run_equals_a_continuous_run(pair, tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous, _, _ = pair
    path = tmp_path / "procured.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable, _, _ = _run(SQLiteIncrementalPersistence(path), restart_with=reopen)
    try:
        assert of_type(durable, PURCHASE_TYPE)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()


def test_a_claim_left_by_this_job_is_resumed_and_another_owner_claim_is_left_alone():
    from sose.examples.p2p.population import CONTRACT, DOMAIN

    store = MemoryPersistence()
    network, procurement = _initialize(store)
    _p2p_trigger(store, network, procurement, 0)
    _network_trigger(store, network, procurement, 0)
    messages = publish_replenishments(store, owner_id=network.job_id, until=network.state().logical_time)
    service = BoundaryService(store)
    mine, theirs = messages[0], messages[1]
    for owner, message in (("p2p", mine), ("someone-else", theirs)):
        assert service.claim_next(owner_id=owner, now=T0, lease_duration=timedelta(days=1),
                                  destination_domain=DOMAIN, accepted_contracts=frozenset({CONTRACT}),
                                  message_id=message.message_id) is not None
    _p2p_trigger(store, network, procurement, 1)
    bought = {o.attributes["message_id"] for o in of_type(store, PURCHASE_TYPE)}
    assert mine.message_id in bought and theirs.message_id not in bought
    assert len(bought) == len(messages) - 1


def test_a_reorder_with_a_non_positive_quantity_is_refused():
    from sose.examples.warehouse_management.replenishment_handoff import CONTRACT_NAME as REORDER

    store = MemoryPersistence()
    _, procurement = _initialize(store)
    procurement.run_trigger(trigger_id="t0:p2p")
    BoundaryService(store).publish(BoundaryMessage.create(
        contract_name=REORDER, contract_version=1, source_domain="warehouse_management",
        source_identity="forged", destination_domain="p2p", occurrence_key="order", correlation_id="forged",
        causation_id=None, produced_at=T0 + H,
        payload={"replenishment_id": "forged", "position_id": "p", "warehouse": "a", "sku": "tee",
                 "quantity": 0, "ordered_at": T0.isoformat()}))
    with pytest.raises(ValueError, match="non-positive quantity"):
        procurement.run_trigger(trigger_id="t1:p2p")


def test_a_receipt_consumed_after_a_later_movement_is_booked_at_that_movement_instant():
    """The ledger never goes back in time: the receipt keeps P2P's receipt time as ``due_at``
    and is booked, and ``received_at`` set, at the later movement's instant."""
    from sose.examples.warehouse_management import network_stock as ledger

    store = MemoryPersistence()
    network, procurement = _initialize(store)
    for index in range(TRIGGERS):
        _p2p_trigger(store, network, procurement, index)
        if publish_receipts(store, owner_id=procurement.job_id, until=procurement.state().logical_time):
            break
        _network_trigger(store, network, procurement, index)
    # Before the network books the receipts, a count moves stock at this tick's instant.
    now = procurement.state().logical_time
    position = store.simulation_position(owner_id=network.job_id)
    parsed = management_definition.config_model.model_validate_json(network.state().config_json)
    _, engine = management_definition.build_runtime(store, parsed, position.logical_time, position.logical_tick,
                                                    network.job_id)
    with store.transaction() as uow:
        book = ledger.Book(engine, uow)
        book.move(book.position("a", "mug"), 1, kind="adjustment", at=now, cause=None)
        book.save()
    _network_trigger(store, network, procurement, index)
    received = [o for o in of_type(store, PURCHASE_TYPE) if o.state == "received"]
    assert received
    for order in received:
        reorder = store.entity(REPLENISHMENT_TYPE, order.attributes["replenishment_id"])
        (movement,) = [m for m in of_type(store, MOVEMENT_TYPE) if m.attributes["cause_id"] == reorder.id]
        assert datetime.fromisoformat(order.attributes["due_at"]) < now
        assert reorder.attributes["due_at"] == order.attributes["due_at"]
        assert movement.attributes["moved_at"] == reorder.attributes["received_at"] == now.isoformat()
        assert movement.attributes["quantity"] == order.attributes["quantity"]


def test_a_purchasing_network_needs_an_initialized_p2p_job_with_a_contract_for_every_supplied_sku():
    store = MemoryPersistence()
    network, procurement = _jobs(store)
    with pytest.raises(ValueError, match="network.purchasing='p2p' names no p2p job"):
        network.initialize({"network": NETWORK})
    store = MemoryPersistence()
    network, procurement = _jobs(store)
    procurement.initialize({"start_at": T0.isoformat()})
    with pytest.raises(ValueError, match="without a population"):
        network.initialize({"network": NETWORK})
    store = MemoryPersistence()
    network, procurement = _jobs(store)
    procurement.initialize({"start_at": T0.isoformat(), "population": {
        **POPULATION, "contracts": [c for c in POPULATION["contracts"] if c["sku"] != "hoodie"]}})
    with pytest.raises(ValueError, match=r"network.stock\[3\].sku 'hoodie' is replenished by its supplier"):
        network.initialize({"network": NETWORK})


def test_the_storefront_network_without_p2p_refuses_a_purchasing_network():
    from sose.examples.fulfillment_network import StorefrontFulfillmentNetwork

    with pytest.raises(ValueError, match="network.purchasing needs a P2P job"):
        StorefrontFulfillmentNetwork(MemoryPersistence()).initialize(management_config={"network": NETWORK})
