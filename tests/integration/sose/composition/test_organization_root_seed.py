"""#943 part 2: an opt-in organization root seed for attested component jobs.

With a root seed each component's job runs on
``organization_component_seed(root, organization_id, component_id)`` and the
composition's seed manifest records the root. Without one nothing changes: the
same seeds, the same persisted bytes and the same manifest digest as before.
"""
from __future__ import annotations

import pytest

from sose.composition.organization_jobs import build_attested_component_jobs
from sose.core.randomness import organization_component_seed
from sose.jobs.seed_manifest import composition_seed_manifest
from sose.persistence.memory import MemoryPersistence
from tests.support import canonical_identity
from tests.support.organization_workers import (
    FULFILL,
    WAREHOUSE,
    _backend,
    admission,
    definition,
)

ORG = "org:equivalence"


def _jobs(store, root_seed=None):
    jobs = build_attested_component_jobs(
        definition(), store, backend_factory=_backend, worker_id="worker-1",
        root_seed=root_seed, **admission(),
    )
    return {job.scheduled.job_id: job for job in jobs}


def _initialized(root_seed=None, configs=None):
    store = MemoryPersistence()
    jobs = _jobs(store, root_seed)
    for job_id, job in jobs.items():
        job.initialize((configs or {}).get(job_id, {}))
    return store, jobs


def _config(job):
    sim = job.runner.job
    return sim.definition.config_model.model_validate_json(sim.state().config_json)


def _manifest(jobs, root_seed=None):
    return composition_seed_manifest(
        ORG, [job.runner.job for job in jobs.values()], root_seed=root_seed,
    )


def test_root_seed_gives_each_component_its_derived_seed() -> None:
    _, jobs = _initialized(root_seed=7)
    expected = {
        FULFILL: organization_component_seed(7, ORG, "fulfillment"),
        WAREHOUSE: organization_component_seed(7, ORG, "warehouse"),
    }
    assert {job_id: job.seed for job_id, job in jobs.items()} == expected
    assert {job_id: _config(job).random_seed for job_id, job in jobs.items()} == expected
    assert len(set(expected.values())) == 2


def test_same_root_same_seeds_other_root_varies_every_component() -> None:
    _, first = _initialized(root_seed=7)
    _, again = _initialized(root_seed=7)
    _, other = _initialized(root_seed=8)
    seeds = {job_id: _config(job).random_seed for job_id, job in first.items()}
    assert seeds == {job_id: _config(job).random_seed for job_id, job in again.items()}
    for job_id, job in other.items():
        assert _config(job).random_seed != seeds[job_id]
    assert _manifest(first, 7).digest() == _manifest(again, 7).digest()
    assert _manifest(first, 7).digest() != _manifest(other, 8).digest()


def test_manifest_records_the_root_and_derived_children() -> None:
    _, jobs = _initialized(root_seed=7)
    manifest = _manifest(jobs, 7).to_dict()
    assert (manifest["root_seed"], manifest["root_source"]) == (7, "explicit")
    assert [child["source"] for child in manifest["children"]] == ["derived", "derived"]
    assert [child["seed"] for child in manifest["children"]] == [
        organization_component_seed(7, ORG, "fulfillment"),
        organization_component_seed(7, ORG, "warehouse"),
    ]


def test_explicit_config_seed_wins_and_is_recorded_as_explicit() -> None:
    _, jobs = _initialized(root_seed=7, configs={WAREHOUSE: {"random_seed": 99}})
    assert _config(jobs[WAREHOUSE]).random_seed == 99
    sources = {child.component_id: child.source for child in _manifest(jobs, 7).children}
    assert sources == {FULFILL: "derived", WAREHOUSE: "explicit"}


def test_seeded_config_keeps_validated_configs_and_other_fields() -> None:
    _, jobs = _initialized(root_seed=7)
    job = jobs[FULFILL]
    config = _config(job)
    assert job.seeded_config(None) == {"random_seed": job.seed}
    assert job.seeded_config({"tick_step": "PT2H"}) == {"tick_step": "PT2H", "random_seed": job.seed}
    fresh = type(config).model_validate({})
    assert job.seeded_config(fresh).random_seed == job.seed
    explicit = type(config).model_validate({"random_seed": 5})
    assert job.seeded_config(explicit) is explicit


def test_without_a_root_seed_nothing_changes() -> None:
    # Today's path: the runner initialized directly with the domain defaults.
    before = MemoryPersistence()
    for job in _jobs(before).values():
        job.runner.initialize({})
        for index in range(2):
            job.runner.run_trigger(trigger_id=f"{job.scheduled.job_id}:{index}")
    after, jobs = _initialized()
    for job in jobs.values():
        assert job.seed is None
        assert job.seeded_config({}) == {}
        for index in range(2):
            job.runner.run_trigger(trigger_id=f"{job.scheduled.job_id}:{index}")
    assert canonical_identity._collections(after) == canonical_identity._collections(before)
    manifest = _manifest(jobs)
    assert (manifest.root_seed, manifest.root_source) == (None, None)
    assert {child.source for child in manifest.children} == {"domain_default"}
    assert manifest.digest() == _manifest(_jobs(before)).digest()


def test_root_seed_manifest_needs_attested_jobs() -> None:
    from sose.backends.simpy import SimPyBackend
    from sose.examples.catalog import builtin_catalog
    from sose.jobs.runner import SimulationJob

    job = SimulationJob(job_id="plain", definition=builtin_catalog().get("airports"),
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    with pytest.raises(ValueError, match="no organization attestation"):
        composition_seed_manifest(ORG, [job], root_seed=7)


def test_derived_seed_passes_a_capped_config_and_initializes() -> None:
    # Fleet caps random_seed at 2**63 - 1; the unmasked derivation of this
    # component would exceed it.
    from sose.backends.simpy import SimPyBackend
    from sose.core.randomness import scoped_seed
    from sose.examples.fleet_management.definition import definition as fleet
    from sose.examples.fleet_management.domain_config import MAX_SEED, FleetDomainConfig
    from sose.jobs.runner import SimulationJob

    assert scoped_seed(7, "org", "a") > MAX_SEED
    seed = organization_component_seed(7, "org", "a")
    assert FleetDomainConfig.model_validate({"random_seed": seed}).random_seed == seed
    job = SimulationJob(job_id="org:fleet", definition=fleet, persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    state = job.initialize({"random_seed": seed})
    assert fleet.config_model.model_validate_json(state.config_json).random_seed == seed
