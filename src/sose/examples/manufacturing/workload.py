"""Workload mode of the Manufacturing domain (#742, ADR-0012): a population of production orders.

Workload orders use their own entity type and chart, so the canonical
``production_order`` reference, its chart and the frozen v1 evidence stay
byte-identical. The workload chart is the canonical ``ProductionOrderChart``
plus a ``pending`` pre-arrival state left by ``arrive``; it adds no state, event
or edge to the production process. Every order:

- arrives (``pending -> planned``) at its configured logical time;
- at the ``release`` decision is released or cancelled (``planned`` enables
  both);
- once released, queues for the ``machine`` and then the ``operator``. They are
  finite resources of the durable resource manager with the canonical topology's
  capacity of one each, and they are acquired in that fixed order so that no
  order holds an operator while it waits for a machine;
- when both are held, has its ``quantity`` of raw material issued from the
  durable ``raw_material`` container and begins setup. If the stock cannot cover
  the order it releases both and waits for material (``wait_for_material``)
  instead: a readiness constraint, never a sampled decision. Workload mode does
  not replenish stock, so the level only falls and a waiting order stays waiting
  (``material_ready`` is never taken);
- once its ``setup_minutes`` have elapsed, at the ``setup`` decision, starts
  production or breaks down. A broken-down machine stays with its order and is
  repaired by a scheduled ``repair`` exactly ``repair_minutes`` later, after
  which setup is repeated;
- produces for ``production_minutes`` and enters inspection by a scheduled
  ``begin_inspection`` at exactly that time; the machine and the operator are
  released at the next tick boundary;
- at the ``inspection`` decision, is completed (its quantity is put into the
  durable ``finished_goods`` container) or put on quality hold. A held order is
  sent to rework, queues for the machine and the operator again and is
  reprocessed for ``rework_minutes`` without issuing raw material again.

``release``, ``setup`` and ``inspection`` are sampled decisions (#698) with the
explicit model weights below (model parameters, not empirical frequencies),
which ``[domain.workload.decisions]`` may override. Every other transition is
deterministic. Reconciler actions happen at tick boundaries, so waits, decision
times and resource holds are quantized by ``tick_step`` (TRD-0007 §3.4).
"""

from __future__ import annotations

from sose.api import Entity, EntityType
from sose.core.runtime import ContainerDefinition, ResourceDefinition
from sose.core.runtime_containers import ContainerState
from sose.workload.support import WorkloadSupport

from .simulation_runtime import FINISHED_CAPACITY, MATERIAL_CAPACITY, SKU
from .workload_chart import (
    CASE_TYPE,
    FINISHED_GOODS,
    INSPECTION,
    MACHINE,
    MACHINE_CAPACITY,
    OPERATOR,
    OPERATOR_CAPACITY,
    RAW_MATERIAL,
    RAW_MATERIAL_STOCK,
    RELEASE,
    SETUP,
    ManufacturingWorkloadOrderChart,
)
from .workload_flow import DURATIONS, reconcile_cases

_POSITIVE = ("quantity",)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    for name in _POSITIVE:
        if name in attributes and not float(attributes[name]) > 0:
            raise ValueError(f"workload order {index}: {name} must be > 0")
    for name in DURATIONS:
        if name in attributes and float(attributes[name]) < 0:
            raise ValueError(f"workload order {index}: {name} must be >= 0")
    return context.entities.create(
        Entity, key=key, entity_type=CASE_TYPE, state="pending",
        attributes={"sku": SKU, **attributes},
    )


def seed(persistence, config, *, owner_id: str) -> None:
    """Define the finite resources and the material containers; seed no order."""
    if config.purchasing is not None:
        raise ValueError("purchasing buys the reference order's material and runs without a workload")
    containers = (
        ContainerDefinition(RAW_MATERIAL, capacity=MATERIAL_CAPACITY, initial=RAW_MATERIAL_STOCK),
        ContainerDefinition(FINISHED_GOODS, capacity=FINISHED_CAPACITY, initial=0.0),
    )
    with persistence.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition(MACHINE, capacity=MACHINE_CAPACITY))
        uow.save_resource_definition(ResourceDefinition(OPERATOR, capacity=OPERATOR_CAPACITY))
        for definition in containers:
            uow.save_container_definition(definition)
            uow.save_container_state(ContainerState(definition.name, level=definition.initial))


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, ManufacturingWorkloadOrderChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "quantity": frozenset({"uniform", "constant"}),
        **{name: frozenset({"uniform", "constant"}) for name in DURATIONS},
    },
    seed=seed,
    decision_points={RELEASE.name: RELEASE, SETUP.name: SETUP, INSPECTION.name: INSPECTION},
)
