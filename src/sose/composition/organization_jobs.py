"""Attested, independently triggered component jobs of an admitted organization (#496, P496-B).

Every ``ScheduledJob`` of an admitted ``OrganizationDefinition`` becomes its own
``SimulationJob`` behind its own job-scoped writer lease (``PersistentJobRunner``).
There is no organization-wide clock, global lock or super-StateChart: components
are triggered independently and never fence each other.

Each job's checkpoint carries an immutable ``OrganizationJobAttestation``
(organization, admitted definition fingerprint, config epoch, component, owner,
domain), written when the job is first registered. A runner with another binding,
or none, is refused, so a checkpoint can be told apart from an unrelated job that
merely reuses a declared ``job_id``.

Scope: the attestation is an identity binding written by trusted in-process code
through the job's own fenced transaction. It is not a protected writer-role/key
boundary; persistence-level authority remains #545.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sose.core.randomness import organization_component_seed
from sose.jobs.model import OrganizationJobAttestation
from sose.jobs.persistent import PersistentJobRunner
from sose.jobs.runner import SimulationJob, scheduled_trigger_id

from .organization import (
    OrganizationDefinition,
    ProcessComponent,
    ScheduledJob,
    validate_organization_admission,
)
from .physical_pools import ledger_for

if TYPE_CHECKING:
    from sose.persistence.base import Persistence


@dataclass(frozen=True, slots=True)
class AttestedComponentJob:
    """One declared job, its component, the binding it carries, and its runner."""

    scheduled: ScheduledJob
    component: ProcessComponent
    attestation: OrganizationJobAttestation
    runner: PersistentJobRunner
    seed: int | None = None

    def seeded_config(self, config=None):
        """``config`` with this component's derived seed (#943 part 2).

        Without an organization root seed (``seed`` is ``None``) the config is
        returned untouched. A ``random_seed`` the config sets explicitly wins over
        the derived seed; the seed manifest then records it as ``explicit``.
        """
        if self.seed is None:
            return config
        if config is None:
            return {"random_seed": self.seed}
        if isinstance(config, dict):
            return config if "random_seed" in config else {**config, "random_seed": self.seed}
        if "random_seed" in config.model_fields_set:
            return config
        return config.model_copy(update={"random_seed": self.seed})

    def initialize(self, config=None, **kwargs):
        """Register the job with :meth:`seeded_config` applied to ``config``."""
        return self.runner.initialize(self.seeded_config(config), **kwargs)

    def trigger_id_for(self, scheduled_for: datetime) -> str:
        """The stable trigger identity of one scheduled slot, in this job's namespace.

        ``ScheduledJob.trigger_namespace`` is unique within the admitted definition,
        so independently scheduled components never share a trigger identity.
        """
        return scheduled_trigger_id(self.scheduled.trigger_namespace, scheduled_for)

    def run_scheduled_trigger(
        self, *, scheduled_for: datetime, ticks: int | None = None, recover: bool = False,
    ):
        """Run the occurrence for one scheduled slot.

        Replaying a completed slot returns its record without running it again. A
        slot left open by a dead worker needs ``recover=True``, as for any batch.
        This is the only scheduling path for a component job: the job's own
        ``job_id``-based ``run_scheduled_trigger`` refuses attested jobs.
        """
        return self.runner.run_trigger(
            trigger_id=self.trigger_id_for(scheduled_for), ticks=ticks,
            triggered_at=scheduled_for, recover=recover,
        )


def component_job_attestation(
    definition: OrganizationDefinition,
    fingerprint: str,
    scheduled: ScheduledJob,
    component: ProcessComponent,
) -> OrganizationJobAttestation:
    """The binding a declared job's checkpoint must carry."""
    return OrganizationJobAttestation(
        organization_id=definition.organization_id,
        definition_fingerprint=fingerprint,
        config_epoch=definition.config_epoch,
        component_id=component.component_id,
        owner_id=component.owner_id,
        domain_name=component.domain,
    )


def build_attested_component_jobs(
    definition: OrganizationDefinition,
    persistence: Persistence,
    *,
    catalog,
    manifests,
    consumers,
    backend_factory: Callable,
    worker_id: str,
    ticks_per_trigger: int = 1,
    transition_authority=None,
    physical_ledger: bool = False,
    root_seed: int | None = None,
) -> tuple[AttestedComponentJob, ...]:
    """Admit ``definition``, then build one attested runner per declared job.

    A ``SimulationJob`` writes as Engine owner ``job_id``, so a declared job must use
    its component's process ``owner_id`` as its ``job_id``; otherwise the attested
    owner would not be the owner that actually writes, and the job is refused.
    ``worker_id`` names the lease holder (the process running the jobs), not an
    organizational owner. With ``transition_authority`` every job's Engine issues
    HMAC transition receipts (#545), which ``snapshot_organization`` can verify.

    ``root_seed`` (opt-in, #943 part 2) gives each job the seed
    ``organization_component_seed(root_seed, organization_id, component_id)``,
    applied by ``AttestedComponentJob.initialize``. Without it every job keeps its
    domain's default seed and nothing changes.
    """
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("worker_id must be nonempty")
    fingerprint = validate_organization_admission(
        definition, catalog=catalog, manifests=manifests, consumers=consumers,
        physical_ledger=ledger_for(persistence, physical_ledger, definition),
    )
    built = []
    for scheduled, component in _writing_owner_jobs(definition):
        attestation = component_job_attestation(definition, fingerprint, scheduled, component)
        job = SimulationJob(
            job_id=scheduled.job_id,
            definition=catalog.get(component.domain),
            persistence=persistence,
            backend_factory=backend_factory,
            ticks_per_trigger=ticks_per_trigger,
            organization_attestation=attestation,
            transition_authority=transition_authority,
        )
        built.append(AttestedComponentJob(
            scheduled=scheduled, component=component, attestation=attestation,
            runner=PersistentJobRunner(job=job, owner_id=worker_id),
            seed=_component_seed(root_seed, definition.organization_id, component.component_id),
        ))
    return tuple(built)


def _component_seed(root_seed: int | None, organization_id: str, component_id: str) -> int | None:
    if root_seed is None:
        return None
    return organization_component_seed(root_seed, organization_id, component_id)


def _writing_owner_jobs(
    definition: OrganizationDefinition,
) -> tuple[tuple[ScheduledJob, ProcessComponent], ...]:
    """Every declared job with its component, checked as a whole before any is built.

    A ``SimulationJob`` writes as Engine owner ``job_id``, so each declared job must
    use its component's process owner as ``job_id``. One misbound job refuses the
    whole assembly: no runner is built for any job (#715).
    """
    components = {component.component_id: component for component in definition.components}
    pairs = tuple(
        (scheduled, components[scheduled.component_id])
        for scheduled in sorted(definition.jobs, key=lambda item: item.job_id)
    )
    for scheduled, component in pairs:
        if scheduled.job_id != component.owner_id:
            raise ValueError(
                f"component job {scheduled.job_id!r} must use its component's process "
                f"owner {component.owner_id!r} as job_id: a SimulationJob writes as its job_id"
            )
    return pairs
