"""#733: the Marketing funnel process manifest stops at PC2 and every claim has a source."""
from __future__ import annotations

from pathlib import Path

from sose.examples.marketing_funnel.metric_catalog import BY_ID
from sose.examples.marketing_funnel.process_audit import process_manifest
from sose.examples.process_manifest import (
    PROCESS_MATURITY_REQUIREMENTS,
    ProcessEvidence,
    ProcessMaturity,
)

ROOT = Path(__file__).resolve().parents[5]


def test_the_audit_stops_at_pc2_because_the_domain_owns_no_finite_resource():
    manifest = process_manifest()
    assert manifest.domain == "marketing_funnel"
    assert manifest.assessment_complete and not manifest.is_maturity_lower_bound
    assert manifest.maturity is ProcessMaturity.PC2_PROCESS
    assert manifest.trigger == "visitor_arrived"
    assert manifest.resources == frozenset()
    assert ProcessEvidence.FINITE_RESOURCES in manifest.missing_for(ProcessMaturity.PC3_OPERATIONAL)
    assert manifest.missing_for(ProcessMaturity.PC2_PROCESS) == frozenset()
    assert {ProcessEvidence.RESTART_EQUIVALENCE, ProcessEvidence.FAULT_RECOVERY} <= manifest.evidence


def test_every_claim_has_an_existing_source():
    manifest = process_manifest()
    pc0 = PROCESS_MATURITY_REQUIREMENTS[ProcessMaturity.PC0_REGISTERED]
    assert set(manifest.evidence_sources) == set(manifest.evidence - pc0)
    paths = {path for sources in manifest.evidence_sources.values() for path in sources}
    assert (ROOT / manifest.specification_path).is_file()
    assert sorted(path for path in paths if not (ROOT / path).is_file()) == []


def test_every_kpi_is_a_derived_catalog_metric():
    for kpi in process_manifest().kpis:
        assert BY_ID[f"marketing.{kpi}"].derivability == "derived", kpi
