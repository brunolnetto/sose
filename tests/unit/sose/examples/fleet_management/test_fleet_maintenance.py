"""Fleet maintenance composed with MRO (#768): association, checks and composition.

The integration tests run the composition on every adapter; these cover the rules on
memory. Every state change goes through the real charts and the real ``Engine``.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from statemachine import StateChart

import sose.examples.fleet_management as fleet
from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.examples.fleet_management import maintenance_lifecycle as lifecycle
from sose.examples.fleet_management.assignment_lifecycle import dispatch_vehicle_event
from sose.examples.fleet_management.factories import fixture_population, persist_population
from sose.examples.fleet_management.identity import maintenance_id
from sose.examples.fleet_management.maintenance import (
    MAINTENANCE_TYPE,
    FleetMaintenance,
    FleetMaintenanceError,
    MaintenanceWindow,
    as_maintenance,
    build_composed_registry,
    link_of_work_order,
    maintenance_links,
    validate_maintenance,
    window_at,
    windows,
    work_order_state,
)
from sose.examples.mro.entities import WorkOrder
from sose.examples.mro.statecharts import PartDemandChart, WorkOrderChart
from sose.persistence.memory import MemoryPersistence

ROOT = Path(__file__).resolve().parents[5]
DOC = ROOT / "docs/examples/fleet-management/maintenance.md"
START = datetime(2026, 3, 1, 8, tzinfo=UTC)


@pytest.fixture
def run():
    store = MemoryPersistence()
    config, population = fixture_population(768, tenants=1, vehicles_per_fleet=2)
    persist_population(store, population, START)
    context = SimulationContext(clock=SimulationClock(now=START, step=timedelta(hours=1)),
                                random=CounterRandomSource(config.seed), scheduler=Scheduler())
    engine = Engine(context=context, registry=build_composed_registry(), persistence=store,
                    owner_id="fleet-maintenance")
    vehicles = [v.entity_id for v in population.tenants[0].vehicles]
    return engine, store, [store.entity("fleet_vehicle", v) for v in vehicles]


def _mro(engine, entity_type: str, entity_id: str, *events: str) -> None:
    for event in events:
        target = engine.persistence.entity(entity_type, entity_id)
        engine.dispatch(engine.context.commands.create(event, target=target))


def _link(**attributes) -> FleetMaintenance:
    values = {"tenant_id": "t", "ordinal": 0, "vehicle_id": "v", "work_order_id": "wo",
              "reason": "scheduled", "window": 0, **attributes}
    return FleetMaintenance(id=maintenance_id("v", values["ordinal"]), attributes=values,
                            created_at=START, updated_at=START)


# --- composition: MRO's charts, not a copy ---------------------------------------------


def test_the_composed_registry_uses_mros_own_charts() -> None:
    registry = build_composed_registry()
    assert registry.get("work_order").chart_factory is WorkOrderChart
    assert registry.get("part_demand").chart_factory is PartDemandChart
    assert registry.supports("fleet_vehicle")


def test_no_fleet_module_defines_a_work_order_or_part_demand_chart() -> None:
    mro = [{state.id for state in chart.states} for chart in (WorkOrderChart, PartDemandChart)]
    for module in pkgutil.iter_modules(fleet.__path__):
        loaded = importlib.import_module(f"{fleet.__name__}.{module.name}")
        for _, chart in inspect.getmembers(loaded, inspect.isclass):
            if issubclass(chart, StateChart) and chart.__module__ == loaded.__name__:
                assert {state.id for state in chart.states} not in mro, chart


# --- the association record -------------------------------------------------------------


def test_an_association_validates_and_converts() -> None:
    link = _link(part_demand_id="pd")
    assert validate_maintenance(link) is link
    assert (link.vehicle_id, link.work_order_id, link.part_demand_id, link.reason,
            link.window) == ("v", "wo", "pd", "scheduled", 0)
    plain = Entity(id=link.id, entity_type=MAINTENANCE_TYPE, attributes=dict(link.attributes))
    assert type(as_maintenance(plain)) is FleetMaintenance
    assert _link().part_demand_id is None


@pytest.mark.parametrize(("change", "message"), [
    ({"reason": "whim"}, "invalid attributes"),
    ({"window": -1}, "invalid attributes"),
    ({"state": "open"}, "no lifecycle state"),
    ({"id": "other"}, "does not recompute"),
])
def test_a_bad_association_is_refused(change, message) -> None:
    link = _link(**{k: v for k, v in change.items() if k not in {"state", "id"}})
    for name in ("state", "id"):
        if name in change:
            setattr(link, name, change[name])
    with pytest.raises(FleetMaintenanceError, match=message):
        validate_maintenance(link)


def test_only_an_association_is_typed_as_one() -> None:
    with pytest.raises(FleetMaintenanceError, match="is not fleet_maintenance"):
        as_maintenance(Entity(id="x", entity_type="work_order"))


def test_identity_is_scoped_by_vehicle_and_ordinal() -> None:
    assert maintenance_id("v", 0) != maintenance_id("v", 1) != maintenance_id("w", 1)
    with pytest.raises(ValueError, match="ordinal"):
        maintenance_id("v", -1)


def test_a_window_is_half_open() -> None:
    window = MaintenanceWindow("v", 0, START, START + timedelta(hours=1), ())
    assert window.contains(START) and not window.contains(START + timedelta(hours=1))
    assert MaintenanceWindow("v", 0, START, None, ()).contains(START + timedelta(days=9))


# --- taking a vehicle to MRO ------------------------------------------------------------


def test_raising_records_mro_entities_and_takes_the_vehicle_out(run) -> None:
    engine, store, vehicles = run
    link = lifecycle.raise_work_order(engine, vehicles[0], ordinal=0, priority="LOW",
                                      part_sku="filter-1", quantity=2.0)
    work_order = store.entity("work_order", link.work_order_id)
    demand = store.entity("part_demand", link.part_demand_id)
    assert (work_order.state, dict(work_order.attributes)) == (
        "planned", {"priority": "LOW", "part_sku": "filter-1", "quantity": 2.0})
    assert (demand.state, dict(demand.attributes)) == ("open", {"sku": "filter-1", "quantity": 2.0})
    assert store.entity("fleet_vehicle", vehicles[0].id).state == "under_maintenance"
    assert maintenance_links(store, vehicles[0]) == (link,)
    assert maintenance_links(store, vehicles[1]) == ()
    assert link_of_work_order(store, link.work_order_id) == link
    assert link_of_work_order(store, "unknown") is None
    assert work_order_state(store, link) == "planned"
    assert window_at(store, vehicles[0], START - timedelta(hours=1)) is None
    (window,) = windows(store, vehicles[0])
    assert window.end is None and window.work_order_ids == (link.work_order_id,)


def test_a_vehicle_that_cannot_go_to_the_workshop_is_refused(run) -> None:
    engine, store, vehicles = run
    with pytest.raises(FleetMaintenanceError, match="not a maintenance reason"):
        lifecycle.raise_work_order(engine, vehicles[0], ordinal=0, reason="whim")
    with pytest.raises(FleetMaintenanceError, match="under maintenance"):
        lifecycle.raise_work_order(engine, vehicles[0], ordinal=0, reason="fault")
    dispatch_vehicle_event(engine, vehicles[0], "report_fault")
    with pytest.raises(FleetMaintenanceError, match="in service and idle"):
        lifecycle.raise_work_order(engine, vehicles[0], ordinal=0)
    with pytest.raises(FleetMaintenanceError, match="not maintained by Fleet"):
        lifecycle.raise_work_order(engine, Entity(id="x", entity_type="fleet_driver"), ordinal=0)
    with pytest.raises(FleetMaintenanceError, match="is not recorded"):
        lifecycle.raise_work_order(engine, Entity(id="x", entity_type="fleet_vehicle"), ordinal=0)
    assert not [e for e in store.entities() if e.entity_type in {MAINTENANCE_TYPE, "work_order"}]


def test_a_work_order_that_is_unknown_or_settled_cannot_be_linked(run) -> None:
    engine, store, vehicles = run
    with pytest.raises(FleetMaintenanceError, match="is not recorded"):
        lifecycle.link_work_order(engine, vehicles[0], "missing", ordinal=0)
    unlinked = engine.context.entities.create(WorkOrder, key=("mro", "wo-x"), state="planned")
    with store.transaction() as uow:
        uow.save_entity(unlinked)
    _mro(engine, "work_order", unlinked.id, "cancel")
    with pytest.raises(FleetMaintenanceError, match="already cancelled"):
        lifecycle.link_work_order(engine, vehicles[0], unlinked.id, ordinal=0)
    link = lifecycle.raise_work_order(engine, vehicles[0], ordinal=0)
    with pytest.raises(FleetMaintenanceError, match="associated with vehicle"):
        lifecycle.link_work_order(engine, vehicles[1], link.work_order_id, ordinal=0)


def test_a_done_work_order_must_be_reconciled_before_another(run) -> None:
    engine, _, vehicles = run
    link = lifecycle.raise_work_order(engine, vehicles[0], ordinal=0)
    _mro(engine, "work_order", link.work_order_id, "release", "start", "complete")
    with pytest.raises(FleetMaintenanceError, match=r"already has work order .* \(completed\)"):
        lifecycle.raise_work_order(engine, vehicles[0], ordinal=1)
    assert lifecycle.reconcile_maintenance(engine, vehicles[0]) == lifecycle.RETURNED
    # The old window's association does not block the next visit.
    second = lifecycle.raise_work_order(engine, vehicles[0], ordinal=1)
    lifecycle.raise_work_order(engine, vehicles[1], ordinal=0)
    assert second.window == 1
    assert lifecycle.reconcile_maintenance(engine, vehicles[0]) == lifecycle.WAITING
    _mro(engine, "work_order", second.work_order_id, "cancel")
    third = lifecycle.raise_work_order(engine, vehicles[0], ordinal=2)
    assert third.window == 1


def test_a_missing_work_order_is_reported(run) -> None:
    _, store, _ = run
    with pytest.raises(FleetMaintenanceError, match="is not recorded"):
        work_order_state(store, _link(work_order_id="gone"))


# --- documentation ----------------------------------------------------------------------


def test_the_composition_is_documented() -> None:
    text = DOC.read_text(encoding="utf-8")
    for heading in ("## 1. Ownership", "## 2. The association", "## 3. Taking a vehicle to MRO",
                    "## 4. Returning to service", "## 5. Unavailability windows",
                    "## 6. Durability, replay and restart", "## 7. Dependencies",
                    "## 8. MRO gaps and limitations"):
        assert heading in text, heading
    for name in ("raise_work_order", "link_work_order", "reconcile_maintenance",
                 "build_composed_registry", "windows", "FLEET-R5", "FLEET-X4"):
        assert name in text, name
    spec = (ROOT / "docs/examples/fleet-management/specification.md").read_text(encoding="utf-8")
    assert "[maintenance.md](maintenance.md)" in spec
    readme = (ROOT / "docs/examples/fleet-management/README.md").read_text(encoding="utf-8")
    assert "[maintenance.md](maintenance.md) | #768" in readme
