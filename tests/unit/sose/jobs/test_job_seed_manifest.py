"""Seed manifests of simulation jobs (#943 part 4): provenance only."""

from __future__ import annotations

import json

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.jobs.runner import SimulationJob
from sose.jobs.seed_manifest import (
    SEED_MANIFEST_FILENAME,
    composition_seed_manifest,
    config_seed_manifest,
    job_seed_manifest,
    write_seed_manifest,
)
from sose.persistence.memory import MemoryPersistence
from tests.support import canonical_identity


def _job(domain: str, job_id: str, config: dict | None = None, *, triggers: int = 2) -> SimulationJob:
    job = SimulationJob(
        job_id=job_id, definition=builtin_catalog().get(domain), persistence=MemoryPersistence(),
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    job.initialize(config or {})
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t-{index}")
    return job


def test_default_seed_is_recorded_with_its_source() -> None:
    manifest = job_seed_manifest(_job("airports", "airports-job", triggers=0))
    assert (manifest.component_id, manifest.domain) == ("airports-job", "airports")
    assert manifest.seed == 612
    assert manifest.source == "domain_default"
    assert manifest.config_fingerprint.startswith("sha256:")


def test_explicit_seed_is_recorded_as_explicit() -> None:
    manifest = job_seed_manifest(_job("airports", "airports-job", {"random_seed": 7}, triggers=0))
    assert (manifest.seed, manifest.source) == (7, "explicit")


def test_identical_runs_give_identical_digests() -> None:
    first = composition_seed_manifest("org", [_job("airports", "a"), _job("aviation", "b")])
    second = composition_seed_manifest("org", [_job("airports", "a"), _job("aviation", "b")])
    assert first.digest() == second.digest()


def test_changing_one_child_seed_changes_the_parent_digest() -> None:
    base = composition_seed_manifest("org", [_job("airports", "a", triggers=0), _job("aviation", "b", triggers=0)])
    changed = composition_seed_manifest(
        "org", [_job("airports", "a", triggers=0), _job("aviation", "b", {"random_seed": 714}, triggers=0)],
    )
    assert base.digest() != changed.digest()
    assert base.children[0] == changed.children[0]


def test_child_order_does_not_change_the_parent_digest() -> None:
    jobs = [_job("airports", "a", triggers=0), _job("aviation", "b", triggers=0)]
    assert composition_seed_manifest("org", jobs).digest() == composition_seed_manifest("org", jobs[::-1]).digest()


def test_config_change_without_seed_change_changes_the_fingerprint() -> None:
    definition = builtin_catalog().get("airports")
    config = definition.config_model.model_validate({})
    other = config.model_copy(update={"tick_step": config.tick_step * 2})
    first = config_seed_manifest("a", "airports", config)
    second = config_seed_manifest("a", "airports", other)
    assert first.seed == second.seed
    assert first.digest() != second.digest()


def test_building_a_manifest_changes_no_persisted_bytes() -> None:
    job = _job("airports", "airports-job")
    before = canonical_identity._collections(job.persistence)
    job_seed_manifest(job)
    assert canonical_identity._collections(job.persistence) == before


def test_uninitialized_job_has_no_manifest() -> None:
    job = SimulationJob(
        job_id="fresh", definition=builtin_catalog().get("airports"), persistence=MemoryPersistence(),
        backend_factory=lambda at: SimPyBackend(origin=at),
    )
    with pytest.raises(ValueError, match="not initialized"):
        job_seed_manifest(job)


def test_write_seed_manifest(tmp_path) -> None:
    manifest = composition_seed_manifest("org", [_job("airports", "a", triggers=0)])
    path = write_seed_manifest(manifest, tmp_path)
    assert path == tmp_path / SEED_MANIFEST_FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["digest"] == manifest.digest()
    assert data["children"][0]["seed"] == 612
