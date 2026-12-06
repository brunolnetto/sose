"""Executable ``DomainDefinition`` of the Sales Pipeline reference domain (#732).

It is admitted by ``sose.examples.catalog.metric_domain_catalog``, not by
``builtin_catalog``: the builtin catalog is pinned domain-for-domain by the
canonical byte-identity baseline (#702), which only a reviewed decision may
regenerate.

Workload mode (ADR-0012) is opt-in through ``workload``: a job initialized
without a workload runs the canonical reference unchanged.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.randomness import CounterRandomSource
from sose.core.scheduler import Scheduler
from sose.domain.config import DomainDefinition
from sose.persistence.base import Persistence

from .config import SalesPipelineConfig
from .entities import ENTITY_TYPES, build_registry
from .reconcile import reconcile, seed
from .vocabulary import DOMAIN_NAME
from .workload import workload_support


def build_runtime(persistence: Persistence, config: SalesPipelineConfig, now: datetime,
                  tick: int, owner_id: str) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=config.tick_step, tick=tick),
        random=CounterRandomSource(root_seed=config.random_seed),
        scheduler=Scheduler(),
    )
    engine = Engine(context=context, registry=build_registry(), persistence=persistence,
                    owner_id=owner_id)
    return context, engine


definition = DomainDefinition(
    name=DOMAIN_NAME,
    description="Sales Pipeline reference domain: leads, opportunities, contracts, quotas.",
    config_model=SalesPipelineConfig,
    build_runtime=build_runtime,
    seed=seed,
    reconcile_tick=reconcile,
    registered_entity_types=ENTITY_TYPES,
    workload=workload_support,
)
