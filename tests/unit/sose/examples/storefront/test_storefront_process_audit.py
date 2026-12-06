"""#737: the Storefront process manifest reaches PC5 with one finite resource, and every claim has a source."""
from __future__ import annotations

from pathlib import Path

from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessMaturity,
)
from sose.examples.storefront.metric_catalog import BY_ID
from sose.examples.storefront.process_audit import process_manifest

ROOT = Path(__file__).resolve().parents[5]


def test_the_audit_reaches_pc5_with_the_sku_allocation_as_its_resource():
    manifest = process_manifest()
    assert manifest.domain == "storefront"
    assert manifest.assessment_complete and not manifest.is_maturity_lower_bound
    assert manifest.maturity is ProcessMaturity.PC5_OBSERVABLE
    assert manifest.resources == frozenset({"sku_allocation"})
    assert {ProcessEvidence.FINITE_RESOURCES, ProcessEvidence.CAPACITY_CONTENTION} <= manifest.evidence
    assert ProcessEvidence.CROSS_DOMAIN_EXECUTION in manifest.missing_for(ProcessMaturity.PC6_COMPOSABLE)


def test_every_claim_has_an_existing_source():
    manifest = process_manifest()
    pc0 = PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC0_REGISTERED]
    assert set(manifest.evidence_sources) == set(manifest.evidence - pc0)
    paths = {path for sources in manifest.evidence_sources.values() for path in sources}
    assert (ROOT / manifest.specification_path).is_file()
    assert sorted(path for path in paths if not (ROOT / path).is_file()) == []


def test_every_kpi_is_a_derived_metric():
    for kpi in process_manifest().kpis:
        assert BY_ID[kpi].derivability == "derived", kpi
