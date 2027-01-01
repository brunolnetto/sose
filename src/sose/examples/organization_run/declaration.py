"""Organizations, boundary contracts and domain references declared as data (#1078).

Three kinds of TOML file, package data of :mod:`sose.examples.organizations`:

- ``<organization>.toml`` (:class:`OrganizationDeclaration`): the jobs (each
  one component of one domain), the boundaries between them, the steps of one
  trigger, the bundled run configurations and the export's file names;
- ``contracts/<contract name>.toml`` (:class:`ContractDeclaration`): a boundary
  contract's producer and consumer domains, its publisher, the consumer
  configuration block that turns the intake on, optional wiring, and the
  references and rules the contract adds to the referential check;
- ``domains/<domain>.toml`` (:class:`DomainDeclaration`): a domain's own
  references and rules, and its StateChart types when its definition registers
  none.

A new contract or organization adds files, and at most a small module of rules
under :mod:`sose.examples.organizations.checks`; nothing here changes. A
``module:function`` a declaration names must lie under ``sose.examples``.
"""

from __future__ import annotations

import json
import tomllib
from functools import cache
from importlib import import_module, resources
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .references import Reference

__all__ = ["ContractDeclaration", "DomainDeclaration", "OrganizationDeclaration", "bundled_organizations",
           "load_contract", "load_domain", "load_organization", "resolve"]

Identity = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
ContractName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=128)]
Target = Annotated[str, StringConstraints(pattern=r"^sose\.examples(\.[a-z_][a-z0-9_]*)+:[A-Za-z_][A-Za-z0-9_]*$")]
_PACKAGE = "sose.examples.organizations"


class _Declared(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Scoped(_Declared):
    # In a contract, ``consumer`` and ``producer`` limit an entry to one destination or source domain.
    consumer: Identity | None = None
    producer: Identity | None = None

    def applies(self, consumer: str | None, producer: str | None) -> bool:
        return (consumer is None or self.consumer in (None, consumer)) and \
            (producer is None or self.producer in (None, producer))


class ReferenceDeclaration(_Scoped):
    """A :class:`~.references.Reference`: a fixed ``parent``, or a ``type_column`` naming it per row (#1077)."""

    child: Identity
    column: Identity
    parent: Identity | None = None
    type_column: Identity | None = None
    parent_column: Identity = "entity_id"
    nullable: bool = False
    many: bool = False
    also: tuple[tuple[Identity, Identity], ...] = ()

    @model_validator(mode="after")
    def _one_parent(self) -> ReferenceDeclaration:
        if (self.parent is None) == (self.type_column is None):
            raise ValueError(f"reference {self.child}.{self.column} names either a parent or a type_column")
        return self

    def reference(self) -> Reference:
        return Reference(self.child, self.column, self.parent, nullable=self.nullable, many=self.many,
                         also=self.also, type_column=self.type_column, parent_column=self.parent_column)


class RuleDeclaration(_Scoped):
    """A rule of the referential check."""

    check: Target


class _Checked(_Declared):
    reference: tuple[ReferenceDeclaration, ...] = ()
    rule: tuple[RuleDeclaration, ...] = ()

    def checks_for(self, consumer: str | None = None, producer: str | None = None,
                   ) -> tuple[tuple[Reference, ...], tuple[Target, ...]]:
        """The references and rule targets that apply to ``consumer`` and ``producer`` (all when ``None``)."""
        references = tuple(r.reference() for r in self.reference if r.applies(consumer, producer))
        return references, tuple(r.check for r in self.rule if r.applies(consumer, producer))


class DomainDeclaration(_Checked):
    """A domain's own references and rules."""

    domain: Identity
    # Only for a domain whose definition registers no StateChart types.
    statecharts: tuple[str, ...] = ()


ANY = "*"
Domains = tuple[Identity | Literal["*"], ...]


def _allows(domains: tuple[str, ...], domain: str) -> bool:
    return ANY in domains or domain in domains


class ContractDeclaration(_Checked):
    """One versioned boundary contract: who produces it, who may consume it and how it is published.

    ``producer`` names the one producer domain; a producer-independent contract
    (#1077) names several in ``producers``, or ``["*"]`` for any domain, and each
    producer hands the publisher its own ``source`` (``[source]``). ``consumers``
    may be ``["*"]`` too, for a reply whose destination is read from the message.
    """

    name: ContractName
    version: int = Field(ge=1)
    producer: Identity | None = None
    producers: Domains = ()
    consumers: Domains = Field(min_length=1)
    publish: Target
    # False for a publisher with one fixed (or message-derived) destination and no ``destination`` argument.
    destination_argument: bool = True
    # Producer domain -> ``module:name`` of the producer's source. A callable is called with the
    # producer job and returns one source or a tuple of them; any other object is the source. With
    # a source, the publisher is called ``publish(persistence, source, *, owner_id, until[, destination])``
    # once per source.
    source: dict[Identity, Target] = Field(default_factory=dict)
    # Consumer domain -> the block of its configuration that turns the intake on.
    intake: dict[Identity, Identity] = Field(default_factory=dict)
    # Consumer domain -> ``module:name`` of the ``(name, version)`` key its intake reads deliveries
    # with; every consumer with an intake names one, and admission compares it with the contract.
    consume: dict[Identity, Target] = Field(default_factory=dict)
    # Consumer domain -> ``wire(producer, consumer, *, producer_id, consumer_id)``, which
    # completes the two configurations in place.
    wire: dict[Identity, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_domains(self) -> ContractDeclaration:
        if (self.producer is None) == (not self.producers):
            raise ValueError(f"contract {self.name}: declare either producer or producers")
        if self.producers and not self.source:
            # A producer-independent publisher is called with a producer's source: without one, nothing publishes.
            raise ValueError(f"contract {self.name}: a contract of producers declares each one's [source]")
        for field, side, domains in (("intake", "consumer", self.consumers), ("wire", "consumer", self.consumers),
                                     ("consume", "consumer", self.consumers),
                                     ("source", "producer", self.producer_domains)):
            self._require_known(field, side, set(getattr(self, field)), domains)
        for field in ("reference", "rule"):
            entries = getattr(self, field)
            self._require_known(field, "consumer", {e.consumer for e in entries} - {None}, self.consumers)
            self._require_known(field, "producer", {e.producer for e in entries} - {None}, self.producer_domains)
        self._require_consume()
        if not self.destination_argument and len(self.consumers) != 1:
            raise ValueError(f"contract {self.name}: a publisher without a destination argument has one consumer")
        return self

    def _require_consume(self) -> None:
        unread = sorted(set(self.intake) - set(self.consume))
        if unread:
            raise ValueError(f"contract {self.name}: a consumer with an intake names the key it reads in "
                             f"[consume]: {', '.join(unread)}")

    def _require_known(self, field: str, side: str, named: set[str], domains: tuple[str, ...]) -> None:
        unknown = sorted(name for name in named if not _allows(domains, name))
        if unknown:
            raise ValueError(f"contract {self.name}: {field} names a domain that is not a {side}: "
                             f"{', '.join(unknown)}")

    @property
    def producer_domains(self) -> tuple[str, ...]:
        return self.producers or (self.producer,)

    def produced_by(self, domain: str) -> bool:
        return _allows(self.producer_domains, domain)

    def consumed_by(self, domain: str) -> bool:
        return _allows(self.consumers, domain)


class JobDeclaration(_Declared):
    """One job, the only job of its component: its id, domain and trigger namespace."""

    id: Identity
    domain: Identity
    trigger: Identity
    # The run configuration's section that holds this job's workload (ADR-0012).
    workload: Identity | None = None


class BoundaryDeclaration(_Declared):
    """A contract from one job to another."""

    id: Identity
    contract: ContractName
    producer: Identity
    consumer: Identity


class StepDeclaration(_Declared):
    """One step of a trigger: a job's tick, or a boundary's publication."""

    tick: Identity | None = None
    publish: Identity | None = None

    @model_validator(mode="after")
    def _one_action(self) -> StepDeclaration:
        if (self.tick is None) == (self.publish is None):
            raise ValueError("a step either ticks a job or publishes a boundary")
        return self


class ExportDeclaration(_Declared):
    """The export's manifest kind and file names."""

    kind: str = "sose.organization_export"
    # How messages name the export.
    label: str = "organization export"
    manifest: str = Field(default="organization-manifest.json", pattern=r"^[a-z][a-z0-9_.-]*\.json$")
    run_marker: str = Field(default="organization-run.json", pattern=r"^[a-z][a-z0-9_.-]*\.json$")


def _duplicates(values) -> list[str]:
    seen: set[str] = set()
    return sorted({value for value in values if value in seen or seen.add(value)})


class OrganizationDeclaration(_Declared):
    """One executable organization: jobs, boundaries, one trigger's steps and its bundled profiles."""

    id: Identity
    version: int = Field(default=1, ge=1)
    description: str = ""
    clock: Identity
    initialize: tuple[Identity, ...] = ()
    profiles: dict[Identity, str] = Field(default_factory=dict)
    export: ExportDeclaration = ExportDeclaration()
    job: tuple[JobDeclaration, ...] = Field(min_length=1)
    boundary: tuple[BoundaryDeclaration, ...] = ()
    step: tuple[StepDeclaration, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> OrganizationDeclaration:
        jobs, boundaries = [j.id for j in self.job], [b.id for b in self.boundary]
        self._check_identities(jobs, boundaries)
        if self.clock not in jobs:
            raise ValueError(f"organization {self.id}: clock {self.clock} is not a job")
        if self.initialize and sorted(self.initialize) != sorted(jobs):
            raise ValueError(f"organization {self.id}: initialize must name every job once")
        for boundary in self.boundary:
            if {boundary.producer, boundary.consumer} - set(jobs) or boundary.producer == boundary.consumer:
                raise ValueError(f"organization {self.id}: boundary {boundary.id} must join two of its jobs")
        self._check_steps(jobs, boundaries)
        return self

    def _check_identities(self, jobs: list[str], boundaries: list[str]) -> None:
        sections = [*jobs, *(j.workload for j in self.job if j.workload)]
        for label, values in (("job", jobs), ("boundary", boundaries), ("trigger", [j.trigger for j in self.job]),
                              ("configuration section", sections)):
            if _duplicates(values):
                raise ValueError(f"organization {self.id}: duplicate {label} {', '.join(_duplicates(values))}")
        # A section is a field of the run configuration model: it may not shadow a model attribute.
        reserved = sorted({s for s in sections if s in {"organization_id", "root_seed", "cutoff"}
                           or hasattr(BaseModel, s)})
        if reserved:
            raise ValueError(f"organization {self.id}: reserved configuration section {', '.join(reserved)}")

    def _check_steps(self, jobs: list[str], boundaries: list[str]) -> None:
        ticks = [s.tick for s in self.step if s.tick is not None]
        published = [s.publish for s in self.step if s.publish is not None]
        if sorted(ticks) != sorted(jobs):
            raise ValueError(f"organization {self.id}: one trigger ticks every job exactly once")
        if sorted(published) != sorted(boundaries):
            raise ValueError(f"organization {self.id}: one trigger publishes every boundary exactly once")

    @property
    def jobs(self) -> dict[str, JobDeclaration]:
        return {job.id: job for job in self.job}

    @property
    def boundaries(self) -> dict[str, BoundaryDeclaration]:
        return {boundary.id: boundary for boundary in self.boundary}

    @property
    def initialize_order(self) -> tuple[str, ...]:
        return self.initialize or tuple(job.id for job in self.job)

    def profile(self, name: str) -> Path:
        """The path of a bundled run configuration."""
        if name not in self.profiles:
            known = ", ".join(sorted(self.profiles)) or "none"
            raise ValueError(f"organization {self.id} has no profile {name!r} (bundled: {known})")
        return Path(str(resources.files("sose.examples").joinpath(self.profiles[name])))


def _read(path: Path) -> dict[str, Any]:
    if path.suffix == ".toml":
        return tomllib.loads(path.read_text(encoding="utf-8"))
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    raise ValueError(f"{path}: a declaration is a .toml or .json file")


def _packaged(*parts: str) -> Path:
    return Path(str(resources.files(_PACKAGE).joinpath(*parts)))


def bundled_organizations() -> tuple[str, ...]:
    """The ids of the organizations declared in the package."""
    return tuple(sorted(path.stem for path in _packaged().glob("*.toml")))


@cache
def _bundled_organization(organization_id: str) -> OrganizationDeclaration:
    path = _packaged(f"{organization_id}.toml")
    if not path.is_file():
        raise ValueError(f"no declared organization {organization_id!r} "
                         f"(declared: {', '.join(bundled_organizations())})")
    return OrganizationDeclaration.model_validate(_read(path))


def load_organization(source: OrganizationDeclaration | str | Path) -> OrganizationDeclaration:
    """A declared organization: a model, a bundled id, or a ``.toml`` or ``.json`` file."""
    if isinstance(source, OrganizationDeclaration):
        return source
    if isinstance(source, str) and Path(source).suffix not in {".toml", ".json"}:
        return _bundled_organization(source)
    return OrganizationDeclaration.model_validate(_read(Path(source)))


@cache
def load_contract(name: str) -> ContractDeclaration:
    """The declaration of a boundary contract, ``contracts/<name>.toml``."""
    path = _packaged("contracts", f"{name}.toml")
    if not path.is_file():
        raise ValueError(f"no declared boundary contract {name!r}")
    contract = ContractDeclaration.model_validate(_read(path))
    if contract.name != name:
        raise ValueError(f"{path.name} declares contract {contract.name}")
    return contract


@cache
def load_domain(domain: str) -> DomainDeclaration:
    """A domain's declared references and rules, ``domains/<domain>.toml``; none when absent."""
    path = _packaged("domains", f"{domain}.toml")
    if not path.is_file():
        return DomainDeclaration(domain=domain)
    declared = DomainDeclaration.model_validate(_read(path))
    if declared.domain != domain:
        raise ValueError(f"{path.name} declares domain {declared.domain}")
    return declared


def resolve(target: str, *, function: bool = True) -> Any:
    """The object a ``module:name`` declaration names: a function unless ``function`` is false.

    The declaration models only accept targets under ``sose.examples``; this checks it
    again, so a target built outside them cannot import anything else.
    """
    module, _, name = target.partition(":")
    if module != "sose.examples" and not module.startswith("sose.examples."):
        raise ValueError(f"{target} is not under sose.examples")
    value = getattr(import_module(module), name, None)
    if value is None or (function and not callable(value)):
        raise ValueError(f"{target} is not a {'function' if function else 'declared object'}")
    return value
