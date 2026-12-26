"""The single configuration file of an integrated commerce run (#1029).

One file holds the organization's root seed, the common cutoff and the
configuration of each of the five jobs of
:class:`~sose.examples.commerce_organization.CommerceOrganization`. Every job's
``random_seed`` is derived from the root seed (#965):
``organization_component_seed(root_seed, organization_id, job_id)``; the
storefront workload takes the storefront's seed. A component may therefore not
set ``random_seed``, nor the workload a ``seed``: one root seed varies the whole
organization. The other jobs take the storefront's ``start_at`` and
``tick_step``, so they may not set them either.

The cutoff is a duration after the storefront's ``start_at``, a whole number of
ticks: every job is exported at that same logical instant.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.core.randomness import MAX_DERIVED_SEED, organization_component_seed

from ..storefront.definition import definition as storefront_definition

__all__ = ["COMPONENTS", "CommerceRunConfig", "load_config"]

# The five jobs, by job id (each job id is also its domain name and component id).
COMPONENTS = ("storefront", "warehouse_fulfillment", "p2p", "warehouse_management", "logistics")
_GRID = ("start_at", "tick_step")


class CommerceRunConfig(BaseModel):
    """One organization, one root seed, one cutoff and the five jobs' configurations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    organization_id: str = Field(default="commerce", pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    root_seed: int = Field(ge=0, le=MAX_DERIVED_SEED)
    cutoff: timedelta = Field(gt=timedelta(0))
    storefront: dict[str, Any] = Field(default_factory=dict)
    workload: dict[str, Any]
    warehouse_fulfillment: dict[str, Any] = Field(default_factory=dict)
    p2p: dict[str, Any] = Field(default_factory=dict)
    warehouse_management: dict[str, Any] = Field(default_factory=dict)
    logistics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _one_seed_and_one_grid(self) -> CommerceRunConfig:
        for component in COMPONENTS:
            if "random_seed" in getattr(self, component):
                raise ValueError(f"{component}.random_seed is derived from root_seed; do not set it")
        for component in COMPONENTS[1:]:
            fixed = sorted(set(_GRID) & set(getattr(self, component)))
            if fixed:
                raise ValueError(f"{component} takes the storefront's tick grid; do not set {', '.join(fixed)}")
        if "seed" in self.workload:
            raise ValueError("workload.seed is the storefront's derived seed; do not set it")
        step = storefront_definition.parse_config(self.storefront).tick_step
        if self.cutoff % step:
            raise ValueError(f"cutoff {self.cutoff} is not a whole number of storefront ticks ({step})")
        return self

    def seed(self, component: str) -> int:
        """The ``random_seed`` of ``component``, derived from the root seed."""
        return organization_component_seed(self.root_seed, self.organization_id, component)

    @property
    def tick_step(self) -> timedelta:
        """The storefront's tick, shared by every job."""
        return storefront_definition.parse_config(self.storefront).tick_step

    @property
    def triggers(self) -> int:
        """Triggers from the start to the cutoff: one tick each."""
        return self.cutoff // self.tick_step

    def component_config(self, component: str) -> dict[str, Any]:
        """The component's configuration with its derived seed."""
        return {**getattr(self, component), "random_seed": self.seed(component)}

    def initialize_kwargs(self) -> dict[str, Any]:
        """The keyword arguments of ``CommerceOrganization.initialize``."""
        return {"storefront_config": self.component_config("storefront"),
                "storefront_workload": dict(self.workload),
                "fulfillment_config": self.component_config("warehouse_fulfillment"),
                "p2p_config": self.component_config("p2p"),
                "management_config": self.component_config("warehouse_management"),
                "logistics_config": self.component_config("logistics")}

    def canonical_json(self) -> str:
        """The validated configuration as canonical JSON (sorted keys, no spaces)."""
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))


def load_config(source: CommerceRunConfig | Mapping[str, Any] | Path | str) -> CommerceRunConfig:
    """A validated configuration from a model, a mapping, or a ``.toml`` or ``.json`` file."""
    if isinstance(source, CommerceRunConfig):
        return source
    if isinstance(source, Mapping):
        return CommerceRunConfig.model_validate(source)
    path = Path(source)
    if path.suffix == ".toml":
        return CommerceRunConfig.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    if path.suffix == ".json":
        return CommerceRunConfig.model_validate(json.loads(path.read_text(encoding="utf-8")))
    raise ValueError(f"{path}: a commerce run configuration is a .toml or .json file")
