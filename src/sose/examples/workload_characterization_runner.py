"""Run a declared workload characterization over a seed list (#906).

The job-building half of ``sose.workload.characterization``: one in-memory
``SimulationJob`` per seed, read back through ``observe_job``. It lives in the
examples layer because ``sose.workload`` sits below ``sose.jobs``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from sose.backends.simpy import SimPyBackend
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.workload.characterization import Characterization, report
from sose.workload.observation import WorkloadObservation, observe_job
from sose.workload.spec import WorkloadSpec


def observe_seed(profile: Characterization, seed: int,
                 workload: Mapping[str, object] | None = None) -> WorkloadObservation:
    """Run one seed of ``workload`` (default: the profile's) and read back what it stored."""
    job = SimulationJob(job_id=f"characterization-{profile.name}-{seed}", definition=profile.definition,
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(dict(profile.config), workload={**(workload or profile.workload), "seed": seed})
    for index in range(profile.triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return observe_job(job)


def characterize(profile: Characterization, seeds: Sequence[int], *,
                 generated: Mapping[str, object] | None = None) -> dict[str, object]:
    """Run every seed and test the pooled runs against the profile's own workload.

    ``generated`` replaces the workload the runs are generated with, while the
    expectations still come from ``profile.workload``: a planted bias that the
    report must detect (the power check).
    """
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("seeds must be a non-empty list of distinct integers")
    reference = WorkloadSpec.model_validate(dict(profile.workload))
    observations = []
    for seed in seeds:
        observation = observe_seed(profile, seed, generated)
        observations.append(replace(observation, spec=reference.with_seed(seed)))
    return report(profile, observations, generated=generated)
