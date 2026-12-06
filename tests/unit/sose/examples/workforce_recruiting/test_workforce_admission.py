"""#734: how the workforce domain is admitted, and the evidence that admits it.

The domain is admitted by ``metric_domain_catalog()`` and kept out of
``builtin_catalog()``, whose domain list the #702 byte-identity baseline pins. The
process manifest, reference contract and attested run below are therefore checked
here instead of through the builtin-driven lists.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sose.backends.simpy import SimPyBackend
from sose.core.attestation_chain import ATTRIBUTES_EVENT
from sose.core.transition_authority import ATTESTATION_EVENT, TransitionAuthority
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessMaturity,
    builtin_process_manifests,
)
from sose.examples.workforce_recruiting.definition import definition
from sose.examples.workforce_recruiting.process_audit import process_manifest
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.testing.conformance import ReferenceCapability as C
from sose.testing.conformance import ReferenceContract, validate_reference_contract

ROOT = Path(__file__).resolve().parents[5]
NOW = datetime(2026, 11, 22, tzinfo=UTC)
AUTHORITY = TransitionAuthority("engine:workforce", "workforce-key:v1", b"0123456789abcdef" * 2)
CHAIN = ("entity.state_transition", ATTESTATION_EVENT, ATTRIBUTES_EVENT)
_UNIT = "tests/unit/sose/examples/workforce_recruiting/"
_INTEGRATION = "tests/integration/sose/examples/workforce_recruiting/"
_E2E = "tests/e2e/sose/examples/workforce_recruiting/"

CONTRACT = ReferenceContract(
    domain="Workforce and Recruiting",
    package="sose.examples.workforce_recruiting",
    docs_dir="docs/examples/workforce-recruiting",
    runtime_entrypoints=("build_runtime", "seed_reference"),
    capabilities=frozenset({
        C.STATECHARTS, C.HAPPY_PATH, C.SAD_PATHS, C.RESTART_EQUIVALENCE, C.RESOURCES,
        C.SCHEDULED_WORK, C.ILLEGAL_PREREQUISITES, C.PROBABILISTIC_TRANSITIONS,
    }),
    evidence={
        C.STATECHARTS: (_UNIT + "test_workforce_statecharts.py",),
        C.HAPPY_PATH: (_INTEGRATION + "test_workforce_happy_path.py",),
        C.SAD_PATHS: (_INTEGRATION + "test_workforce_sad_paths.py",),
        C.RESTART_EQUIVALENCE: (_E2E + "test_workforce_restart_equivalence.py",
                                _INTEGRATION + "test_workforce_durable_backends.py"),
        C.RESOURCES: (_INTEGRATION + "test_workforce_sad_paths.py",),
        C.SCHEDULED_WORK: (_E2E + "test_workforce_restart_equivalence.py",),
        C.ILLEGAL_PREREQUISITES: (_UNIT + "test_workforce_statecharts.py",),
        C.PROBABILISTIC_TRANSITIONS: (_UNIT + "test_workforce_workload.py",),
    },
)


def test_the_domain_is_admitted_by_the_metric_catalog_and_not_the_builtin_one():
    assert metric_domain_catalog().get("workforce_recruiting") is definition
    assert "workforce_recruiting" not in builtin_catalog().names()
    assert "workforce_recruiting" not in builtin_process_manifests()


def test_the_process_manifest_is_a_complete_pc5_canonical_with_existing_evidence():
    manifest = process_manifest()
    assert manifest.domain == definition.name
    assert manifest.maturity is ProcessMaturity.PC5_OBSERVABLE
    assert manifest.is_complete_process_canonical and not manifest.is_maturity_lower_bound
    # Every claim beyond the PC0 registered-runtime baseline names its evidence.
    baseline = PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC0_REGISTERED]
    assert set(manifest.evidence) - set(manifest.evidence_sources) <= baseline
    paths = {path for paths in manifest.evidence_sources.values() for path in paths}
    assert manifest.specification_path == "docs/examples/workforce-recruiting/specification.md"
    for path in paths | {manifest.specification_path}:
        assert (ROOT / path).is_file(), path
    assert {"recruiter", "interviewer"} <= manifest.resources
    assert all(kpi.startswith("hr.") for kpi in manifest.kpis)


def test_the_reference_contract_validates():
    assert validate_reference_contract(CONTRACT, repo_root=ROOT) == ()


def test_the_domain_runs_attested_and_every_chain_verifies():
    store = MemoryPersistence()
    job = SimulationJob(job_id="workforce-attested", definition=definition, persistence=store,
                        backend_factory=lambda at: SimPyBackend(origin=at),
                        transition_authority=AUTHORITY)
    job.initialize({"random_seed": 3})
    for index in range(30):
        job.run_trigger(trigger_id=f"t{index}", triggered_at=NOW)
    events = store.events()
    keys = {(e.entity_type, e.entity_id) for e in events
            if e.name in ("entity.state_transition", ATTRIBUTES_EVENT)}
    assert keys
    for key in keys:
        own = [e for e in events if (e.entity_type, e.entity_id) == key and e.name in CHAIN]
        AUTHORITY.verify_history(events=own, entity=store.entity(*key))
    assert any(e.name == ATTRIBUTES_EVENT for e in events)
