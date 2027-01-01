"""Workload mode of the MRO domain (#743, ADR-0012): a population of work orders.

Workload work orders use their own entity type and chart, so the canonical
``work_order`` reference, its chart and the frozen MRO v1 evidence stay
unchanged. The chart mirrors ``WorkOrderChart`` plus a ``pending`` pre-arrival
state left by ``arrive``. Every case:

- arrives (``pending -> planned``) at its configured logical time;
- at the ``planning`` decision, ``release_delay`` after arrival, is released or
  cancelled. This is the chart's only free branch; its weights are the canonical
  chart's ``release``/``cancel`` weights (0.98/0.02), which
  ``[domain.workload.decisions]`` may override;
- once released, is kitted with ``part_quantity`` spare parts from the durable
  ``spare_parts`` container, first come first served. On a shortage it waits for
  material and raises a ``part_demand`` whose procurement delivers its quantity
  ``part_lead_minutes`` later; ``material_ready`` follows stock, never chance;
- with parts, requests a ``technician`` and then a ``maintenance_bay``; it waits
  for resource while either is missing. ``AOG`` (aircraft on ground) orders take
  both with priority 1 and may preempt the bay of a ``ROUTINE`` order
  (priority 100), which is then interrupted, keeps its technician, and resumes
  when it gets a bay again;
- completes by a scheduled ``complete`` transition once it has been in progress
  for exactly ``repair_minutes`` in total, then releases both resources and closes.

Readiness, recovery and completion are deterministic; only ``planning`` is
sampled. Reconciler actions happen at tick boundaries, so planning, waits,
interruptions and procurement receipts are quantized by ``tick_step`` (TRD-0007
§3.4); repair completion is exact.

Maintenance demand forecasts (#756, ADR-0016) are opt-in through
``[domain.workload.forecast]``; their targets are declared in ``workload_forecast``.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.runtime import (
    ContainerDefinition,
    PreemptiveResourceDefinition,
    ResourceDefinition,
)
from sose.workload.decisions import DecisionPoint
from sose.workload.support import WorkloadSupport

from .simulation_runtime import PART_CAPACITY, build_runtime
from .workload_flow import BAY, CASE_TYPE, TECHNICIAN, reconcile_work_orders
from .workload_forecast import FORECAST_TARGETS
from .workload_parts import PART_CONTAINER


@probabilistic_transitions(
    {"release": 0.98, "cancel": 0.02},
    excluded_events={
        "arrive", "wait_for_material", "wait_for_resource", "material_ready",
        "resource_ready", "start", "interrupt", "resume", "complete", "close",
    },
)
class MROWorkloadWorkOrderChart(StateChart):
    pending = State(initial=True)
    planned = State()
    released = State()
    waiting_material = State()
    waiting_resource = State()
    in_progress = State()
    interrupted = State()
    completed = State()
    closed = State(final=True)
    cancelled = State(final=True)

    arrive = pending.to(planned)
    release = planned.to(released)
    wait_for_material = released.to(waiting_material) | waiting_resource.to(waiting_material)
    wait_for_resource = released.to(waiting_resource)
    material_ready = waiting_material.to(released)
    resource_ready = waiting_resource.to(released)
    start = released.to(in_progress)
    interrupt = in_progress.to(interrupted)
    resume = interrupted.to(in_progress)
    complete = in_progress.to(completed)
    close = completed.to(closed)
    cancel = (
        planned.to(cancelled)
        | released.to(cancelled)
        | waiting_material.to(cancelled)
        | waiting_resource.to(cancelled)
    )


# At ``planned`` both candidates are always enabled (no guards).
PLANNING = DecisionPoint("planning", frozenset({"release", "cancel"}), always_enabled=True)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    quantity = float(attributes.get("part_quantity", 1.0))
    if not 0 < quantity <= PART_CAPACITY:
        raise ValueError(f"part_quantity {quantity} must fit spare-parts capacity {PART_CAPACITY}")
    return context.entities.create(
        Entity, key=key, entity_type=CASE_TYPE, state="pending", attributes=dict(attributes),
    )


def initial_stock(config) -> float:
    """Spare parts on hand at the start: what the canonical seed stocks."""
    return config.quantity if config.auto_seed_spare_parts else 0.0


def seed(persistence, config, *, owner_id: str) -> None:
    """Define the canonical MRO resources; seed no canonical work order."""
    if config.maintenance_intake is not None:
        raise ValueError("maintenance_intake replaces the reference work order and runs without a workload")
    _, engine = build_runtime(persistence, owner_id=owner_id, now=config.start_at)
    with persistence.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition(TECHNICIAN, capacity=config.technician_capacity))
    engine.preemptive_resources.define(
        PreemptiveResourceDefinition(BAY, capacity=config.maintenance_bay_capacity)
    )
    engine.containers.define(
        ContainerDefinition(PART_CONTAINER, capacity=PART_CAPACITY, initial=initial_stock(config))
    )


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    reconcile_work_orders(persistence, engine, backend, config, run, planning=PLANNING.name)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, MROWorkloadWorkOrderChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "priority": frozenset({"categorical", "constant"}),
        "repair_minutes": frozenset({"uniform", "constant"}),
        "part_quantity": frozenset({"categorical", "constant"}),
        "part_lead_minutes": frozenset({"uniform", "constant"}),
    },
    seed=seed,
    decision_points={PLANNING.name: PLANNING},
    # Opt-in maintenance demand forecasts (#756): see ``workload_forecast``.
    forecast_targets=FORECAST_TARGETS,
)
