"""The Audit, CAPA and complaints process manifest is complete and every claim has a source (#738)."""

from __future__ import annotations

from pathlib import Path

from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.metric_catalog import BY_ID, Derivability
from sose.examples.audit_capa_complaints.process_audit import process_manifest
from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.process_manifest import ProcessMaturity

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
    assert set(manifest.resources) == {v.ENGINEER_RESOURCE}
    finals = {"closed", "cancelled", "observation", "withdrawn", "merged"}
    assert manifest.terminal_outcomes == finals


def test_the_domain_is_admitted_only_by_the_metric_catalog() -> None:
    assert v.DOMAIN_NAME in metric_domain_catalog().names()
    assert v.DOMAIN_NAME not in builtin_catalog().names()
