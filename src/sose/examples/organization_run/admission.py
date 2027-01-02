"""Static admission of a declared organization before it runs (#1078).

:func:`admit` is a *static* admission: it checks the declarations, not the
domains' audited process evidence. It turns an
:class:`~.declaration.OrganizationDeclaration` into an
:class:`AdmittedOrganization`, or refuses it with the reason:

- the organization is a valid static
  :class:`~sose.composition.organization.OrganizationDefinition` (#495): one
  :class:`~sose.composition.organization.ProcessComponent` per job, with the
  StateChart types its domain definition registers (or its domain declaration
  names, when it registers none), one
  :class:`~sose.composition.organization.BoundaryBinding` per boundary and one
  :class:`~sose.composition.organization.ScheduledJob` per job. Its static
  fingerprint identifies the declared topology, not an audited one;
- every boundary names a declared contract that the producer job's domain may
  produce (one producer, several, or any) and the consumer job's domain may
  consume, with a source for the producer when the contract is
  producer-independent, and every publisher, source, wiring and rule resolves;
- every boundary's contract name and version are the ones its publisher's module
  declares (a ``*CONTRACT_NAME`` with its ``CONTRACT_VERSION``, as the #1080
  inventory reads them) and the ``(name, version)`` key the consumer's intake
  reads deliveries with (``[consume]``). A module that declares two contracts
  (P2P's receipts and declines) is told apart only by running its publishers:
  ``tests/integration/sose/examples/organization_run/test_declared_publishers.py``
  runs each declared publisher once and checks the contract it emits;
- a trigger ticks every job once and publishes every boundary once
  (:class:`~.declaration.OrganizationDeclaration` checks it), so a feedback loop
  between two jobs (Warehouse Management and P2P) advances one tick per trigger
  and never runs unbounded.

This is not ``validate_organization_admission``: that one requires PC6 process
manifests for every domain, which the workload domains of these organizations
do not have yet, and refuses every boundary cycle.

The referential check of the export is collected here too: the references and
rules of each job's domain and of each boundary's contract (limited to its
consumer's and producer's domains), each once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module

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
    """A boundary's publisher, bound to its producer and consumer jobs and, if any, the producer's source."""

    boundary_id: str
    producer_id: str
    consumer_domain: str
    publish: Callable[..., object]
    destination_argument: bool
    # The producer's source of a producer-independent contract: an object, or a callable of the producer job.
    source: object | None = None

    def sources(self, producer) -> tuple:
        """The sources the publisher is called with, once each; ``()`` for a producer-bound contract."""
        if self.source is None:
            return ()
        found = self.source(producer) if callable(self.source) else self.source
        return found if isinstance(found, tuple) else (found,)

    def __call__(self, persistence, *, until, producer=None) -> None:
        destination = {"destination": self.consumer_domain} if self.destination_argument else {}
        if self.source is None:
            self.publish(persistence, owner_id=self.producer_id, until=until, **destination)
            return
        for source in self.sources(producer):
            self.publish(persistence, source, owner_id=self.producer_id, until=until, **destination)


@dataclass(frozen=True, slots=True)
class AdmittedOrganization:
    """A declaration statically admitted to run: its definition, publications, checks and configuration model."""

    declaration: OrganizationDeclaration
    definition: OrganizationDefinition
    contracts: dict[str, ContractDeclaration]
    publications: dict[str, Publication]
    references: tuple[Reference, ...]
    rules: tuple[Rule, ...]
    config_model: type[OrganizationRunConfig]

    @property
    def static_fingerprint(self) -> str:
        """The static definition's fingerprint: the declared topology, not an audited admission."""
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


def _published(module) -> set[tuple[str, int]]:
    """The ``(name, version)`` of every contract a module declares: each ``*CONTRACT_NAME`` with ``CONTRACT_VERSION``."""
    version = getattr(module, "CONTRACT_VERSION", None)
    if type(version) is not int:
        return set()
    return {(value, version) for key, value in vars(module).items()
            if key.endswith("CONTRACT_NAME") and isinstance(value, str)}


def _named(keys) -> str:
    return ", ".join(f"{name} v{version}" for name, version in sorted(keys)) or "no contract"


def _check_keys(boundary, contract: ContractDeclaration, consumer: str) -> None:
    """The contract's name and version are its publisher's module's and its consumer's intake's."""
    key = (contract.name, contract.version)
    published = _published(import_module(resolve(contract.publish).__module__))
    if key not in published:
        raise ValueError(f"boundary {boundary.id}: {contract.publish} publishes {_named(published)}, "
                         f"not {_named([key])}")
    target = contract.consume.get(consumer)
    read = None if target is None else resolve(target, function=False)
    if target is not None and read != key:
        raise ValueError(f"boundary {boundary.id}: {target} reads {read!r}, not {_named([key])}")


def _contract(declaration: OrganizationDeclaration, boundary) -> ContractDeclaration:
    contract, jobs = load_contract(boundary.contract), declaration.jobs
    producer, consumer = jobs[boundary.producer].domain, jobs[boundary.consumer].domain
    if not contract.produced_by(producer):
        raise ValueError(f"boundary {boundary.id}: {contract.name} is produced by "
                         f"{', '.join(contract.producer_domains)}, not {producer}")
    if not contract.consumed_by(consumer):
        raise ValueError(f"boundary {boundary.id}: {contract.name} is not consumed by {consumer}")
    if contract.source and producer not in contract.source:
        raise ValueError(f"boundary {boundary.id}: {contract.name} declares no source for producer {producer}")
    _check_keys(boundary, contract, consumer)
    return contract


def organization_checks(declaration: OrganizationDeclaration) -> tuple[tuple[Reference, ...], tuple[Rule, ...]]:
    """The references and rules of every job's domain and every boundary's contract, each once."""
    references: dict[Reference, None] = {}
    targets: dict[str, None] = {}
    sources = [load_domain(domain).checks_for() for domain in dict.fromkeys(j.domain for j in declaration.job)]
    jobs = declaration.jobs
    sources += [load_contract(b.contract).checks_for(jobs[b.consumer].domain, jobs[b.producer].domain)
                for b in declaration.boundary]
    for found, rules in sources:
        references.update(dict.fromkeys(found))
        targets.update(dict.fromkeys(rules))
    return tuple(references), tuple(resolve(target) for target in targets)


def admit(source: OrganizationDeclaration | str) -> AdmittedOrganization:
    """Statically admit a declared organization (a model, a bundled id or a file), or raise ``ValueError``."""
    declaration = load_organization(source)
    jobs = declaration.jobs
    for job in declaration.job:
        domain_definition(job.domain)  # an unknown domain is refused first, by name
    contracts = {b.id: _contract(declaration, b) for b in declaration.boundary}
    publications = {}
    for boundary in declaration.boundary:
        contract = contracts[boundary.id]
        for target in contract.wire.values():
            resolve(target)
        source = contract.source.get(jobs[boundary.producer].domain)
        publications[boundary.id] = Publication(
            boundary_id=boundary.id, producer_id=boundary.producer, consumer_domain=jobs[boundary.consumer].domain,
            publish=resolve(contract.publish), destination_argument=contract.destination_argument,
            source=None if source is None else resolve(source, function=False))
    references, rules = organization_checks(declaration)
    return AdmittedOrganization(declaration=declaration, definition=_definition(declaration), contracts=contracts,
                                publications=publications, references=references, rules=rules,
                                config_model=run_config_model(declaration))

