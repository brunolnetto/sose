"""#1062: recorded stock counts with a calendar per warehouse, compared with book stock from the export alone."""
from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import datetime

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.commerce_run import load_config
from sose.examples.commerce_run.references import check_references
from sose.examples.warehouse_management.config import WarehouseManagementConfig
from sose.examples.warehouse_management.definition import definition
from sose.examples.warehouse_management.network_chart import (
    COUNT_TYPE,
    MOVEMENT_TYPE,
    POSITION_TYPE,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.sinks.canonical_export import export_job
from tests.support.commerce_run import TINY
from tests.support.storefront import data, of_type

# The example population: dc-north is counted on days 1, 4, 7; dc-south on days 2, 4, 6;
# dc-west, without a calendar, every day. A week of six-hour ticks, all in January 2026.
CALENDARS = [{"warehouse": "dc-north", "every_days": 3},
             {"warehouse": "dc-south", "every_days": 2, "first_day": 2}]
NETWORK = {"adjustment_probability": 0.3, "count_calendars": CALENDARS}
TRIGGERS = 28
COUNT_DAYS = {"dc-north": {1, 4, 7}, "dc-south": {2, 4, 6}, "dc-west": set(range(1, 8))}


def _job(store, network=NETWORK) -> SimulationJob:
    job = SimulationJob(job_id="wm", definition=definition, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"tick_step": "PT6H", "network": network})
    return job


def _run(store, *, triggers=TRIGGERS, network=NETWORK, restart_with=None) -> SimulationJob:
    job = _job(store, network)
    for index in range(triggers):
        if restart_with is not None:
            store = restart_with(store)
            job = SimulationJob(job_id="wm", definition=definition, persistence=store,
                                backend_factory=lambda at: SimPyBackend(origin=at))
        job.run_trigger(trigger_id=f"t{index}")
    return job


@pytest.fixture(scope="module")
def population(tmp_path_factory):
    store = MemoryPersistence()
    job = _run(store)
    result = export_job(job, tmp_path_factory.mktemp("counted_network"))
    rows = {entry.schema.entity_type: [json.loads(line) for line in (result.path / entry.path).read_text()
                                        .splitlines()]
            for entry in result.manifest.datasets if entry.schema.kind == "entity"}
    return store, rows


def _day(text: str) -> int:
    return (datetime.fromisoformat(text).date() - datetime(2026, 1, 1).date()).days


def test_every_position_is_counted_on_the_days_of_its_warehouse_calendar(population):
    _, rows = population
    days = defaultdict(set)
    for count in rows[COUNT_TYPE]:
        days[(count["warehouse"], count["sku"])].add(_day(count["counted_at"]))
    positions = {(p["warehouse"], p["sku"]) for p in rows[POSITION_TYPE]}
    assert set(days) == positions
    assert all(days[position] == COUNT_DAYS[position[0]] for position in positions)
    assert len(rows[COUNT_TYPE]) == sum(len(days[position]) for position in positions)
    # Recorded with and without a difference.
    assert {count["adjustment_movement_id"] is None for count in rows[COUNT_TYPE]} == {True, False}


def test_counted_units_are_the_ledger_balance_with_the_adjustment_from_the_export_alone(population):
    _, rows = population
    opening = {p["entity_id"]: p["opening_on_hand"] for p in rows[POSITION_TYPE]}
    movements = {m["entity_id"]: m for m in rows[MOVEMENT_TYPE]}
    for count in rows[COUNT_TYPE]:
        through = [m for m in movements.values()
                   if m["position_id"] == count["position_id"] and m["sequence"] <= count["through_sequence"]]
        assert opening[count["position_id"]] + sum(m["quantity"] for m in through) == count["counted_units"]
        adjustment = movements.get(count["adjustment_movement_id"])
        difference = 0 if adjustment is None else adjustment["quantity"]
        assert count["counted_units"] - count["book_units"] == difference
        assert count["counted_units"] >= 0
        if adjustment is not None:
            assert adjustment["sequence"] == count["through_sequence"]
            assert adjustment["balance_after"] == count["counted_units"]


def test_an_adjustment_happens_only_at_a_count_of_its_position(population):
    _, rows = population
    counts = {c["entity_id"]: c for c in rows[COUNT_TYPE]}
    adjustments = [m for m in rows[MOVEMENT_TYPE] if m["kind"] == "adjustment"]
    assert adjustments
    for movement in adjustments:
        assert movement["cause_type"] == COUNT_TYPE
        count = counts[movement["cause_id"]]
        assert count["position_id"] == movement["position_id"]
        assert count["counted_at"] == movement["moved_at"]
        assert count["adjustment_movement_id"] == movement["entity_id"]
        assert _day(movement["moved_at"]) in COUNT_DAYS[movement["warehouse"]]
    assert len(adjustments) == sum(c["adjustment_movement_id"] is not None for c in counts.values())


def test_two_warehouses_last_count_the_same_sku_on_different_days_of_one_month(population):
    _, rows = population
    last: dict[tuple[str, str], str] = {}
    for count in rows[COUNT_TYPE]:
        key = (count["warehouse"], count["sku"])
        last[key] = max(last.get(key, ""), count["counted_at"])
    north, south = last[("dc-north", "tee")], last[("dc-south", "tee")]
    assert north[:7] == south[:7] == "2026-01"
    assert north[:10] == "2026-01-08" and south[:10] == "2026-01-07"


def test_the_stock_rebuilt_from_the_export_still_equals_the_simulated_stock(population):
    store, rows = population
    stock = {p["entity_id"]: p["opening_on_hand"] for p in rows[POSITION_TYPE]}
    for movement in rows[MOVEMENT_TYPE]:
        stock[movement["position_id"]] += movement["quantity"]
    assert stock == {p.id: p.attributes["on_hand"] for p in of_type(store, POSITION_TYPE)}


def test_every_count_reference_resolves_in_the_referential_check(population):
    _, rows = population
    report = check_references(rows)
    assert report["dangling"] == 0
    for rule in ("warehouse_stock_count.position_id", "warehouse_stock_count.adjustment_movement_id",
                 "warehouse_stock_movement.cause_id"):
        assert report["rules"][rule]["checked"] > 0


def test_a_restarted_sqlite_run_equals_a_continuous_run(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    continuous = MemoryPersistence()
    _run(continuous, triggers=12)
    path = tmp_path / "counted_network.sqlite"

    def reopen(store):
        store.close()
        return SQLiteIncrementalPersistence(path)

    durable = _run(SQLiteIncrementalPersistence(path), triggers=12, restart_with=reopen).persistence
    try:
        assert of_type(durable, COUNT_TYPE)
        assert data(durable) == data(continuous)
    finally:
        durable.close()


def _crash_run(*, crash: bool, monkeypatch) -> MemoryPersistence:
    """Two days of ticks; ``crash`` fails the tick of day 1 once, right after its counts commit
    and before they are announced, then recovers it."""
    from sose.examples.warehouse_management import network as tick
    from sose.examples.warehouse_management import network_counts

    store = MemoryPersistence()
    job = _job(store)
    for index in range(8):
        if crash and index == 3:  # the tick at 2026-01-02T00:00
            def interrupted(persistence, engine, config, day):
                network_counts.cycle_count(persistence, engine, config, day)
                raise RuntimeError("crash after the counts committed")

            monkeypatch.setattr(tick, "cycle_count", interrupted)
            with pytest.raises(RuntimeError, match="crash after the counts"):
                job.run_trigger(trigger_id=f"t{index}")
            monkeypatch.undo()
            assert {c.state for c in of_type(store, COUNT_TYPE)} == {"pending"}
            job.run_trigger(trigger_id=f"t{index}", recover=True)
        else:
            job.run_trigger(trigger_id=f"t{index}")
    return store


def test_a_crash_between_a_count_and_its_announcement_leaves_the_history_of_an_uncrashed_run(monkeypatch):
    clean = _crash_run(crash=False, monkeypatch=monkeypatch)
    crashed = _crash_run(crash=True, monkeypatch=monkeypatch)
    assert {c.state for c in of_type(clean, COUNT_TYPE)} == {"counted"}
    assert data(crashed) == data(clean)


def test_without_a_calendar_counts_stay_daily_unrecorded_and_draw_the_same_differences():
    daily = MemoryPersistence()
    _run(daily, triggers=12, network={"adjustment_probability": 0.3})
    counted = MemoryPersistence()
    _run(counted, triggers=12, network={"adjustment_probability": 0.3,
                                        "count_calendars": [{"warehouse": "dc-west", "every_days": 1}]})
    assert not of_type(daily, COUNT_TYPE)
    assert WarehouseManagementConfig(network={}).model_dump(mode="json")["network"].keys().isdisjoint(
        {"count_calendars"})

    def adjustments(store):
        return sorted((m.attributes["moved_at"], m.attributes["warehouse"], m.attributes["sku"],
                       m.attributes["quantity"]) for m in of_type(store, MOVEMENT_TYPE)
                      if m.attributes["kind"] == "adjustment")

    # Every warehouse counts daily in both runs: the same draws, the same differences.
    assert adjustments(daily) == adjustments(counted)
    assert len(of_type(counted, COUNT_TYPE)) == 3 * 12  # three days, twelve positions


def test_the_commerce_run_accepts_count_calendars():
    config = copy.deepcopy(TINY)
    config["warehouse_management"]["network"]["count_calendars"] = CALENDARS
    management = load_config(config).initialize_kwargs()["management_config"]
    parsed = WarehouseManagementConfig.model_validate(management)
    assert parsed.network.counts_on("dc-north", 4) and not parsed.network.counts_on("dc-north", 2)
    assert parsed.network.counts_on("dc-west", 2)


def test_a_sparse_calendar_draws_on_its_days_what_the_daily_count_draws():
    """dc-west counted on days 2 and 5 only: its counts find the differences the daily run found
    on those days, so the draws are keyed by the day, not by the count's ordinal."""
    daily = MemoryPersistence()
    _run(daily, triggers=20, network={"adjustment_probability": 0.5})
    sparse = MemoryPersistence()
    _run(sparse, triggers=20, network={"adjustment_probability": 0.5, "count_calendars": [
        {"warehouse": "dc-west", "every_days": 3, "first_day": 2}]})

    def adjustments(store, warehouse):
        return sorted((m.attributes["moved_at"], m.attributes["sku"], m.attributes["quantity"])
                      for m in of_type(store, MOVEMENT_TYPE)
                      if m.attributes["kind"] == "adjustment" and m.attributes["warehouse"] == warehouse)

    west = adjustments(daily, "dc-west")
    on_calendar = [a for a in west if _day(a[0]) in {2, 5}]
    assert on_calendar and len(on_calendar) < len(west)
    assert adjustments(sparse, "dc-west") == on_calendar
    counts = [c.attributes for c in of_type(sparse, COUNT_TYPE) if c.attributes["warehouse"] == "dc-west"]
    assert {_day(c["counted_at"]) for c in counts} == {2, 5}
    found = sorted((c["counted_at"], c["sku"], c["counted_units"] - c["book_units"]) for c in counts
                   if c["counted_units"] != c["book_units"])
    assert found == on_calendar
    for warehouse in ("dc-north", "dc-south"):
        assert adjustments(sparse, warehouse) == adjustments(daily, warehouse)


def test_a_commerce_run_past_midnight_resolves_every_count_reference(tmp_path):
    from sose.examples.commerce_run import generate_commerce_export, load_entities

    config = copy.deepcopy(TINY)
    config["cutoff"] = "PT25H"
    config["warehouse_management"]["network"]["count_calendars"] = CALENDARS
    result = generate_commerce_export(config, tmp_path, commit="0" * 40)
    report = json.loads((tmp_path / "references.json").read_text())
    assert report["dangling"] == 0 == result.manifest["references"]["dangling"]
    for rule in ("warehouse_stock_count.position_id", "warehouse_stock_movement.cause_id"):
        assert report["rules"][rule]["checked"] > 0, rule
    rows = load_entities(tmp_path / c["partition"] for c in result.manifest["components"])
    assert {row["warehouse"] for row in rows[COUNT_TYPE]} == {"dc-north", "dc-west"}  # day 1
