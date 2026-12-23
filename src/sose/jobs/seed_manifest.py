"""Seed manifests of simulation jobs and compositions (issue #943, part 4).

An opt-in report: building or writing a manifest reads a job's checkpoint and
never changes a draw, a persisted row or the canonical export (#702).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from sose.core.seed_manifest import (
    ComponentSeedManifest,
    ParentSeedManifest,
    config_fingerprint,
    parent_seed_manifest,
)
from sose.domain.config import DomainConfig

SEED_MANIFEST_FILENAME = "seed-manifest.json"


def config_seed_manifest(component_id: str, domain: str, config: DomainConfig) -> ComponentSeedManifest:
    """The manifest of a run with this validated domain config.

    The source is ``domain_default`` when ``random_seed`` equals the config
    model's default and ``explicit`` otherwise; ``derived`` needs a parent root
    seed, which does not exist yet (#943 part 2).
    """

    default = type(config).model_fields["random_seed"].default
    source = "domain_default" if config.random_seed == default else "explicit"
    return ComponentSeedManifest(
        component_id=component_id,
        domain=domain,
        seed=config.random_seed,
        source=source,
        config_fingerprint=config_fingerprint(config.model_dump(mode="json")),
    )


def job_seed_manifest(job) -> ComponentSeedManifest:
    """The manifest of an initialized ``SimulationJob``, from its checkpoint."""

    state = job.state()
    if state is None:
        raise ValueError(f"job {job.job_id} is not initialized")
    config = job.definition.config_model.model_validate_json(state.config_json)
    return config_seed_manifest(job.job_id, job.definition.name, config)


def composition_seed_manifest(parent_id: str, jobs: Iterable) -> ParentSeedManifest:
    """The parent manifest and digest over the given initialized jobs."""

    return parent_seed_manifest(parent_id, (job_seed_manifest(job) for job in jobs))


def write_seed_manifest(
    manifest: ComponentSeedManifest | ParentSeedManifest, directory: str | Path,
) -> Path:
    """Write ``seed-manifest.json`` into ``directory``, next to other run outputs."""

    path = Path(directory) / SEED_MANIFEST_FILENAME
    path.write_text(json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
