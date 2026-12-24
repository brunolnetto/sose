"""Seed manifests of simulation jobs and compositions (issue #943, part 4).

An opt-in report: building or writing a manifest reads a job's checkpoint and
never changes a draw, a persisted row or the canonical export (#702).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from sose.core.randomness import organization_component_seed
from sose.core.seed_manifest import (
    ComponentSeedManifest,
    ParentSeedManifest,
    config_fingerprint,
    parent_seed_manifest,
)
from sose.domain.config import DomainConfig

SEED_MANIFEST_FILENAME = "seed-manifest.json"


def config_seed_manifest(
    component_id: str, domain: str, config: DomainConfig, *, derived_seed: int | None = None,
) -> ComponentSeedManifest:
    """The manifest of a run with this validated domain config.

    The source is ``derived`` when ``derived_seed`` (the seed an organization root
    seed gave this component, #943 part 2) is the seed the run used,
    ``domain_default`` when ``random_seed`` equals the config model's default and
    ``explicit`` otherwise. The source is read from the value, not from how it was
    set: the checkpointed config stores every field, so an explicit ``random_seed``
    equal to the domain default is recorded as ``domain_default``.
    """

    return ComponentSeedManifest(
        component_id=component_id,
        domain=domain,
        seed=config.random_seed,
        source=_seed_source(config, derived_seed),
        config_fingerprint=config_fingerprint(config.model_dump(mode="json")),
    )


def _seed_source(config: DomainConfig, derived_seed: int | None) -> str:
    if derived_seed is not None and config.random_seed == derived_seed:
        return "derived"
    default = type(config).model_fields["random_seed"].default
    return "domain_default" if config.random_seed == default else "explicit"


def job_seed_manifest(job, *, derived_seed: int | None = None) -> ComponentSeedManifest:
    """The manifest of an initialized ``SimulationJob``, from its checkpoint."""

    state = job.state()
    if state is None:
        raise ValueError(f"job {job.job_id} is not initialized")
    config = job.definition.config_model.model_validate_json(state.config_json)
    return config_seed_manifest(job.job_id, job.definition.name, config, derived_seed=derived_seed)


def composition_seed_manifest(
    parent_id: str, jobs: Iterable, *, root_seed: int | None = None,
) -> ParentSeedManifest:
    """The parent manifest and digest over the given initialized jobs.

    Without ``root_seed`` this is today's manifest: no parent root seed, and the
    same digest as before #943 part 2. With it, the parent records the root seed
    (source ``explicit``) and each job, which must carry an organization
    attestation, is compared with the seed derived for its component.
    """

    if root_seed is None:
        return parent_seed_manifest(parent_id, (job_seed_manifest(job) for job in jobs))
    children = tuple(
        job_seed_manifest(job, derived_seed=_derived_seed(job, root_seed)) for job in jobs
    )
    return ParentSeedManifest(parent_id, children, root_seed=root_seed, root_source="explicit")


def _derived_seed(job, root_seed: int) -> int:
    attestation = job.organization_attestation
    if attestation is None:
        raise ValueError(f"job {job.job_id} has no organization attestation to derive a seed from")
    return organization_component_seed(root_seed, attestation.organization_id, attestation.component_id)


def write_seed_manifest(
    manifest: ComponentSeedManifest | ParentSeedManifest, directory: str | Path,
) -> Path:
    """Write ``seed-manifest.json`` into ``directory``, next to other run outputs."""

    path = Path(directory) / SEED_MANIFEST_FILENAME
    path.write_text(json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
