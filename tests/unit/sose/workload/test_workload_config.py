"""#697: [domain.workload] in sose.toml, validation, plan and discovery (FR-5, FR-7)."""
from __future__ import annotations

from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.cli_validation import _validate_config
from sose.domain.warehouse import MemoryDomainWarehouse
from sose.examples.catalog import builtin_catalog
from sose.jobs.factory import build_job_from_file
from sose.jobs.plan import build_execution_plan_from_file
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

WORKLOAD_TOML = """
[domain.workload]
stream = "tickets"

[domain.workload.arrival]
kind = "deterministic"
interval = "PT20M"

[domain.workload.horizon]
max_cases = 5

[domain.workload.attributes.priority]
kind = "constant"
value = "high"
"""


def _write(tmp_path: Path, domain: str = "tutorial_job", workload: str = WORKLOAD_TOML) -> Path:
    path = tmp_path / "sose.toml"
    path.write_text(f"""
[domain]
name = "{domain}"
{workload}
[persistence]
adapter = "sqlite_incremental"

[persistence.options]
path = "state/job.sqlite3"

[runtime]
backend = "simpy"

[job]
id = "workload-job"
""", encoding="utf-8")
    return path


def _close(job):
    job.persistence.close()


def test_a_declarative_workload_job_runs_one_tick_per_build(tmp_path):
    path = _write(tmp_path)
    for _ in range(3):
        job = build_job_from_file(path)
        try:
            job.run_tick()
        finally:
            _close(job)
    job = build_job_from_file(path)
    try:
        cases = [e for e in job.persistence.entities() if e.entity_type == "tutorial_workload_job"]
        assert len(cases) == 5
        assert {c.attributes["priority"] for c in cases} == {"high"}
        assert '"stream":"tickets"' in job.state().workload_json
    finally:
        _close(job)


def test_editing_the_workload_after_initialization_is_refused(tmp_path):
    path = _write(tmp_path)
    _close(build_job_from_file(path))
    _write(tmp_path, workload=WORKLOAD_TOML.replace("max_cases = 5", "max_cases = 6"))
    with pytest.raises(ValueError, match="bootstrap-only"):
        build_job_from_file(path)


def test_validate_and_plan_report_the_workload(tmp_path):
    path = _write(tmp_path)
    assert _validate_config(path)["workload"]["arrival"]["kind"] == "deterministic"
    plan = build_execution_plan_from_file(path)
    assert plan["domain"]["workload"]["horizon"]["max_cases"] == 5


def test_validate_and_plan_omit_workload_for_canonical_jobs(tmp_path):
    path = _write(tmp_path, workload="")
    assert "workload" not in _validate_config(path)
    assert "workload" not in build_execution_plan_from_file(path)["domain"]


def test_validate_plan_and_apply_reject_an_unsupported_domain(tmp_path):
    path = _write(tmp_path, domain="dining_philosophers")
    for call in (_validate_config, build_execution_plan_from_file, build_job_from_file):
        with pytest.raises(ValueError, match="does not support workload mode"):
            call(path)
    store = SQLiteIncrementalPersistence(tmp_path / "state/job.sqlite3")
    try:
        assert store.job_state("workload-job") is None
    finally:
        store.close()


def test_discovery_states_workload_support():
    catalog = builtin_catalog()
    assert catalog.get("tutorial_job").describe_config()["workload"] == {
        "case_entity_type": "tutorial_workload_job",
        "arrival_command": "arrive",
        "attributes": {"effort": ["constant", "uniform"], "priority": ["categorical", "constant"]},
        "decision_points": {"admission": {
            "candidates": ["cancel", "start"], "weights": {"cancel": 0.1, "start": 0.9}, "bounds": {},
        }},
    }
    assert catalog.get("dining_philosophers").describe_config()["workload"] is None


@pytest.mark.parametrize("kwargs, message", [
    ({"domain_warehouse": MemoryDomainWarehouse()}, "domain warehouse"),
])
def test_unsupported_runtime_combinations_are_refused(kwargs, message):
    store = MemoryPersistence()
    job = SimulationJob(job_id="wl", definition=builtin_catalog().get("tutorial_job"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at), **kwargs)
    with pytest.raises(ValueError, match=message):
        job.initialize({}, workload={"arrival": {"kind": "schedule", "at": ["PT0S"]}})
    assert store.job_state("wl") is None


def test_a_spec_object_is_accepted_and_attested_jobs_are_refused():
    from sose.jobs.model import OrganizationJobAttestation
    from sose.workload import WorkloadSpec

    spec = WorkloadSpec.model_validate({"arrival": {"kind": "schedule", "at": ["PT0S"]}})
    store = MemoryPersistence()
    definition = builtin_catalog().get("tutorial_job")
    job = SimulationJob(job_id="wl", definition=definition, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at))
    assert job.initialize({}, workload=spec).workload_json == spec.with_seed(1701).canonical_json()
    attestation = OrganizationJobAttestation(
        organization_id="org", definition_fingerprint="f", config_epoch=0,
        component_id="c", owner_id="attested", domain_name="tutorial_job",
    )
    attested = SimulationJob(job_id="attested", definition=definition, persistence=store,
                             backend_factory=lambda at: SimPyBackend(origin=at),
                             organization_attestation=attestation)
    with pytest.raises(ValueError, match="attested jobs"):
        attested.initialize({}, workload=spec)
    assert store.job_state("attested") is None
    # A stored workload whose domain dropped support fails closed.
    from dataclasses import replace

    dropped = SimulationJob(job_id="wl", definition=replace(definition, workload=None),
                            persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    with pytest.raises(ValueError, match="no longer supports workload mode"):
        dropped._seed_for(store.job_state("wl"))
