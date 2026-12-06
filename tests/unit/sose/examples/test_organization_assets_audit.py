"""Keep the #784 organization-assets audit in sync with the code it inventories.

The audit (docs/architecture/organization-assets-baseline-audit.md) is a factual
inventory. Every path and symbol it cites must exist, and the canonical-domain
organization matrix Markdown must keep matching its versioned JSON. The §4.2/§4.3
tables are snapshots at the audit's baseline commit: only the entities they name
are checked here; scripts/organization_assets_audit_tables.py prints current values.
"""
from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import builtin_process_manifests

ROOT = Path(__file__).resolve().parents[4]
AUDIT = ROOT / "docs/architecture/organization-assets-baseline-audit.md"
MATRIX_MD = ROOT / "docs/architecture/canonical-domain-organization-matrix.md"
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"

EVIDENCE_CLASSES = {"EXE", "CTR", "NOR", "HIP", "HIS", "LAC"}


def _audit() -> str:
    return AUDIT.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    following = text.find("\n#", start + len(heading))
    return text[start:] if following == -1 else text[start:following]


def _matrix() -> dict:
    return json.loads(MATRIX_JSON.read_text(encoding="utf-8"))


@cache
def _top_level_names(path: Path) -> frozenset[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return frozenset(names)


def _cited_references() -> list[str]:
    tokens = re.findall(r"`([^`\s]+)`", _audit())
    return sorted({t for t in tokens if t.split("/", 1)[0] in {"src", "tests", "docs"}})


def test_every_cited_path_and_symbol_exists() -> None:
    references = _cited_references()
    assert references, "audit must cite concrete repository evidence"
    missing = []
    for reference in references:
        path, _, symbol = reference.partition("::")
        matches = list(ROOT.glob(path)) if "*" in path else [ROOT / path]
        present = bool(matches) and all(match.exists() for match in matches)
        if not present or (symbol and symbol not in _top_level_names(matches[0])):
            missing.append(reference)
    assert not missing, f"audit cites evidence absent from the tree: {missing}"


def test_inventory_rows_use_only_declared_evidence_classes() -> None:
    rows = re.findall(r"^\| (A\d+) \| (.+) \|$", _section(_audit(), "## 2. Inventário"), re.MULTILINE)
    assert len(rows) >= 20
    assert len({row_id for row_id, _ in rows}) == len(rows)
    for row_id, rest in rows:
        columns = [column.strip() for column in rest.split(" | ")]
        assert len(columns) == 4, row_id
        assert columns[2].strip("`") in EVIDENCE_CLASSES, (row_id, columns[2])


def _markdown_domain_rows() -> dict[str, tuple]:
    rows = re.findall(
        r"^\| \[`(\w+)`\]\([^)]*\) \| ([^|]+) \| (\S+) \| ([^|]+) \| ([^|]+) \|$",
        MATRIX_MD.read_text(encoding="utf-8"), re.MULTILINE,
    )
    return {domain: (canon, pc, res, edges) for domain, canon, pc, res, edges in rows}


def test_matrix_markdown_domain_rows_match_json() -> None:
    matrix = _matrix()
    short_to_id = {c["short"]: c["id"] for c in matrix["canonicals"]}
    rows = _markdown_domain_rows()
    assert set(rows) == {d["id"] for d in matrix["domains"]}
    for domain in matrix["domains"]:
        canon, pc, resources, edges = rows[domain["id"]]
        audit = domain["audit"]
        assert [short_to_id[s.strip()] for s in canon.split("+")] == (
            domain["canonical_pattern_hypotheses"]
        ), domain["id"]
        assert pc.rstrip("*") == audit["maturity"], domain["id"]
        if audit.get("resources") is None:
            assert resources.strip().startswith("?") and edges.strip() == "?", domain["id"]
            continue
        assert sorted(re.findall(r"`(\w+)`", resources)) == sorted(audit["resources"])
        assert edges.strip() == (
            f"{len(audit['ingress_contracts'])} in / {len(audit['egress_contracts'])} out"
        ), domain["id"]


def test_matrix_markdown_organization_rows_match_json() -> None:
    matrix = _matrix()
    rows = re.findall(
        r"^\| \*\*([^*]+)\*\* \(`(\w+)`\) \| ([^|]+) \| ([^|]+) \|$",
        MATRIX_MD.read_text(encoding="utf-8"), re.MULTILINE,
    )
    by_id = {org["id"]: org for org in matrix["organizations"]}
    assert [row[1] for row in rows] == [org["id"] for org in matrix["organizations"]]
    for label, org_id, components, status in rows:
        org = by_id[org_id]
        assert label == org["label"]
        assert re.findall(r"`(\w+)`", components) == [
            component["domain"] for component in org["process_components"]
        ]
        template = org["composition_status"] == "domain_composition_template"
        assert status.strip().startswith("Template de composição") is template, org_id


def test_matrix_markdown_flow_tables_match_json() -> None:
    text = MATRIX_MD.read_text(encoding="utf-8")
    for flow in _matrix()["composed_flows"]:
        section = _section(text, f"### `{flow['id']}`")
        rows = set(re.findall(r"^\| `(\w+)` \| `(\w+)` \| `([\w.]+)\.v(\d+)` \|$", section, re.MULTILINE))
        assert rows == {
            (r["producer"], r["consumer"], r["contract_name"], str(r["contract_version"]))
            for r in flow["boundary_registrations"]
        }, flow["id"]
        assert flow["implementation_path"] in section
        assert set(re.findall(r"\]\(\.\./\.\./(tests/[^)]+)\)", section)) == set(flow["test_paths"])


def test_snapshot_tables_cite_only_existing_domains_and_contracts() -> None:
    """§4.2/§4.3 are dated snapshots: their values are not asserted, their entities are."""
    catalog, manifests = builtin_catalog(), builtin_process_manifests()
    audit = _audit()
    admission = re.findall(
        r"^\| `(\w+)` \| \d+ \| (?:sim|não) \| [\w-]+ \|$", _section(audit, "### 4.2"), re.MULTILINE,
    )
    assert admission
    for domain in admission:
        assert domain in catalog.names(kind="domain"), domain
        assert domain in manifests, domain
    contracts = re.findall(
        r"^\| `(\w+)` \| `(\w+)` \| `(\w+)` \| `([\w.]+)\.v(\d+)` \| (?:sim|não) \| (?:sim|não) \|$",
        _section(audit, "### 4.3"), re.MULTILINE,
    )
    assert contracts
    registered = {
        (flow["id"], r["producer"], r["consumer"], r["contract_name"], str(r["contract_version"]))
        for flow in _matrix()["composed_flows"] for r in flow["boundary_registrations"]
    }
    for row in contracts:
        assert row[1] in manifests and row[2] in manifests, row
        assert row in registered, row
