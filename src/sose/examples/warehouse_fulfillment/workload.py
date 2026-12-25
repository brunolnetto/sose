"""Workload mode of Warehouse Fulfillment (#744, ADR-0012): a population of orders.

Workload orders use their own entity type and chart, so the canonical
``warehouse_fulfillment_order`` reference and its bytes stay unchanged. Every
order:

- arrives (``pending -> requested``) at its configured logical time and, when it
  declares ``promise_hours``, carries ``promised_by = arrived_at + promise_hours``;
- is allocated from the workload's inventory lots (``workload_stock``): stock is
  a constraint, so an order is allocated in full, in part (the rest is short) or,
  with nothing available, stocked out. None of this is sampled;
- at the ``confirmation`` decision, is confirmed or cancelled by the customer; a
  cancellation releases its allocations;
- is picked, packed and shipped. Each stage queues for a finite resource of the
  domain (``fulfillment_picker``, ``packing_station``, ``shipping_dock``, with the
  canonical capacities), starts when the resource is granted and ends by a
  transition scheduled exactly ``<stage>_minutes`` later (the canonical
  ``<stage>_duration`` when the attribute is not configured). The resource is
  released at the next reconciliation, so reservations are quantized by
  ``tick_step`` (TRD-0007 §3.4); their intervals are stored on the order.

``confirmation`` is the only sampled decision (#698), with the explicit model
weights below, which ``[domain.workload.decisions]`` may override.

Demand forecasts (#755, ADR-0016) are opt-in through ``[domain.workload.forecast]``.
The demand signal is the customer order stream itself: an order's arrival and its
requested ``units``, which no stock, cancellation or capacity outcome changes.
Shipped units are not demand: they are censored by stock-outs and cancellations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.entity_reads import entity_reads_of
from sose.core.runtime import ResourceDefinition
from sose.workload.decisions import DecisionPoint
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.forecast_target import ForecastTarget
from sose.workload.support import WorkloadSupport

from . import workload_stock as stock
from .records import PACKING_RESOURCE, PICKER_RESOURCE, SHIPPING_RESOURCE, build_runtime

CASE_TYPE = "warehouse_workload_order"
TERMINAL_STATES = frozenset({"shipped", "cancelled", "stocked_out"})


@probabilistic_transitions(
    {"confirm": 0.9, "cancel": 0.1},
    excluded_events={"arrive", "allocate", "stock_out", "start_pick", "pick", "start_pack", "pack",
                     "start_ship", "ship"},
)
class WarehouseWorkloadOrderChart(StateChart):
    pending = State(initial=True)
    requested = State()
    allocated = State()
    confirmed = State()
    picking = State()
    picked = State()
    packing = State()
    packed = State()
    loading = State()
    shipped = State(final=True)
    cancelled = State(final=True)
    stocked_out = State(final=True)

    arrive = pending.to(requested)
    allocate = requested.to(allocated)
    stock_out = requested.to(stocked_out)
    confirm = allocated.to(confirmed)
    cancel = allocated.to(cancelled)
    start_pick = confirmed.to(picking)
    pick = picking.to(picked)
    start_pack = picked.to(packing)
    pack = packing.to(packed)
    start_ship = packed.to(loading)
    ship = loading.to(shipped)


CONFIRMATION = DecisionPoint("confirmation", frozenset({"confirm", "cancel"}), always_enabled=True)


@dataclass(frozen=True, slots=True)
class Stage:
    name: str
    resource: str
    ready: str
    start: str
    working: str
    end: str
    done: str
    config_duration: str


STAGES = (
    Stage("pick", PICKER_RESOURCE, "confirmed", "start_pick", "picking", "pick", "picked", "pick_duration"),
    Stage("pack", PACKING_RESOURCE, "picked", "start_pack", "packing", "pack", "packed", "pack_duration"),
    Stage("ship", SHIPPING_RESOURCE, "packed", "start_ship", "loading", "ship", "shipped", "ship_duration"),
)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    values = dict(attributes)
    if "promise_hours" in values:
        promised_by = arrived_at + timedelta(hours=float(values["promise_hours"]))
        values["promised_by"] = promised_by.isoformat()
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending", attributes=values)


def seed(persistence, config, *, owner_id: str) -> None:
    if config.storefront_intake is not None:
        raise ValueError("storefront_intake replaces the workload's own order arrivals; "
                         "run it without a workload")
    context, _ = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    with persistence.transaction() as uow:
        for lot in stock.seed_lots(context, config):
            uow.save_entity(lot)
        for name, capacity in ((PICKER_RESOURCE, config.picker_capacity),
                               (PACKING_RESOURCE, config.packing_station_capacity),
                               (SHIPPING_RESOURCE, config.shipping_dock_capacity)):
            uow.save_resource_definition(ResourceDefinition(name, capacity=capacity))


def request_id(resource: str, case_id: str) -> str:
    return f"warehouse-workload:{resource}:{case_id}"


def stage_duration(case, stage: Stage, config) -> timedelta:
    minutes = case.attributes.get(f"{stage.name}_minutes")
    return getattr(config, stage.config_duration) if minutes is None else timedelta(minutes=float(minutes))


def is_settled(case) -> bool:
    """Terminal, with its stock and resources settled."""
    return (case.state == "stocked_out"
            or (case.state == "cancelled" and bool(case.attributes.get("stock_released")))
            or (case.state == "shipped" and case.attributes.get("ship_released_at") is not None))


def _dispatch(engine, case, event: str) -> None:
    command = engine.context.commands.create(
        event, target=case, correlation_id=case.id, key=("warehouse-workload", case.id, event),
    )
    engine.dispatch(command)


def _save(persistence, case) -> None:
    with persistence.transaction() as uow:
        uow.save_entity(case)


def _open_cases(persistence, engine, run) -> list[Entity]:
    """Every created order that is not yet settled, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = []
    for index in range(created):
        identity = workload_case_id(engine.owner_id, run.domain, run.spec, run.support, index)
        case = persistence.entity(CASE_TYPE, identity)
        if case is not None and case.state != "pending" and not is_settled(case):
            cases.append(case)
    return cases


def _release(persistence, engine, backend, case, stage: Stage) -> None:
    """End the stage's reservation and record when it ended."""
    persistence = entity_reads_of(persistence)
    if stage.name == "pick":
        stock.consume_picked(persistence, engine, case)
    elif stage.name == "ship":
        stock.ship_allocations(persistence, engine, case)
    engine.resources.withdraw(backend, request_id(stage.resource, case.id))
    case = persistence.entity(CASE_TYPE, case.id)
    case.attributes[f"{stage.name}_released_at"] = engine.context.clock.now.isoformat()
    _save(persistence, case)


def _finish(persistence, engine, backend, case) -> None:
    """Free the resources of stages that ended, so waiting orders get them this tick."""
    for stage in STAGES:
        if case.state == stage.done and case.attributes.get(f"{stage.name}_released_at") is None:
            _release(persistence, engine, backend, case, stage)
            return


def _start(persistence, engine, backend, case, stage: Stage, config):
    """Queue the order for the stage's resource; start the stage once it is granted."""
    persistence = entity_reads_of(persistence)
    if case.state == stage.ready:
        granted = engine.resources.ensure_requested(
            backend, resource_name=stage.resource, request_id=request_id(stage.resource, case.id),
            requested_at=backend.now,
        )
        if granted is None:
            return case
        now = engine.context.clock.now
        case.attributes.update({
            f"{stage.name}_acquired_at": granted.acquired_at.isoformat(),
            f"{stage.name}_due_at": (now + stage_duration(case, stage, config)).isoformat(),
        })
        _save(persistence, case)
        _dispatch(engine, case, stage.start)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == stage.working and not engine.scheduler.find_pending(
        entity_type=CASE_TYPE, entity_id=case.id, name=stage.end,
    ):
        due_at = datetime.fromisoformat(case.attributes[f"{stage.name}_due_at"])
        command = engine.context.commands.create(
            stage.end, target=case, due_at=due_at, correlation_id=case.id,
            key=("warehouse-workload", case.id, stage.end),
        )
        engine.context.schedules.at(due_at, command=command)
    return case


def _advance(persistence, engine, backend, case, config, run) -> None:
    persistence = entity_reads_of(persistence)
    if case.state == "requested":
        event = stock.allocate(persistence, engine, case, allow_substitute=config.allow_substitute,
                               default_units=config.requested_quantity)
        _dispatch(engine, case, event)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "allocated":
        run.decide(engine, case, CONFIRMATION.name, visit=case.version)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "cancelled":
        stock.release_cancelled(persistence, engine, case)
        return
    for stage in STAGES:
        case = _start(persistence, engine, backend, case, stage, config)


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open order: free ended stages, then allocate, decide and queue."""
    persistence = entity_reads_of(persistence)
    cases = _open_cases(persistence, engine, run)
    for case in cases:
        _finish(persistence, engine, backend, case)
    for case in cases:
        case = persistence.entity(CASE_TYPE, case.id)
        if not is_settled(case):
            _advance(persistence, engine, backend, case, config, run)


def requested_units(case, config) -> float:
    """Units the customer requested; the canonical ``requested_quantity`` when not drawn."""
    return float(case.attributes.get("units", config.requested_quantity))


ORDERS_REQUESTED = ForecastTarget(
    name="warehouse_fulfillment.orders_requested", unit="orders",
    history_source=f"{CASE_TYPE} arrivals: count of orders whose arrived_at is in the bucket",
    demand=lambda case, config: 1.0, poisson_counts=True,
)
UNITS_REQUESTED = ForecastTarget(
    name="warehouse_fulfillment.units_requested", unit="units",
    history_source=(f"{CASE_TYPE} arrivals: sum of requested units (attribute units, default "
                    "requested_quantity) of orders whose arrived_at is in the bucket"),
    demand=requested_units,
)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, WarehouseWorkloadOrderChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "units": frozenset({"categorical", "constant", "uniform"}),
        "promise_hours": frozenset({"uniform", "constant"}),
        "pick_minutes": frozenset({"uniform", "constant"}),
        "pack_minutes": frozenset({"uniform", "constant"}),
        "ship_minutes": frozenset({"uniform", "constant"}),
    },
    seed=seed,
    decision_points={CONFIRMATION.name: CONFIRMATION},
    forecast_targets={target.name: target for target in (ORDERS_REQUESTED, UNITS_REQUESTED)},
)
