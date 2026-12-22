"""Print the current values of the #784 audit's snapshot tables (§4.2 and §4.3).

docs/architecture/organization-assets-baseline-audit.md records these tables as a
snapshot at its baseline commit. This script recomputes them from the code so the
snapshot can be compared with the present state; it asserts nothing. It also
reports whether the concepts the audit found absent are still absent.

It also prints the expected #917 BPMN mapping result of each pilot registration
(docs/architecture/bpmn-sose-mapping-contract-v1.md §5).

Usage: python scripts/organization_assets_audit_tables.py
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import (
    OrganizationDefinition,
    ProcessComponent,
    validate_organization_admission,
)
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import ProcessEvidence, builtin_process_manifests

ROOT = Path(__file__).resolve().parents[1]
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
ABSENT_CLASSES = frozenset({"OrganizationInstance", "GenericEnterprise"})


def _yes_no(value: bool) -> str:
    return "sim" if value else "não"


def isolated_admission(domain: str, catalog, manifests) -> str:
    registered = catalog.get(domain).registered_entity_types
    chart = registered[0].chart_factory.__name__ if registered else "AuditProbeChart"
    definition = OrganizationDefinition(
        "org:audit-784", 1, (ProcessComponent("probe", domain, "owner:probe", (chart,)),),
    )
    try:
        validate_organization_admission(
            definition, catalog=catalog, manifests=manifests,
            consumers=BoundaryConsumerRegistry(),
        )
    except ValueError as error:
        if str(error).startswith("missing audited process manifest"):
            return "manifest-ausente"
        if str(error).startswith("unregistered StateChart"):
            return "statechart-nao-registrado"
        return f"recusado: {error}"
    return "admitido"


def admission_rows() -> list[str]:
    catalog, manifests = builtin_catalog(), builtin_process_manifests()
    rows = []
    for domain in sorted(manifests):
        charts = len(catalog.get(domain).registered_entity_types)
        complete = _yes_no(manifests[domain].assessment_complete)
        outcome = isolated_admission(domain, catalog, manifests)
        rows.append(f"| `{domain}` | {charts} | {complete} | {outcome} |")
    return rows


def contract_rows() -> list[str]:
    manifests = builtin_process_manifests()
    matrix = json.loads(MATRIX_JSON.read_text(encoding="utf-8"))
    rows = []
    for flow in matrix["composed_flows"]:
        for edge in flow["boundary_registrations"]:
            contract = f"{edge['contract_name']}.v{edge['contract_version']}"
            egress = _yes_no(contract in manifests[edge["producer"]].egress_contracts)
            ingress = _yes_no(contract in manifests[edge["consumer"]].ingress_contracts)
            rows.append(
                f"| `{flow['id']}` | `{edge['producer']}` | `{edge['consumer']}` "
                f"| `{contract}` | {egress} | {ingress} |"
            )
    return rows


class _FixtureStub:
    """Stands in for pilot fixtures: a registry is built, never dispatched."""

    def __getattr__(self, name: str) -> _FixtureStub:
        return self


def _pilot_registries() -> dict[str, BoundaryConsumerRegistry]:
    from sose.composition import trading_company_customer, trading_company_replenishment

    return {
        "trading_customer": trading_company_customer._registry(
            _FixtureStub(), owner_id="owner:audit"),
        "trading_replenishment": trading_company_replenishment._registry(
            _FixtureStub(), owner_id="owner:audit"),
    }


def _attested(manifest, direction: str, contract: str) -> bool:
    # Same three conditions as organization_admission._require_boundary_attested.
    evidence = {"egress": ProcessEvidence.EGRESS_CONTRACTS,
                "ingress": ProcessEvidence.INGRESS_CONTRACTS}[direction]
    declared = getattr(manifest, f"{direction}_contracts")
    return (evidence in manifest.evidence and contract in declared
            and bool(manifest.contract_sources(direction, contract)))


def _cycle_edges(edges: list[dict]) -> set[tuple[str, str]]:
    graph: dict[str, set[str]] = {}
    for edge in edges:
        graph.setdefault(edge["producer"], set()).add(edge["consumer"])

    def reaches(start: str, goal: str) -> bool:
        seen, frontier = set(), [start]
        while frontier:
            node = frontier.pop()
            if node == goal:
                return True
            if node not in seen:
                seen.add(node)
                frontier.extend(graph.get(node, ()))
        return False

    return {(e["producer"], e["consumer"]) for e in edges if reaches(e["consumer"], e["producer"])}


def _shared_domains(matrix: dict, flow: dict) -> set[str]:
    """Domains of more than one component of the flow's organization (M7)."""
    organization = next(o for o in matrix["organizations"]
                        if o["id"] == flow["organization_id"])
    domains = [c["domain"] for c in organization["process_components"]]
    return {d for d in domains if domains.count(d) > 1}


def mapping_diagnostics(flow: dict, edge: dict, manifests, registry, *,
                        admissible: dict[str, bool], shared: set[str]) -> list[str]:
    """Expected #917 mapping diagnostics of one pilot registration, in rule order.

    P6 is checked per domain, as ``isolated_admission`` does: the matrix names no
    StateChart, so a domain is admissible when it has an audited manifest and a registered
    chart. M7 uses the organization's ``process_components``. The wire alias (E1) is
    reported as ``CONTRACT_MISMATCH``, the code the validator uses (#940).
    """
    contract = f"{edge['contract_name']}.v{edge['contract_version']}"
    ends = (edge["producer"], edge["consumer"])
    codes = []
    if not all(admissible[domain] for domain in ends):
        codes.append("COMPONENT_NOT_ADMISSIBLE")
    if set(ends) & set(flow["boundary_domain_aliases"].values()):
        codes.append("CONTRACT_MISMATCH")
    if not _attested(manifests[edge["producer"]], "egress", contract):
        codes.append("EGRESS_NOT_ATTESTED")
    if not _attested(manifests[edge["consumer"]], "ingress", contract):
        codes.append("INGRESS_NOT_ATTESTED")
    registered = registry.contracts_for_source(
        source_domain=edge["producer"], destination_domain=edge["consumer"])
    if (edge["contract_name"], edge["contract_version"]) not in registered:
        codes.append("CONSUMER_NOT_REGISTERED")
    if set(ends) & shared:
        codes.append("SHARED_BOUNDARY_DOMAIN")
    if (edge["producer"], edge["consumer"]) in _cycle_edges(flow["boundary_registrations"]):
        codes.append("NOT_ADMITTED")
    return codes


def mapping_rows() -> list[str]:
    catalog, manifests = builtin_catalog(), builtin_process_manifests()
    matrix = json.loads(MATRIX_JSON.read_text(encoding="utf-8"))
    registries = _pilot_registries()
    admissible = {
        domain: isolated_admission(domain, catalog, manifests) == "admitido"
        for flow in matrix["composed_flows"] for edge in flow["boundary_registrations"]
        for domain in (edge["producer"], edge["consumer"])
    }
    rows = []
    for flow in matrix["composed_flows"]:
        shared = _shared_domains(matrix, flow)
        for edge in flow["boundary_registrations"]:
            contract = f"{edge['contract_name']}.v{edge['contract_version']}"
            codes = mapping_diagnostics(flow, edge, manifests, registries[flow["id"]],
                                        admissible=admissible, shared=shared)
            result = "mapped" if not codes else "unmapped"
            rows.append(
                f"| `{flow['id']}` | `{edge['producer']}` | `{edge['consumer']}` | `{contract}` "
                f"| {result} | {', '.join(f'`{c}`' for c in codes) or '—'} |"
            )
    return rows


def defined_absent_classes() -> set[str]:
    found = set()
    for path in sorted((ROOT / "src").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef) and node.name in ABSENT_CLASSES:
                found.add(f"{path.relative_to(ROOT)}::{node.name}")
    return found


def main() -> None:
    print("§4.2 — admissão isolada por domínio (estado atual)")
    print("\n".join(admission_rows()))
    print()
    print("§4.3 — contratos executados × atestados (estado atual)")
    print("\n".join(contract_rows()))
    print()
    print("#917 — mapeamento esperado dos registros dos pilotos (estado atual)")
    print("\n".join(mapping_rows()))
    print()
    present = defined_absent_classes()
    print("Classes reportadas como ausentes e agora definidas:", sorted(present) or "nenhuma")


if __name__ == "__main__":
    main()
