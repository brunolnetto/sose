"""Print the current values of the #784 audit's snapshot tables (§4.2 and §4.3).

docs/architecture/organization-assets-baseline-audit.md records these tables as a
snapshot at its baseline commit. This script recomputes them from the code so the
snapshot can be compared with the present state; it asserts nothing. It also
reports whether the concepts the audit found absent are still absent.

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
from sose.examples.process_manifest import builtin_process_manifests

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
    present = defined_absent_classes()
    print("Classes reportadas como ausentes e agora definidas:", sorted(present) or "nenhuma")


if __name__ == "__main__":
    main()
