"""#1027: a warehouse network whose daily stock by SKU is rebuilt from the export alone."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import pytest

from sose.composition.model import DeliveryStatus
from sose.examples.warehouse_fulfillment.intake_chart import SHIPMENT_TYPE
from sose.examples.warehouse_fulfillment.shipment_handoff import CONTRACT_NAME, publish_shipments
from sose.examples.warehouse_management.network_chart import MOVEMENT_TYPE, PICK_TYPE, POSITION_TYPE
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job, export_run
from tests.support.fulfillment_network import NETWORK, run
from tests.support.storefront import data, of_type

SHORT = 12  # the restart comparison runs a shorter cut
KINDS = {"receipt", "pick", "transfer_out", "transfer_in", "adjustment"}


def _on_hand(store) -> dict[tuple[str, str], int]:
    return {(p.attributes["warehouse"], p.attributes["sku"]): p.attributes["on_hand"]
            for p in of_type(store, POSITION_TYPE)}


@pytest.fixture(scope="module")
def population():
    """The run, with the simulated on-hand stock of every position after every tick."""
    store = MemoryPersistence()
    observed: dict[datetime, dict[tuple[str, str], int]] = {}

    def observe(current):
        observed[current.management.state().logical_time] = _on_hand(current.persistence)

    return store, run(store, observe=observe), observed


@pytest.fixture(scope="module")
def exported(population, tmp_path_factory):
    _, current, _ = population
    result = export_job(current.management, tmp_path_factory.mktemp("network_export"))

    def rows(name: str) -> list[dict]:
        entry = next(e for e in result.manifest.datasets if e.schema.name == name)
        return [json.loads(line) for line in (result.path / entry.path).read_text().splitlines()]

    rows.cut = _at(result.manifest.cut.logical_time)
    return rows


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _stock_as_of(rows, instant: datetime, *, inclusive: bool = True) -> dict[tuple[str, str], int]:
    """Opening units plus every exported movement up to ``instant``: the export alone."""
    stock = {(p["warehouse"], p["sku"]): p["opening_on_hand"] for p in rows(f"entity.{POSITION_TYPE}")}
    for movement in rows(f"entity.{MOVEMENT_TYPE}"):
        moved_at = _at(movement["moved_at"])
        if moved_at < instant or (inclusive and moved_at == instant):
            stock[(movement["warehouse"], movement["sku"])] += movement["quantity"]
    return stock


def daily_snapshot(rows) -> dict[tuple[str, str, str], int]:
    """(day, warehouse, sku) -> on-hand units at the end of the day, for every day up to the cut.

    The export alone: the opening units and the movements, from the day the
    positions were opened to the day of the manifest's cut.
    """
    positions = rows(f"entity.{POSITION_TYPE}")
    opened = min(_at(p["created_at"]) for p in positions)
    day, snapshot = opened.date(), {}
    while day <= rows.cut.date():
        end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=opened.tzinfo)
        for (warehouse, sku), units in _stock_as_of(rows, end, inclusive=False).items():
            snapshot[(day.isoformat(), warehouse, sku)] = units
        day += timedelta(days=1)
    return snapshot


def test_every_movement_has_its_instant_sku_warehouse_and_signed_integer_quantity(exported):
    movements = sorted(exported(f"entity.{MOVEMENT_TYPE}"), key=lambda m: m["sequence"])
    assert {m["kind"] for m in movements} == KINDS
    assert [m["sequence"] for m in movements] == list(range(1, len(movements) + 1))
    instants = [_at(m["moved_at"]) for m in movements]
    assert instants == sorted(instants)
    for movement in movements:
        assert movement["warehouse"] and movement["sku"]
        assert isinstance(movement["quantity"], int) and movement["quantity"] != 0
        assert (movement["quantity"] > 0) == (movement["kind"] in {"receipt", "transfer_in"}) or (
            movement["kind"] == "adjustment")
        assert movement["balance_after"] >= 0
    assert all(m["cause_id"] is None for m in movements if m["kind"] == "adjustment")
    assert all(m["cause_id"] is not None for m in movements if m["kind"] != "adjustment")


def test_the_stock_rebuilt_from_the_export_equals_the_simulated_stock_after_every_tick(population, exported):
    _, _, observed = population
    assert len(observed) > 24
    for instant, simulated in observed.items():
        assert _stock_as_of(exported, instant) == simulated, instant


def test_the_daily_snapshot_covers_every_day_and_every_position_and_is_never_negative(population, exported):
    store, _, observed = population
    snapshot = daily_snapshot(exported)
    days = sorted({day for day, *_ in snapshot})
    positions = {(line["warehouse"], line["sku"]) for line in NETWORK["stock"]}
    first, second = days  # the run starts on one day and its cut falls on the next
    assert second == exported.cut.date().isoformat()
    assert set(snapshot) == {(day, *position) for day in days for position in positions}
    assert min(snapshot.values()) >= 0
    # The first day ends at the tick of the next 00:00, less what that instant itself moved.
    midnight = datetime.fromisoformat(f"{second}T00:00:00+00:00")
    at_midnight = Counter()
    for movement in exported(f"entity.{MOVEMENT_TYPE}"):
        if _at(movement["moved_at"]) == midnight:
            at_midnight[(movement["warehouse"], movement["sku"])] += movement["quantity"]
    for position, units in observed[midnight].items():
        assert snapshot[(first, *position)] == units - at_midnight[position]
    # The last day, still open at the cut, ends with the live stock.
    assert {position: snapshot[(second, *position)] for position in positions} == _on_hand(store)


def test_a_day_without_movement_still_appears_in_the_snapshot(exported):
    first = min(datetime.fromisoformat(p["created_at"]) for p in exported(f"entity.{POSITION_TYPE}")).date()
    positions = exported(f"entity.{POSITION_TYPE}")
    moved = {(m["warehouse"], m["sku"]) for m in exported(f"entity.{MOVEMENT_TYPE}")
             if m["moved_at"].startswith(first.isoformat())}
    still = [(p["warehouse"], p["sku"]) for p in positions if (p["warehouse"], p["sku"]) not in moved]
    snapshot = daily_snapshot(exported)
    assert still
    assert all(snapshot[(first.isoformat(), *position)] == next(
        p["opening_on_hand"] for p in positions if (p["warehouse"], p["sku"]) == position) for position in still)


def test_units_on_order_per_sku_are_the_replenishments_not_yet_received(exported):
    open_orders: Counter = Counter()
    for order in exported("entity.warehouse_replenishment"):
        if order["received_at"] is None:
            open_orders[(order["warehouse"], order["sku"])] += order["quantity"]
    in_transit: Counter = Counter()
    for transfer in exported("entity.warehouse_transfer"):
        if transfer["arrived_at"] is None:
            in_transit[(transfer["warehouse"], transfer["sku"])] += transfer["quantity"]
    positions = exported(f"entity.{POSITION_TYPE}")
    assert {(p["warehouse"], p["sku"]): p["on_order"] for p in positions if p["on_order"]} == dict(open_orders)
    assert {(p["warehouse"], p["sku"]): p["in_transit"] for p in positions if p["in_transit"]} == dict(in_transit)
    assert any(o["received_at"] is not None for o in exported("entity.warehouse_replenishment"))


def test_every_shipment_leaves_from_a_network_warehouse_and_is_picked_once(population, exported):
    store, current, _ = population
    shipped = [s for s in of_type(store, SHIPMENT_TYPE) if s.state == "shipped"]
    picks = {p["warehouse_shipment_id"]: p for p in exported(f"entity.{PICK_TYPE}")}
    names = {w.name for w in current.management.definition.parse_config({"network": NETWORK}).network.warehouses}
    assert len({s.attributes["origin_warehouse"] for s in shipped}) > 1
    assert {s.attributes["origin_warehouse"] for s in shipped} <= names
    assert sorted(picks) == sorted(s.id for s in shipped)
    picked: defaultdict = defaultdict(int)
    for movement in exported(f"entity.{MOVEMENT_TYPE}"):
        if movement["kind"] == "pick":
            picked[movement["cause_id"]] -= movement["quantity"]
    departures = {e.entity_id: e.occurred_at for e in store.events()
                  if e.entity_type == SHIPMENT_TYPE and e.payload.get("trigger") == "ship"}
    for shipment in shipped:
        pick = picks[shipment.id]
        assert pick["units"] == shipment.attributes["units"]
        assert picked[pick["entity_id"]] == pick["units"] - pick["units_short"]
        assert pick["shipped_at"] == departures[shipment.id].isoformat()
    with store.transaction() as uow:
        deliveries = [d for d in uow.boundary_deliveries()
                      if d.contract_name == CONTRACT_NAME and d.destination_domain == "warehouse_management"]
    assert {d.status for d in deliveries} == {DeliveryStatus.CONSUMED} and len(deliveries) == len(shipped)
    # Publishing again is a no-op: every departure is already a durable message.
    assert publish_shipments(store, owner_id=current.pair.fulfillment.job_id,
                             until=current.pair.fulfillment.state().logical_time,
                             destination="warehouse_management") == ()


def test_a_restarted_sqlite_run_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    run(continuous, triggers=SHORT)
    path = tmp_path / "fulfillment_network.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = run(SQLiteIncrementalPersistence(path), triggers=SHORT, restart_with=reopen).persistence
    try:
        assert of_type(durable, MOVEMENT_TYPE)
        assert data(durable) == data(continuous)
        assert durable.boundary_protocol_snapshot() == continuous.boundary_protocol_snapshot()
    finally:
        durable.close()


def test_a_network_without_declines_exports_as_before_the_cancellation_columns(population, tmp_path):
    """#1041: cancelled_at and retry_at are when_observed, so a run P2P never declined has neither column."""
    _, current, _ = population
    job = current.management
    declared = job.definition.export_attributes
    before = tuple(c for c in declared if (c.entity_type, c.name) not in {
        ("warehouse_replenishment", "cancelled_at"), ("warehouse_replenishment", "retry_at")})
    trees = []
    for root, columns in ((tmp_path / "declared", declared), (tmp_path / "before", before)):
        result = export_run(job.persistence, job.domain_persistence, job_id=job.job_id, root=root,
                            attribute_columns=columns)
        columns = result.manifest.schemas()["entity.warehouse_replenishment"].by_name()
        assert "due_at" in columns and not {"cancelled_at", "retry_at"} & set(columns)
        trees.append({str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()})
    assert trees[0] == trees[1]
