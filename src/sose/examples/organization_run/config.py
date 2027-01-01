"""The single run configuration of a declared organization (#1029, #1078).

One file holds the organization's root seed, the common cutoff and one section per
job (and per workload) of its declaration. Every job's ``random_seed`` is derived
from the root seed (#965): ``organization_component_seed(root_seed,
organization_id, job_id)``; a workload takes its job's seed. A job may therefore
not set ``random_seed``, nor a workload a ``seed``: one root seed varies the whole
organization. The other jobs take the clock job's ``start_at`` and ``tick_step``,
so they may not set them either.

The cutoff is a duration after the clock's ``start_at``, a whole number of ticks:
every job is exported at that same logical instant.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from datetime import timedelta
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from sose.core.randomness import MAX_DERIVED_SEED, organization_component_seed

from .declaration import OrganizationDeclaration

__all__ = ["OrganizationRunConfig", "domain_definition", "load_run_config", "run_config_model"]

_GRID = ("start_at", "tick_step")


def domain_definition(domain: str):
    """The ``DomainDefinition`` of a domain of ``sose.examples`` (``sose.examples.<domain>.definition``)."""
    module = f"sose.examples.{domain}.definition"
    try:
        definition = import_module(module).definition
    except ModuleNotFoundError as error:
        # Only the domain's own module missing means an unknown domain; a missing
        # dependency (such as the optional simpy) keeps its own message.
        if error.name is None or not module.startswith(error.name):
            raise
        raise ValueError(f"unknown domain {domain}: sose.examples has no {module}") from None
    if definition.name != domain:
        raise ValueError(f"sose.examples.{domain}.definition defines domain {definition.name}")
    return definition


class OrganizationRunConfig(BaseModel):
    """One organization, one root seed, one cutoff and its jobs' configurations.

    Subclassed per declaration by :func:`run_config_model`, with one field per job
    section and workload section.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    declaration: ClassVar[OrganizationDeclaration]

    organization_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    root_seed: int = Field(ge=0, le=MAX_DERIVED_SEED)
    cutoff: timedelta = Field(gt=timedelta(0))

    @model_validator(mode="after")
    def _one_seed_and_one_grid(self) -> OrganizationRunConfig:
        declaration = self.declaration
        for job in declaration.job:
            if "random_seed" in getattr(self, job.id):
                raise ValueError(f"{job.id}.random_seed is derived from root_seed; do not set it")
        for job in declaration.job:
            fixed = sorted(set(_GRID) & set(getattr(self, job.id)))
            if job.id != declaration.clock and fixed:
                raise ValueError(f"{job.id} takes the {declaration.clock}'s tick grid; do not set {', '.join(fixed)}")
        for job in declaration.job:
            if job.workload and "seed" in getattr(self, job.workload):
                raise ValueError(f"{job.workload}.seed is the {job.id}'s derived seed; do not set it")
        step = self.tick_step
        if self.cutoff % step:
            raise ValueError(f"cutoff {self.cutoff} is not a whole number of {declaration.clock} ticks ({step})")
        return self

    def seed(self, component: str) -> int:
        """The ``random_seed`` of ``component``, derived from the root seed."""
        return organization_component_seed(self.root_seed, self.organization_id, component)

    def clock(self):
        """The clock job's parsed configuration: its ``start_at`` and ``tick_step`` are every job's."""
        declaration = self.declaration
        domain = declaration.jobs[declaration.clock].domain
        return domain_definition(domain).parse_config(getattr(self, declaration.clock))

    @property
    def tick_step(self) -> timedelta:
        """The clock job's tick, shared by every job."""
        return self.clock().tick_step

    @property
    def triggers(self) -> int:
        """Triggers from the start to the cutoff: one tick each."""
        return self.cutoff // self.tick_step

    def component_config(self, component: str) -> dict[str, Any]:
        """The component's configuration with its derived seed."""
        return {**getattr(self, component), "random_seed": self.seed(component)}

    def canonical_json(self) -> str:
        """The validated configuration as canonical JSON (sorted keys, no spaces)."""
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def run_config_model(declaration: OrganizationDeclaration) -> type[OrganizationRunConfig]:
    """The configuration model of ``declaration``: a dict per job section, a required dict per workload.

    One model per declaration, so the configurations of one organization compare equal.
    """
    return _run_config_model(declaration.model_dump_json())


@cache
def _run_config_model(declared: str) -> type[OrganizationRunConfig]:
    declaration = OrganizationDeclaration.model_validate_json(declared)
    fields: dict[str, Any] = {
        "organization_id": (str, Field(default=declaration.id, pattern=r"^[a-z][a-z0-9_]*$", max_length=64))}
    for job in declaration.job:
        fields[job.id] = (dict[str, Any], Field(default_factory=dict))
        if job.workload:
            fields[job.workload] = (dict[str, Any], ...)
    model = create_model(f"{declaration.id.title().replace('_', '')}RunConfig", __base__=OrganizationRunConfig,
                         **fields)
    model.declaration = declaration
    return model


def load_run_config(model: type[OrganizationRunConfig],
                    source: OrganizationRunConfig | Mapping[str, Any] | Path | str) -> OrganizationRunConfig:
    """A validated configuration from a model, a mapping, or a ``.toml`` or ``.json`` file."""
    if isinstance(source, OrganizationRunConfig):
        if source.declaration == model.declaration:
            return source
        return model.model_validate(source.model_dump(mode="json"))
    if isinstance(source, Mapping):
        return model.model_validate(source)
    path = Path(source)
    if path.suffix == ".toml":
        return model.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    if path.suffix == ".json":
        return model.model_validate(json.loads(path.read_text(encoding="utf-8")))
    raise ValueError(f"{path}: a {model.declaration.id} run configuration is a .toml or .json file")
