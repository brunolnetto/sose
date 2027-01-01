"""Executable ``DomainDefinition`` of the Audit, CAPA and complaints reference domain (#738).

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
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence

from .config import AuditCapaComplaintsConfig
from .entities import ENTITY_TYPES, build_registry
from .reconcile import reconcile, seed
from .vocabulary import DOMAIN_NAME
from .workload import workload_support
from .workload_chart import CASE_TYPE

# Workload complaint columns, declared in the order inference gave them, so a cut that
# exported before keeps its columns: ``capa_id`` is null on every complaint of an early
# cut, which inference cannot type (#1068). ``action`` and ``capa_id`` are carried only by
# complaints that reached the decision or their root cause.
EXPORT_ATTRIBUTES = (
    AttributeColumn(CASE_TYPE, "action", "string", nullable=True, value_kind="category",
                    meaning="raise_capa or correct, the action chosen for a substantiated complaint",
                    emit="when_observed"),
    AttributeColumn(CASE_TYPE, "arrived_at", "string", value_kind="text",
                    meaning="Logical arrival time of the case (ISO 8601 text)"),
    AttributeColumn(CASE_TYPE, "capa_id", "string", nullable=True, value_kind="identifier",
                    meaning="CAPA raised for the complaint's root cause; null when none was",
                    emit="when_observed"),
)


def build_runtime(persistence: Persistence, config: AuditCapaComplaintsConfig, now: datetime,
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
    description="Audit, CAPA and complaints reference domain: internal audits and their "
                "findings, customer complaints, corrective and preventive actions and a "
                "finite pool of quality engineers.",
    config_model=AuditCapaComplaintsConfig,
    build_runtime=build_runtime,
    seed=seed,
    reconcile_tick=reconcile,
    registered_entity_types=ENTITY_TYPES,
    workload=workload_support,
    export_attributes=EXPORT_ATTRIBUTES,
)
