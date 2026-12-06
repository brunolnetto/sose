"""Definition of the workforce and recruiting domain (#734).

Admitted by ``sose.examples.catalog.metric_domain_catalog()``, not by
``builtin_catalog``, which the #702 byte-identity baseline pins.
"""

from __future__ import annotations

from datetime import datetime

from sose.domain.config import DomainDefinition
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import WorkforceRecruitingConfig
from .simulation import (
    REGISTERED_ENTITY_TYPES,
    WorkforceEntities,
    build_runtime,
    reconcile_workforce,
    seed_reference,
)
from .workload import CASE_TYPE, workload_support


def _build(persistence: Persistence, config: WorkforceRecruitingConfig, now: datetime,
           tick: int, owner_id: str):
    return build_runtime(persistence, owner_id=owner_id, now=now, tick=tick,
                         step=config.tick_step, random_seed=config.random_seed)


def _seed(persistence: Persistence, config: WorkforceRecruitingConfig,
          owner_id: str) -> WorkforceEntities:
    return seed_reference(
        persistence, owner_id=owner_id, now=config.start_at,
        candidate_count=len(config.candidate_paths), role=config.role,
        department=config.department, recruiter_capacity=config.recruiter_capacity,
        interviewer_capacity=config.interviewer_capacity,
    )


def _reconcile_tick(persistence, engine, backend, config: WorkforceRecruitingConfig,
                    entities: WorkforceEntities) -> None:
    if config.auto_progress:
        reconcile_workforce(persistence, engine, backend, config, entities)


definition = DomainDefinition(
    name="workforce_recruiting",
    description="Workforce and recruiting reference domain: requisition, offer, hire, "
                "employment, absence and exit.",
    config_model=WorkforceRecruitingConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    registered_entity_types=REGISTERED_ENTITY_TYPES,
    runtime_mutable_fields=frozenset({"tick_step", "random_seed", "auto_progress"}),
    workload=workload_support,
    export_attributes=case_export_columns(CASE_TYPE),
)
