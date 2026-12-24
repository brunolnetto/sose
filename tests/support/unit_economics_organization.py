"""A composed organization whose order_to_cash and workforce_recruiting jobs share one owner (#964).

The definition goes through the existing composition and admission rules
(``build_attested_component_jobs`` runs ``validate_organization_admission``), so
each job's checkpoint carries its ``OrganizationJobAttestation``. Two inputs are
supplied here, as other composition tests do, because main does not ship them:

- ``order_to_cash`` declares no ``registered_entity_types``, so admission could not
  see its ``SalesOrderChart``; the catalog binds the domain's own chart;
- ``workforce_recruiting`` is a metric-catalog domain (#711) without an audited
  process manifest; a PC0 manifest marked assessed admits it with no boundary.
"""

from __future__ import annotations

from dataclasses import replace

from sose.backends.simpy import SimPyBackend
from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import OrganizationDefinition, ProcessComponent, ScheduledJob
from sose.composition.organization_jobs import build_attested_component_jobs
from sose.domain.config import DomainCatalog
from sose.domain.registry import EntityType
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.order_to_cash.statecharts import SalesOrderChart
from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessManifest,
    ProcessMaturity,
    builtin_process_manifests,
)
from tests.support.unit_economics import START, TICKS

ORGANIZATION, OTHER_ORGANIZATION = "org:acme", "org:other"
SELLER, PEOPLE, OTHER_PEOPLE = "acme:o2c", "acme:people", "other:people"


def catalog() -> DomainCatalog:
    domains = DomainCatalog()
    domains.register(replace(builtin_catalog().get("order_to_cash"),
                             registered_entity_types=(EntityType("sales_order", SalesOrderChart),)))
    domains.register(metric_domain_catalog().get("workforce_recruiting"))
    return domains


def admission() -> dict:
    manifests = builtin_process_manifests()
    manifests["workforce_recruiting"] = ProcessManifest(
        "workforce_recruiting", PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC0_REGISTERED],
        assessment_complete=True)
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
