"""#735: the Software delivery process manifest reaches PC5 and every claim has a source."""
from __future__ import annotations

from pathlib import Path

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessMaturity,
)
from sose.examples.software_delivery.metric_catalog import BY_ID
from sose.examples.software_delivery.process_audit import process_manifest

ROOT = Path(__file__).resolve().parents[5]


def test_the_domain_audits_at_pc5_with_its_three_finite_resources():
    manifest = process_manifest()
    assert manifest.domain == "software_delivery"
    assert manifest.assessment_complete and not manifest.is_maturity_lower_bound
    assert manifest.maturity is ProcessMaturity.PC5_OBSERVABLE
    assert manifest.resources == {"ci_runner", "production_deploy_lock", "on_call_responder"}
    assert {ProcessEvidence.FINITE_RESOURCES, ProcessEvidence.CAPACITY_CONTENTION} <= manifest.evidence
    assert manifest.missing_for(ProcessMaturity.PC6_COMPOSABLE)


def test_every_claim_has_an_existing_source():
    manifest = process_manifest()
    pc0 = PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC0_REGISTERED]
    assert set(manifest.evidence_sources) == set(manifest.evidence - pc0)
    paths = {path for sources in manifest.evidence_sources.values() for path in sources}
    assert (ROOT / manifest.specification_path).is_file()
    assert sorted(path for path in paths if not (ROOT / path).is_file()) == []


def test_every_kpi_is_a_derived_or_proxy_catalog_metric():
    for kpi in process_manifest().kpis:
        assert BY_ID[kpi].derivability in {"derived", "proxy"}, kpi


def test_the_specification_names_every_metric_state_and_resource():
    from sose.examples.software_delivery.foundation import REGISTERED_ENTITY_TYPES
    from sose.examples.software_delivery.metric_catalog import METRICS

    text = (ROOT / process_manifest().specification_path).read_text()
    assert all(f"`{metric.metric_id}`" in text for metric in METRICS)
    assert all(f"`{resource}`" in text for resource in process_manifest().resources)
    for entity_type in REGISTERED_ENTITY_TYPES:
        assert f"`{entity_type.name}`" in text
        for state in entity_type.chart_factory.states_map:
            assert state in text, (entity_type.name, state)
