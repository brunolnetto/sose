"""A composed organization whose order_to_cash and workforce_recruiting jobs share one owner (#964).

The definition goes through the existing composition and admission rules
(``build_attested_component_jobs`` runs ``validate_organization_admission``), so
each job's checkpoint carries its ``OrganizationJobAttestation``. Every input is
shipped: ``order_to_cash`` from ``builtin_catalog`` (it declares its registered
charts), ``workforce_recruiting`` from ``metric_domain_catalog`` with its audited
PC5 process manifest. That domain stays out of ``builtin_catalog`` and
``builtin_process_manifests``, which the #702 byte-identity baseline pins, so the
admission catalog and manifests add it here, unchanged.
"""

from __future__ import annotations

from types import SimpleNamespace

from sose.backends.simpy import SimPyBackend
from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import OrganizationDefinition, ProcessComponent, ScheduledJob
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.domain.config import DomainCatalog
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.process_manifest import builtin_process_manifests
from sose.examples.workforce_recruiting.process_audit import process_manifest as workforce_manifest
from sose.jobs.model import OrganizationJobAttestation
from tests.support.unit_economics import START, TICKS

ORGANIZATION, OTHER_ORGANIZATION = "org:acme", "org:other"
SELLER, PEOPLE, OTHER_PEOPLE = "acme:o2c", "acme:people", "other:people"


def catalog() -> DomainCatalog:
    domains = DomainCatalog()
    domains.register(builtin_catalog().get("order_to_cash"))
    domains.register(metric_domain_catalog().get("workforce_recruiting"))
    return domains


def admission() -> dict:
    manifests = {**builtin_process_manifests(), "workforce_recruiting": workforce_manifest()}
    return {"catalog": catalog(), "manifests": manifests, "consumers": BoundaryConsumerRegistry()}


def definition() -> OrganizationDefinition:
    """Revenue (order_to_cash) and workforce under one owner: the organization."""
    return OrganizationDefinition(
        organization_id=ORGANIZATION, version=1,
        components=(ProcessComponent("o2c", "order_to_cash", SELLER, ("SalesOrderChart",)),
                    ProcessComponent("people", "workforce_recruiting", PEOPLE, ("EmployeeChart",))),
        jobs=(ScheduledJob(SELLER, "o2c", "trigger:o2c"),
              ScheduledJob(PEOPLE, "people", "trigger:people")))


def other_definition() -> OrganizationDefinition:
    """A workforce of another organization."""
    return OrganizationDefinition(
        organization_id=OTHER_ORGANIZATION, version=1,
        components=(ProcessComponent("people", "workforce_recruiting", OTHER_PEOPLE,
                                     ("EmployeeChart",)),),
        jobs=(ScheduledJob(OTHER_PEOPLE, "people", "trigger:people"),))


def _jobs(spec: OrganizationDefinition, store) -> dict:
    jobs = build_attested_component_jobs(spec, store, worker_id="worker-1",
                                         backend_factory=lambda at: SimPyBackend(origin=at),
                                         **admission())
    return {job.scheduled.job_id: job for job in jobs}


def run_organizations(store) -> None:
    """Admit both organizations; run the acme workforce ``TICKS`` triggers from ``START``."""
    jobs = {**_jobs(definition(), store), **_jobs(other_definition(), store)}
    for job in jobs.values():
        job.initialize({})
    for index in range(TICKS):
        jobs[PEOPLE].runner.run_trigger(trigger_id=f"{PEOPLE}-{index}", triggered_at=START)


ADMITTED = ("org:acme", "a" * 64, 0)


def attestation(job_id: str, domain: str, component_id: str,
                admitted: tuple[str, str, int] = ADMITTED) -> OrganizationJobAttestation:
    organization_id, fingerprint, epoch = admitted
    return OrganizationJobAttestation(organization_id, fingerprint, epoch, component_id, job_id,
                                      domain)


class AttestedJobs:
    """A store read through ``job_state`` only: the checkpoints of attested jobs."""

    def __init__(self, attestations: dict[str, OrganizationJobAttestation]) -> None:
        self._attestations = attestations

    def job_state(self, job_id: str):
        found = self._attestations.get(job_id)
        return None if found is None else SimpleNamespace(organization_attestation=found)
