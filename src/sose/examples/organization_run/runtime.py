"""The jobs of an admitted organization on one persistence and one tick grid (#1078).

Each job is an ordinary :class:`~sose.jobs.runner.SimulationJob`. Initializing
completes the jobs' configurations from the run configuration: each takes its
derived seed; every job but the clock takes the clock's ``start_at`` and
``tick_step``; a boundary's consumer gets the configuration block that turns its
intake on (``{}`` when unset), and the contract's wiring completes the two
configurations. The jobs are initialized in the declared order.

One trigger runs the declared steps: a job's tick, trigger id
``<trigger>:<namespace>``, or a boundary's publication of its producer's durable
transitions up to the producer's logical time (ADR-0006). Every step is
idempotent and reads only durable state: a trigger retried, or the jobs rebuilt
on the same persistence after a restart, continue where the durable state
stands. No organization clock, supervisor or global transaction is created.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob

from .admission import AdmittedOrganization
from .config import OrganizationRunConfig, domain_definition
from .declaration import resolve

__all__ = ["OrganizationRuntime"]


def _simpy(at):
    return SimPyBackend(origin=at)


class OrganizationRuntime:
    """The jobs of one admitted organization, and the steps of one trigger."""

    def __init__(self, organization: AdmittedOrganization, persistence, *,
                 backend_factory: Callable[[Any], Any] = _simpy) -> None:
        self.organization, self.persistence = organization, persistence
        self._jobs = {job.id: SimulationJob(job_id=job.id, definition=domain_definition(job.domain),
                                            persistence=persistence, backend_factory=backend_factory)
                      for job in organization.declaration.job}

    @property
    def jobs(self) -> tuple[SimulationJob, ...]:
        """The jobs, in the declared order."""
        return tuple(self._jobs.values())

    def job(self, job_id: str) -> SimulationJob:
        return self._jobs[job_id]

    def configurations(self, config: OrganizationRunConfig) -> dict[str, dict[str, Any]]:
        """Every job's configuration: its section, seed, the clock's grid, intake blocks and wiring."""
        declaration = self.organization.declaration
        configs = {job.id: config.component_config(job.id) for job in declaration.job}
        jobs = declaration.jobs
        for boundary in declaration.boundary:
            block = self.organization.contracts[boundary.id].intake.get(jobs[boundary.consumer].domain)
            if block is not None:
                consumer = configs[boundary.consumer]
                consumer[block] = consumer.get(block) or {}
        for boundary in declaration.boundary:
            wire = self.organization.contracts[boundary.id].wire.get(jobs[boundary.consumer].domain)
            if wire is not None:
                resolve(wire)(configs[boundary.producer], configs[boundary.consumer],
                              producer_id=boundary.producer, consumer_id=boundary.consumer)
        clock = config.clock()
        for job_id, job_config in configs.items():
            if job_id != declaration.clock:
                job_config.update(start_at=clock.start_at, tick_step=clock.tick_step)
        return configs

    def initialize(self, config: OrganizationRunConfig) -> None:
        """Initialize every job, in the declared order; a job already initialized keeps its state."""
        configs = self.configurations(config)
        jobs = self.organization.declaration.jobs
        for job_id in self.organization.declaration.initialize_order:
            workload = jobs[job_id].workload
            extra = {"workload": dict(getattr(config, workload))} if workload else {}
            self._jobs[job_id].initialize(configs[job_id], **extra)

    def run_trigger(self, trigger_id: str) -> None:
        """One trigger: the declared ticks and publications, in order."""
        declaration = self.organization.declaration
        jobs = declaration.jobs
        for step in declaration.step:
            if step.tick is not None:
                self._jobs[step.tick].run_trigger(trigger_id=f"{trigger_id}:{jobs[step.tick].trigger}")
                continue
            publication = self.organization.publications[step.publish]
            producer = self._jobs[publication.producer_id]
            publication(self.persistence, until=producer.state().logical_time, producer=producer)
