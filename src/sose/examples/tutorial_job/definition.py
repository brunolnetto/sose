from __future__ import annotations

from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.config import DomainDefinition
from sose.export.attributes import AttributeColumn
from sose.persistence.base import Persistence
from sose.workload.support import case_export_columns

from .config import TutorialJobConfig
from .simulation import (
    build_runtime,
    seed_job,
    start_and_schedule_completion,
)
from .workload import CASE_TYPE, workload_support


def _build(
    persistence: Persistence,
    config: TutorialJobConfig,
    now: datetime,
    tick: int,
    owner_id: str,
):
    return build_runtime(
        persistence, owner_id=owner_id,
        now=now,
        tick=tick,
        step=config.tick_step,
        random_seed=config.random_seed,
    )


def _seed(persistence: Persistence, config: TutorialJobConfig, owner_id: str):
    return seed_job(persistence, owner_id=owner_id, job_key=config.job_key)


def _reconcile_tick(
    persistence: Persistence,
    engine,
    backend,
    config: TutorialJobConfig,
    job,
) -> None:
    persistence = entity_reads_of(persistence)
    if not config.auto_complete:
        return
    current = persistence.entity("tutorial_job", job.id)
    if current is None or current.state not in {"queued", "running"}:
        return
    start_and_schedule_completion(
        persistence,
        engine,
        job_id=job.id,
        complete_at=config.start_at + config.complete_after,
    )


definition = DomainDefinition(
    name="tutorial_job",
    description="Minimal queued -> running -> completed durable tutorial domain.",
    config_model=TutorialJobConfig,
    build_runtime=_build,
    seed=_seed,
    reconcile_tick=_reconcile_tick,
    runtime_mutable_fields=frozenset(["tick_step", "random_seed", "auto_complete"]),
    workload=workload_support,
    export_attributes=(
        AttributeColumn("tutorial_job", "job_key", "string"),
        AttributeColumn(CASE_TYPE, "job_key", "string"),
        *case_export_columns(CASE_TYPE),
    ),
)
