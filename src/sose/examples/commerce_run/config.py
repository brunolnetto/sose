"""The single configuration file of an integrated commerce run (#1029).

The run configuration of the declared ``commerce`` organization
(``sose/examples/organizations/commerce.toml``, #1078): the organization's root
seed, the common cutoff and the configuration of each of its five jobs. Every
job's ``random_seed`` is derived from the root seed (#965):
``organization_component_seed(root_seed, organization_id, job_id)``; the
storefront workload takes the storefront's seed. A component may therefore not
set ``random_seed``, nor the workload a ``seed``: one root seed varies the whole
organization. The other jobs take the storefront's ``start_at`` and
``tick_step``, so they may not set them either.

The cutoff is a duration after the storefront's ``start_at``, a whole number of
ticks: every job is exported at that same logical instant.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..organization_run.config import OrganizationRunConfig, load_run_config, run_config_model
from ..organization_run.declaration import load_organization

__all__ = ["COMPONENTS", "CommerceRunConfig", "load_config"]

ORGANIZATION = load_organization("commerce")
# The five jobs, by job id (each job id is also its domain name and component id).
COMPONENTS = tuple(job.id for job in ORGANIZATION.job)


class CommerceRunConfig(run_config_model(ORGANIZATION)):
    """One organization, one root seed, one cutoff and the five jobs' configurations."""

    def initialize_kwargs(self) -> dict[str, Any]:
        """The keyword arguments of ``CommerceOrganization.initialize``."""
        return {"storefront_config": self.component_config("storefront"),
                "storefront_workload": dict(self.workload),
                "fulfillment_config": self.component_config("warehouse_fulfillment"),
                "p2p_config": self.component_config("p2p"),
                "management_config": self.component_config("warehouse_management"),
                "logistics_config": self.component_config("logistics")}


def load_config(source: OrganizationRunConfig | Mapping[str, Any] | Path | str) -> CommerceRunConfig:
    """A validated configuration from a model, a mapping, or a ``.toml`` or ``.json`` file."""
    if isinstance(source, CommerceRunConfig):
        return source
    if isinstance(source, OrganizationRunConfig):
        source = source.model_dump(mode="json")
    return load_run_config(CommerceRunConfig, source)
