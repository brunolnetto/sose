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
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .references import Reference

__all__ = ["ContractDeclaration", "DomainDeclaration", "OrganizationDeclaration", "bundled_organizations",
           "load_contract", "load_domain", "load_organization", "resolve"]

Identity = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
ContractName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", max_length=128)]
Target = Annotated[str, StringConstraints(pattern=r"^sose\.examples(\.[a-z_][a-z0-9_]*)+:[a-z_][a-z0-9_]*$")]
_PACKAGE = "sose.examples.organizations"


class _Declared(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReferenceDeclaration(_Declared):
    """A :class:`~.references.Reference`; in a contract, ``consumer`` limits it to one destination domain."""

    child: Identity
    column: Identity
    parent: Identity
    nullable: bool = False
    many: bool = False
    also: tuple[tuple[Identity, Identity], ...] = ()
    consumer: Identity | None = None

    def reference(self) -> Reference:
        return Reference(self.child, self.column, self.parent, nullable=self.nullable, many=self.many,
                         also=self.also)


class RuleDeclaration(_Declared):
    """A rule of the referential check; in a contract, ``consumer`` limits it to one destination domain."""

    check: Target
    consumer: Identity | None = None


class _Checked(_Declared):
    reference: tuple[ReferenceDeclaration, ...] = ()
    rule: tuple[RuleDeclaration, ...] = ()

    def checks_for(self, consumer: str | None = None) -> tuple[tuple[Reference, ...], tuple[Target, ...]]:
        """The references and rule targets that apply to ``consumer`` (all when ``None``)."""
        references = tuple(r.reference() for r in self.reference if r.consumer in (None, consumer))
        return references, tuple(r.check for r in self.rule if r.consumer in (None, consumer))


class DomainDeclaration(_Checked):
    """A domain's own references and rules."""

    domain: Identity
    # Only for a domain whose definition registers no StateChart types.
    statecharts: tuple[str, ...] = ()


class ContractDeclaration(_Checked):
    """One versioned boundary contract: who produces it, who may consume it and how it is published."""

    name: ContractName
    version: int = Field(ge=1)
    producer: Identity
    consumers: tuple[Identity, ...] = Field(min_length=1)
    publish: Target
    # False for a publisher with one fixed destination and no ``destination`` argument.
    destination_argument: bool = True
    # Consumer domain -> the block of its configuration that turns the intake on.
    intake: dict[Identity, Identity] = Field(default_factory=dict)
    # Consumer domain -> ``wire(producer, consumer, *, producer_id, consumer_id)``, which
    # completes the two configurations in place.
    wire: dict[Identity, Target] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_consumers(self) -> ContractDeclaration:
        for field in ("intake", "wire", "reference", "rule"):
            entries = getattr(self, field)
            named = set(entries) if isinstance(entries, dict) else {e.consumer for e in entries} - {None}
            unknown = sorted(named - set(self.consumers))
            if unknown:
                raise ValueError(f"contract {self.name}: {field} names a domain that is not a consumer: "
                                 f"{', '.join(unknown)}")
        if not self.destination_argument and len(self.consumers) != 1:
            raise ValueError(f"contract {self.name}: a publisher without a destination argument has one consumer")
        return self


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
        reserved = sorted(set(sections) & {"organization_id", "root_seed", "cutoff"})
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


def resolve(target: str) -> Any:
    """The object a ``module:function`` declaration names."""
    module, _, name = target.partition(":")
    value = getattr(import_module(module), name, None)
    if not callable(value):
        raise ValueError(f"{target} is not a function")
    return value
