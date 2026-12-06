"""The Sales Pipeline process manifest is complete and every claim has a source (#732)."""

from __future__ import annotations

from pathlib import Path

from sose.examples.process_manifest import ProcessMaturity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.metric_catalog import BY_ID, Derivability
from sose.examples.sales_pipeline.process_audit import process_manifest

ROOT = Path(__file__).resolve().parents[5]


def test_the_manifest_is_audited_at_pc5() -> None:
    manifest = process_manifest()
    assert manifest.domain == v.DOMAIN_NAME
    assert manifest.maturity is ProcessMaturity.PC5_OBSERVABLE
    assert manifest.assessment_complete and not manifest.is_maturity_lower_bound
    assert manifest.missing_for(ProcessMaturity.PC6_COMPOSABLE)
    assert not manifest.ingress_contracts and not manifest.egress_contracts


def test_every_declared_source_exists() -> None:
    manifest = process_manifest()
    paths = {path for sources in manifest.evidence_sources.values() for path in sources}
    assert (ROOT / manifest.specification_path).is_file()
    assert sorted(path for path in paths if not (ROOT / path).is_file()) == []


def test_kpis_resources_and_outcomes_name_real_things() -> None:
    manifest = process_manifest()
    assert all(BY_ID[kpi].derivability is Derivability.DERIVABLE for kpi in manifest.kpis)
    assert {v.rep_resource("x").split(":")[0]} == set(manifest.resources)
    assert manifest.terminal_outcomes <= {*v.OPPORTUNITY_FINAL_STATES, *v.LEAD_FINAL_STATES}
