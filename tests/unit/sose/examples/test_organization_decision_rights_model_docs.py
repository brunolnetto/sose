"""Keep the #789 decision-rights model coherent, bound and documented.

Checks that the vocabulary is closed and matches the issue's scope, that the model pins
the #787 and #788 versions it binds to and reuses none of their ids for its own terms,
that the only external source is cited exactly as the #785 registry records it, that each
SOSE contract it names resolves in the code (and that admission really refuses policy
references), that no runtime governance exists in src/sose, and that the Markdown twin's
tables match the JSON.
"""
from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-decision-rights-model.v1.json"
MODEL_MD = ROOT / "docs/architecture/organization-decision-rights-model.md"
STRUCTURE_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
OPERATING_JSON = ROOT / "docs/architecture/organization-operating-model.v1.json"
REGISTRY_JSON = ROOT / "docs/architecture/organization-reference-frameworks.v1.json"
# Error codes shared with #787/#788 keep the same meaning there; every other id is new.
GENERIC_CODES = {
    "unknown_field", "duplicate_id", "invalid_structure", "unknown_vocabulary",
    "kind_not_allowed", "invalid_interval",
}


@cache
def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _model() -> dict:
    return _load(MODEL_JSON)


def _structure() -> dict:
    return _load(STRUCTURE_JSON)


def _operating() -> dict:
    return _load(OPERATING_JSON)


@cache
def _markdown() -> str:
    return MODEL_MD.read_text(encoding="utf-8")


def _code(items: list[str]) -> str:
    return ", ".join(f"`{item}`" for item in items)


def _ids(items: list[dict], key: str = "id") -> set[str]:
    return {item[key] for item in items}


def test_header_traceability_and_governance() -> None:
    model = _model()
    assert model["schema_version"] == 1
    assert re.fullmatch(r"\d+\.\d+\.\d+", model["model_version"])
    assert model["traceability"] == {
        "issue": 789, "parent": 781, "epic": 779, "depends_on": [787, 788],
        "related": [782, 783, 785, 786],
    }
    governance = model["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert governance["provenance"] == "sose_hipotese"
    assert model["reach"]["provenance"] == "sose_hipotese"
    assert all(r["provenance"] == "sose_hipotese" for r in model["roles"])
    assert f"`{model['model_version']}`" in _markdown()


def test_pins_the_787_and_788_models() -> None:
    for key, path, issue in (
        ("structure_model", STRUCTURE_JSON, 787), ("operating_model", OPERATING_JSON, 788),
    ):
        pin = _model()[key]
        assert ROOT / pin["path"] == path
        assert pin["model_version"] == _load(path)["model_version"] == "1.0.0"
        assert f"`{pin['model_version']}` (#{issue})" in _markdown()
    # #788 binds to the same #787 version this model pins.
    assert _operating()["structure_model"]["model_version"] == (
        _model()["structure_model"]["model_version"]
    )


def test_kinds_come_from_787_and_788() -> None:
    kinds = {t["id"]: t for t in _structure()["terms"] if t["term_type"] == "kind"}
    delegation = next(r for r in _structure()["relation_types"] if r["id"] == "delegation")
    service = next(
        r for r in _structure()["relation_types"] if r["id"] == "shared_service_provision"
    )
    model = _model()
    assert set(model["holder_kinds"]) == set(delegation["source_kinds"]) | set(
        delegation["target_kinds"]
    )
    assert set(model["affected_kinds"]) == set(_operating()["assessable_kinds"])
    assert set(model["participant_kinds"]) == set(model["holder_kinds"]) | set(
        model["affected_kinds"]
    )
    for field in ("holder_kinds", "affected_kinds", "participant_kinds"):
        assert all(kinds[k]["internal"] for k in model[field]), field
    providers = {p["id"]: p for p in model["provider_roles"]}
    assert set(providers["shared_service"]["node_kinds"]) == {
        k for k in service["source_kinds"] if kinds[k]["internal"]
    }
    assert set(providers["center_of_excellence"]["node_kinds"]) <= set(model["holder_kinds"])
    reach = set(model["reach"]["relations"])
    assert reach <= _ids(_structure()["relation_types"])
    assert reach == {r["id"] for r in _structure()["relation_types"] if r["hierarchy_views"]}


def test_the_fields_788_refuses_are_received_here() -> None:
    refused = {
        field for field, code in _operating()["reserved_fields"].items()
        if code == "decision_right_out_of_scope"
    }
    handoff = _model()["handoff_from_788"]
    assert set(handoff) == refused
    record_fields = _model()["record_fields"]
    for target in handoff.values():
        record, field = target.split(".")
        assert field in record_fields[record]["required"], target


def _own_ids() -> set[str]:
    model = _model()
    ids = set()
    for key in ("roles", "modes", "decision_classes", "rule_kinds", "policy_layers",
                "provider_roles", "hypotheses", "composition_rules", "gaps", "examples",
                "counterexamples"):
        ids |= _ids(model[key])
    return ids


def _foreign_ids() -> set[str]:
    structure, operating = _structure(), _operating()
    ids = set(structure["authority_kinds"]) | set(structure["binding_kinds"])
    for key in ("terms", "relation_types", "views", "examples", "counterexamples"):
        ids |= _ids(structure[key])
    for key in ("dimensions", "facets", "observables", "scales", "archetypes", "hypotheses",
                "composition_rules", "gaps", "examples", "counterexamples"):
        ids |= _ids(operating[key])
    ids |= {level["id"] for scale in operating["scales"] for level in scale["levels"]}
    return ids


def test_no_id_collides_with_787_or_788() -> None:
    assert not _own_ids() & _foreign_ids()
    codes = _ids(_model()["invariants"], "code")
    foreign_codes = _ids(_structure()["invariants"], "code") | _ids(
        _operating()["invariants"], "code",
    )
    assert codes & foreign_codes == GENERIC_CODES
    assert not (codes - GENERIC_CODES) & _foreign_ids()
    assert "decision_right_out_of_scope" not in codes


def _registry_source(source_id: str) -> dict:
    return next(s for s in _load(REGISTRY_JSON)["sources"] if s["id"] == source_id)


def test_external_source_is_cited_as_the_785_registry_records_it() -> None:
    registry = _load(REGISTRY_JSON)
    cited = set()
    for source in _model()["sources"]:
        assert ROOT / source["registry"] == REGISTRY_JSON
        assert source["registry_version"] == registry["registry_version"]
        entry = _registry_source(source["id"])
        assert source["claim_gate"] == entry["claim_gate"] == "citavel_com_ressalva"
        assert source["verification"] == {
            "edition": entry["edition"]["verification"],
            "date": entry["date"]["verification"],
            "primary_url": entry["primary_url"]["verification"],
        }
        if "verificado_na_fonte_primaria" not in source["verification"].values():
            assert source["caveat"] == "metadados não verificados na fonte primária"
        assert entry["category"] == "organizational_governance"
        assert entry["status"] != "draft" and entry["superseded_by"] is None
        cited.add(source["id"])
        assert source["id"] in _markdown()
    anchors = {r["external_anchor"] for r in _model()["roles"]} - {None}
    assert anchors <= cited
    # Only the top-level names come from the source, as its registry entry allows.
    assert anchors and {
        r["id"] for r in _model()["roles"] if r["external_anchor"]
    } == {"decision_right", "accountability"}


def test_vocabulary_is_closed_and_matches_the_issue() -> None:
    model = _model()
    assert _ids(model["decision_classes"]) == {
        "procurement", "pricing", "capacity_allocation", "workforce",
        "product_process_standards", "risk_compliance", "capital_investment",
    }
    assert _ids(model["modes"]) == {"central", "delegated", "local", "joint"}
    assert _ids(model["roles"]) == {
        "decision_right", "accountability", "execution_responsibility", "consultation_right",
        "information_right",
    }
    assert _ids(model["rule_kinds"]) == {"override", "veto", "escalation"}
    assert _ids(model["policy_layers"]) == {
        "global_policy", "local_exception", "configurable_parameter",
    }
    assert _ids(model["provider_roles"]) == {"shared_service", "center_of_excellence"}
    allocation = model["record_fields"]["allocation"]["required"]
    assert {r["field"] for r in model["roles"]} <= set(allocation)
    optional = set(model["record_fields"]["policy"]["optional"])
    assert set().union(*(p["fields"] for p in model["policy_layers"])) == optional
    codes = _ids(model["invariants"], "code")
    assert set(model["reserved_fields"].values()) <= codes
    record_fields = {
        f for spec in model["record_fields"].values() for f in spec["required"] + spec["optional"]
    }
    assert not set(model["reserved_fields"]) & record_fields


def _symbol(reference: str) -> tuple[ast.AST, str]:
    """Resolve `path::Name` or `path::Class.field` to its AST node and source."""
    path, symbol = reference.split("::")
    source = (ROOT / path).read_text(encoding="utf-8")
    owner, _, field = symbol.partition(".")
    tree = ast.parse(source)
    node = next(
        n for n in tree.body
        if isinstance(n, ast.ClassDef | ast.FunctionDef) and n.name == owner
    )
    if field:
        assert any(
            isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            and item.target.id == field
            for item in node.body
        ), reference
    return node, ast.get_source_segment(source, node)


@pytest.mark.parametrize(
    "mapping", _load(MODEL_JSON)["sose_mapping"],
    ids=[m["sose_contract"] for m in _load(MODEL_JSON)["sose_mapping"]],
)
def test_sose_contracts_resolve_in_the_code(mapping: dict) -> None:
    _, segment = _symbol(mapping["sose_contract"])
    if mapping["code_evidence"]:
        assert mapping["code_evidence"] in segment


def test_admission_refuses_policy_references_at_runtime() -> None:
    from sose.composition.organization import (
        OperationalConfigReference,
        OrganizationDefinition,
        ProcessComponent,
    )
    from sose.composition.organization_admission import validate_organization_admission

    definition = OrganizationDefinition(
        organization_id="OD-789", version=1, config_epoch=1,
        components=(ProcessComponent("c1", "procurement", "owner-1", ("PurchaseOrder",)),),
        operational_configs=(OperationalConfigReference(
            component_id="c1", kind="policy", reference_id="u_pol_proc", reference_version=1,
            source_sha256="0" * 64, config_epoch=1,
        ),),
    )
    with pytest.raises(ValueError, match="require audited runtime admission"):
        validate_organization_admission(definition, catalog=None, manifests=None, consumers=None)


def test_no_runtime_governance_in_src() -> None:
    forbidden_names = re.compile(r"governance|decision_?right|delegation", re.IGNORECASE)
    for path in sorted((ROOT / "src/sose").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef | ast.FunctionDef):
                assert not forbidden_names.search(node.name), f"{path}:{node.name}"


# --------------------------------------------------------------------- markdown


def _section(heading: str) -> str:
    text = _markdown()
    start = text.index(heading)
    level = len(heading.split(" ", 1)[0])
    following = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(text, start + len(heading))
    return text[start:] if following is None else text[start:following.start()]


def _table_rows(section: str) -> list[list[str]]:
    """Rows of every table in `section`, header rows excluded."""
    rows = []
    for block in re.split(r"\n\n", section):
        lines = [line for line in block.splitlines() if line.startswith("| ")]
        rows += [line[2:-2].split(" | ") for line in lines[2:]]
    return rows


def _cells(items: list[str]) -> str:
    return _code(items) or "—"


def test_markdown_binding_roles_and_modes_match_json() -> None:
    model = _model()
    assert _table_rows(_section("## 2.")) == [
        [f"`{k}`", f"`{v}`"] for k, v in model["handoff_from_788"].items()
    ]
    assert model["reach"]["rule"] in _section("## 2.")
    assert _table_rows(_section("## 3.")) == [
        [f"`{r['id']}`", r["label"], f"`{r['field']}`", r["definition"], r["not_confused_with"],
         f"`{r['external_anchor']}`" if r["external_anchor"] else "—"]
        for r in model["roles"]
    ]
    assert _table_rows(_section("## 4.")) == [
        [f"`{m['id']}`", m["label"], m["definition"], m["holders"], m["reach"]]
        for m in model["modes"]
    ]
    assert _table_rows(_section("## 5.")) == [
        [f"`{c['id']}`", c["label"], c["examples"]] for c in model["decision_classes"]
    ]


def test_markdown_rules_policies_and_providers_match_json() -> None:
    model = _model()
    assert _table_rows(_section("## 6.")) == [
        [f"`{k['id']}`", k["label"], k["definition"], k["who"]] for k in model["rule_kinds"]
    ]
    assert _table_rows(_section("## 7.")) == [
        [f"`{p['id']}`", p["label"], _code(p["fields"]), p["definition"], p["who_changes"]]
        for p in model["policy_layers"]
    ]
    assert _table_rows(_section("## 8.")) == [
        [f"`{p['id']}`", p["label"], _code(p["node_kinds"]), p["definition"], p["basis"],
         p["not"]]
        for p in model["provider_roles"]
    ]
    assert _table_rows(_section("### 9.1")) == [
        [h["id"], h["statement"]] for h in model["hypotheses"]
    ]
    assert _table_rows(_section("### 9.2")) == [
        [r["id"], r["topic"], r["rule"]] for r in model["composition_rules"]
    ]


def test_markdown_records_and_invariants_match_json() -> None:
    model = _model()
    assert _table_rows(_section("### 10.1")) == [
        [f"`{name}`", _code(spec["required"]), _code(spec["optional"]) or "—"]
        for name, spec in model["record_fields"].items()
    ] + [[f"`{field}`", f"`{code}`"] for field, code in model["reserved_fields"].items()]
    assert _table_rows(_section("### 10.2")) == [
        [f"`{i['code']}`", i["rule"]] for i in model["invariants"]
    ]


def test_markdown_matrix_matches_every_allocation() -> None:
    examples = _model()["examples"]
    matrix = [
        [f"`{a['id']}`", f"`{a['decision_class']}`", a["decision_scope"], f"`{a['mode']}`",
         _cells(a["holders"]),
         f"`{a['accountable']}`", _cells(a["executes"]), _cells(a["affected"]),
         _cells(a["consulted"]), _cells(a["informed"]), f"`{e['id']}`"]
        for e in examples for a in e["allocations"]
    ]
    rules = [
        [f"`{r['id']}`", f"`{r['kind']}`", f"`{r['allocation']}`", f"`{r['by']}`", r["trigger"]]
        for e in examples for r in e["rules"]
    ]
    policies = [
        [f"`{p['id']}`", f"`{p['layer']}`", f"`{p['decision_class']}`", f"`{p['owner']}`",
         _code(p["applies_to"]), f"`{p['parent']}`" if p.get("parent") else "—", p["statement"]]
        for e in examples for p in e["policies"]
    ]
    providers = [
        [f"`{p['id']}`", f"`{p['role']}`", f"`{p['node']}`", p["capability"],
         _code(p["consumers"])]
        for e in examples for p in e["providers"]
    ]
    assert _table_rows(_section("## 11.")) == matrix + rules + policies + providers


def test_markdown_examples_gaps_and_policy_match_json() -> None:
    model = _model()
    assert _table_rows(_section("## 12.")) == [
        [f"`{e['id']}`", f"`{e['expected_reading']}`", str(len(e["allocations"])),
         str(len(e["rules"])), str(len(e["policies"])), str(len(e["providers"])),
         e["description"]]
        for e in model["examples"]
    ] + [
        [f"`{c['id']}`", f"`{c['violates']}`", f"`{c['base']}`", c["description"]]
        for c in model["counterexamples"]
    ]
    for example in model["examples"]:
        line = f"- **`{example['id']}`** demonstra: {' '.join(example['demonstrates'])}"
        assert line in _section("## 12."), example["id"]
    assert _table_rows(_section("## 13.")) == [
        [m["concept"], f"`{m['sose_contract']}`", m["mapping"]] for m in model["sose_mapping"]
    ]
    assert _table_rows(_section("## 14.")) == [
        [g["id"], f"#{g['depends_on']}" if g["depends_on"] else "—", g["gap"]]
        for g in model["gaps"]
    ]
    for key, rule in model["update_policy"].items():
        assert f"- **`{key}`:** {rule}" in _section("## 15."), key
