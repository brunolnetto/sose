"""Executable ``DomainDefinition`` of Fleet Management (#772).

It is not registered in any catalog yet: the builtin catalog is pinned by the
canonical byte-identity baseline (#702). Callers build a ``SimulationJob`` from
``definition`` directly; ``export.export_fleet_dataset`` exports a run (#777), and the
declared ``export_attributes`` give its canonical entity datasets stable columns.

- **Canonical mode** (no workload): the job records the population (#771) at
  ``start_at`` and nothing else happens on its ticks. Fleet has no frozen canonical
  reference; this mode exists so that workload mode is strictly opt-in.
- **Workload mode** (``[domain.workload]``): trip requests arrive and are served by
  the population, see ``workload.py``.

The runtime is one ``Engine`` on the composed registry (Fleet plus MRO's charts,
``build_composed_registry``), as in the integrated scenarios (#769), with a
``CounterRandomSource`` seeded by ``random_seed``, the dataset seed. The sampled
branches are keyed by the tick (#761), so no configuration field is runtime
mutable: a new seed or tick step is a new job.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.config import DomainDefinition
from sose.domain.registry import EntityType
from sose.examples.mro.statecharts import PartDemandChart, WorkOrderChart

from .domain_config import FleetDomainConfig
from .export_schemas import EXPORT_ATTRIBUTES
from .identity import DOMAIN_NAME
from .maintenance import PART_DEMAND_TYPE, WORK_ORDER_TYPE, build_composed_registry
from .statecharts import AssignmentChart, TripChart, VehicleChart
from .workload import seed, workload_support

ENTITY_TYPES = (
    EntityType("fleet_vehicle", VehicleChart),
    EntityType("fleet_assignment", AssignmentChart),
    EntityType("fleet_trip", TripChart),
    EntityType(WORK_ORDER_TYPE, WorkOrderChart),
    EntityType(PART_DEMAND_TYPE, PartDemandChart),
)


def build_runtime(persistence: Any, config: FleetDomainConfig, now: datetime, tick: int,
                  owner_id: str) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=config.tick_step, tick=tick),
        random=CounterRandomSource(root_seed=config.random_seed),
        scheduler=Scheduler(),
    )
    engine = Engine(context=context, registry=build_composed_registry(),
                    persistence=persistence, owner_id=owner_id)
    return context, engine


definition: DomainDefinition[FleetDomainConfig, None] = DomainDefinition(
    name=DOMAIN_NAME,
    description="Fleet Management: a multi-tenant population serving seeded trip demand.",
    config_model=FleetDomainConfig,
    build_runtime=build_runtime,
    seed=seed,
    registered_entity_types=ENTITY_TYPES,
    runtime_mutable_fields=frozenset(),
    workload=workload_support,
    export_attributes=EXPORT_ATTRIBUTES,
)
