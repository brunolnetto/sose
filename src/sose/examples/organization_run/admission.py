"""Admission of a declared organization before it runs (#1078).

:func:`admit` turns an :class:`~.declaration.OrganizationDeclaration` into an
:class:`AdmittedOrganization`, or refuses it with the reason:

- the organization is a valid static
  :class:`~sose.composition.organization.OrganizationDefinition` (#495): one
  :class:`~sose.composition.organization.ProcessComponent` per job, with the
  StateChart types its domain definition registers (or its domain declaration
  names, when it registers none), one
  :class:`~sose.composition.organization.BoundaryBinding` per boundary and one
  :class:`~sose.composition.organization.ScheduledJob` per job. Its fingerprint
  identifies the admitted topology;
- every boundary names a declared contract whose producer domain is the
  producer job's domain and whose consumers include the consumer job's domain,
  and every publisher, wiring and rule function resolves;
- a trigger ticks every job once and publishes every boundary once
  (:class:`~.declaration.OrganizationDeclaration` checks it), so a feedback loop
  between two jobs (Warehouse Management and P2P) advances one tick per trigger
  and never runs unbounded.

This is not ``validate_organization_admission``: that one requires PC6 process
manifests for every domain, which the workload domains of these organizations
do not have yet, and refuses every boundary cycle.

The referential check of the export is collected here too: the references and
rules of each job's domain and of each boundary's contract (limited to its
consumer's domain), each once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sose.composition.organization import (
    BoundaryBinding,
    OrganizationDefinition,
    ProcessComponent,
    ScheduledJob,
)

from .config import OrganizationRunConfig, domain_definition, run_config_model
from .declaration import (
    ContractDeclaration,
    OrganizationDeclaration,
    load_contract,
    load_domain,
    load_organization,
    resolve,
)
from .references import Reference, Rule

__all__ = ["AdmittedOrganization", "Publication", "admit", "organization_checks"]


@dataclass(frozen=True, slots=True)
class Publication:
    """A boundary's publisher, bound to its producer and consumer jobs."""

    boundary_id: str
    producer_id: str
    consumer_domain: str
    publish: Callable[..., object]
    destination_argument: bool

    def __call__(self, persistence, *, until) -> None:
        destination = {"destination": self.consumer_domain} if self.destination_argument else {}
        self.publish(persistence, owner_id=self.producer_id, until=until, **destination)


@dataclass(frozen=True, slots=True)
class AdmittedOrganization:
    """A declaration admitted to run: its definition, publications, checks and configuration model."""

    declaration: OrganizationDeclaration
    definition: OrganizationDefinition
    contracts: dict[str, ContractDeclaration]
    publications: dict[str, Publication]
    references: tuple[Reference, ...]
    rules: tuple[Rule, ...]
    config_model: type[OrganizationRunConfig]

    @property
    def fingerprint(self) -> str:
        return self.definition.fingerprint()


def _statecharts(domain: str) -> tuple[str, ...]:
    registered = tuple(getattr(entry.chart_factory, "__name__", "")
                       for entry in domain_definition(domain).registered_entity_types)
    declared = load_domain(domain).statecharts
    if registered and declared:
        raise ValueError(f"domain {domain} registers its StateChart types; its declaration may not name them")
    if not (registered or declared):
        raise ValueError(f"domain {domain} registers no StateChart types: declare them in domains/{domain}.toml")
    return registered or declared


def _definition(declaration: OrganizationDeclaration) -> OrganizationDefinition:
    return OrganizationDefinition(
        organization_id=declaration.id, version=declaration.version,
        components=tuple(ProcessComponent(component_id=job.id, domain=job.domain, owner_id=job.id,
                                          statechart_types=_statecharts(job.domain),
                                          process_version=domain_definition(job.domain).process_version)
                         for job in declaration.job),
        boundaries=tuple(BoundaryBinding(producer_id=b.producer, consumer_id=b.consumer,
                                         contract_name=b.contract,
                                         contract_version=load_contract(b.contract).version)
                         for b in declaration.boundary),
        jobs=tuple(ScheduledJob(job_id=job.id, component_id=job.id, trigger_namespace=job.trigger)
                   for job in declaration.job))


def _contract(declaration: OrganizationDeclaration, boundary) -> ContractDeclaration:
    contract, jobs = load_contract(boundary.contract), declaration.jobs
    producer, consumer = jobs[boundary.producer].domain, jobs[boundary.consumer].domain
    if contract.producer != producer:
        raise ValueError(f"boundary {boundary.id}: {contract.name} is produced by {contract.producer}, "
                         f"not {producer}")
    if consumer not in contract.consumers:
        raise ValueError(f"boundary {boundary.id}: {contract.name} is not consumed by {consumer}")
    return contract


def organization_checks(declaration: OrganizationDeclaration) -> tuple[tuple[Reference, ...], tuple[Rule, ...]]:
    """The references and rules of every job's domain and every boundary's contract, each once."""
    references: dict[Reference, None] = {}
    targets: dict[str, None] = {}
    sources = [load_domain(domain).checks_for() for domain in dict.fromkeys(j.domain for j in declaration.job)]
    jobs = declaration.jobs
    sources += [load_contract(b.contract).checks_for(jobs[b.consumer].domain) for b in declaration.boundary]
    for found, rules in sources:
        references.update(dict.fromkeys(found))
        targets.update(dict.fromkeys(rules))
    return tuple(references), tuple(resolve(target) for target in targets)


def admit(source: OrganizationDeclaration | str) -> AdmittedOrganization:
    """Admit a declared organization (a model, a bundled id or a file), or raise ``ValueError``."""
    declaration = load_organization(source)
    jobs = declaration.jobs
    contracts = {b.id: _contract(declaration, b) for b in declaration.boundary}
    publications = {}
    for boundary in declaration.boundary:
        contract = contracts[boundary.id]
        for target in contract.wire.values():
            resolve(target)
        publications[boundary.id] = Publication(
            boundary_id=boundary.id, producer_id=boundary.producer, consumer_domain=jobs[boundary.consumer].domain,
            publish=resolve(contract.publish), destination_argument=contract.destination_argument)
    references, rules = organization_checks(declaration)
    return AdmittedOrganization(declaration=declaration, definition=_definition(declaration), contracts=contracts,
                                publications=publications, references=references, rules=rules,
                                config_model=run_config_model(declaration))

