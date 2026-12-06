"""Keep the #787 structure model internally coherent, bound to SOSE and documented.

Checks that the JSON vocabulary is closed (every kind, view, role and relation
reference resolves), that each SOSE identity it maps to is a real dataclass field
in the code (so the model binds to the existing organization identity instead of
duplicating it), and that the Markdown twin's tables match the JSON.
"""
from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
MODEL_MD = ROOT / "docs/architecture/organization-structure-model.md"
REQUIRED_RELATIONS = {
    "legal_ownership", "control", "operational_responsibility", "organizational_membership",
    "delegation", "contract", "affiliation", "shared_service_provision", "information_exchange",
}
REQUIRED_TERMS = {
    "organization", "organizational_group", "legal_entity", "controlling_entity", "subsidiary",
    "controlled_entity", "business_unit", "operating_unit", "department", "shared_service_unit",
    "site", "plant", "branch", "region", "local_operation", "franchisor", "franchisee",
    "joint_venture", "consortium", "alliance", "contractual_partner", "external_party",
    "customer", "supplier", "regulator", "outsourcer",
}
SEPARATED_IDENTITIES = {"organization_id", "owner_id", "component_id", "correlation_id"}


@cache
def _model() -> dict:
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


@cache
def _markdown() -> str:
    return MODEL_MD.read_text(encoding="utf-8")


def _terms(term_type: str) -> list[dict]:
    return [t for t in _model()["terms"] if t["term_type"] == term_type]


def _code(items: list[str]) -> str:
    return ", ".join(f"`{item}`" for item in items)


def test_header_traceability_and_governance() -> None:
    model = _model()
    assert model["schema_version"] == 1
    assert re.fullmatch(r"\d+\.\d+\.\d+", model["model_version"])
    assert model["traceability"] == {
        "issue": 787, "parent": 781, "epic": 779, "depends_on": [784, 785],
        "related": [783, 788, 789],
    }
    governance = model["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert f"`{model['model_version']}`" in _markdown()


def test_glossary_is_complete_typed_and_authored() -> None:
    terms = _model()["terms"]
    ids = [t["id"] for t in terms]
    assert len(ids) == len(set(ids))
    assert REQUIRED_TERMS <= set(ids)
    categories = {c["id"] for c in _model()["categories"]}
    for term in terms:
        assert term["provenance"] == "sose_autoral", term["id"]
        assert term["examples"] and term["counterexamples"], term["id"]
        assert term["definition"].strip() and term["sose_mapping"].strip(), term["id"]
        if term["term_type"] == "kind":
            assert term["category"] in categories, term["id"]
            assert term["legal_person"] in (True, False, None), term["id"]
        else:
            assert term["term_type"] == "role", term["id"]


def _role_reference_resolves(defined_by: str) -> bool:
    relations = {r["id"]: r for r in _model()["relation_types"]}
    for reference in defined_by.split(", "):
        owner, field = reference.split(".", 1)
        if owner == "external_party":
            ok = field in _model()["record_fields"]["node"]["optional"]
        else:
            ok = owner in relations and (
                field in {"source", "target"} or field in relations[owner]["attributes"]
            )
        if not ok:
            return False
    return True


def test_roles_and_relation_vocabulary_are_closed() -> None:
    kinds = {t["id"] for t in _terms("kind")}
    for role in _terms("role"):
        assert _role_reference_resolves(role["defined_by"]), role["id"]
    relations = _model()["relation_types"]
    assert {r["id"] for r in relations} == REQUIRED_RELATIONS
    for relation in relations:
        assert set(relation["source_kinds"]) | set(relation["target_kinds"]) <= kinds
        assert set(relation["does_not_imply"]) <= REQUIRED_RELATIONS - {relation["id"]}
        assert relation["authority"] in {"required", "optional"}
        assert {"per_source", "per_target"} == set(relation["cardinality"])
        assert relation["id"] not in relation["does_not_imply"]
    membership = next(r for r in relations if r["id"] == "organizational_membership")
    views = _model()["views"]
    assert membership["attributes"]["view"] == [v["id"] for v in views]
    assert len(views) >= 4
    for view in views:
        assert set(view["member_kinds"]) <= set(membership["source_kinds"]), view["id"]
        assert set(view["container_kinds"]) <= set(membership["target_kinds"]), view["id"]
    assert set(_model()["binding_kinds"]) <= kinds
    assert set(_model()["arrangement_roles"]) == {
        t["id"] for t in _terms("kind") if t["category"] == "arrangement"
    }


def test_external_parties_never_enter_internal_hierarchies() -> None:
    for relation in _model()["relation_types"]:
        if relation["id"] in {"organizational_membership", "control", "operational_responsibility",
                              "delegation", "affiliation"}:
            assert "external_party" not in relation["source_kinds"] + relation["target_kinds"]
    kinds = {t["id"]: t for t in _terms("kind")}
    assert kinds["external_party"]["internal"] is False
    assert all(t["internal"] for t in kinds.values() if t["id"] != "external_party")


def _dataclass_fields(path: Path) -> dict[str, set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name: {
            item.target.id for item in node.body
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
        }
        for node in tree.body if isinstance(node, ast.ClassDef)
    }


def _resolves(reference: str) -> bool:
    path, symbol = reference.split("::")
    owner, _, field = symbol.partition(".")
    classes = _dataclass_fields(ROOT / path)
    return owner in classes and (not field or field in classes[owner])


def test_identities_bind_to_existing_sose_fields_and_stay_separate() -> None:
    identities = {i["id"]: i for i in _model()["identities"]}
    assert identities["legal_identity"]["sose_contract"] is None
    assert SEPARATED_IDENTITIES <= set(identities)
    for identity in _model()["identities"]:
        for reference in identity["sose_contract"] or ():
            assert _resolves(reference), reference
            # Each runtime identity maps to fields that carry its own name.
            assert reference.endswith(f".{identity['id']}"), reference
    for name in SEPARATED_IDENTITIES:
        assert f"`{name}`" in identities["legal_identity"]["is_not"]
    for mapping in _model()["sose_mapping"]:
        assert _resolves(mapping["sose_contract"]), mapping["sose_contract"]
    # No record of the model may carry a runtime correlation identity.
    fields = _model()["record_fields"]
    assert all(
        "correlation_id" not in spec["required"] + spec["optional"] for spec in fields.values()
    )


def _section(heading: str) -> str:
    text = _markdown()
    start = text.index(heading)
    level = len(heading.split(" ", 1)[0])
    # Stop at the next heading of the same or a higher level.
    following = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(text, start + len(heading))
    return text[start:] if following is None else text[start:following.start()]


def _legal_person(value: bool | None) -> str:
    return {True: "sim", False: "não", None: "não modelado"}[value]


def test_markdown_glossary_matches_json() -> None:
    section = _section("## 3.")
    for kind in _terms("kind"):
        row = (
            f"| `{kind['id']}` | {kind['label']} | `{kind['category']}` | "
            f"{_legal_person(kind['legal_person'])} | {'sim' if kind['internal'] else 'não'} | "
            f"{kind['definition']} |"
        )
        assert row in section, kind["id"]
    for role in _terms("role"):
        row = f"| `{role['id']}` | {role['label']} | `{role['defined_by']}` | {role['definition']} |"
        assert row in section, role["id"]
    cards = re.findall(r"^#### `(\w+)`$", section, re.MULTILINE)
    assert cards == [t["id"] for t in _model()["terms"]]
    for term in _model()["terms"]:
        card = _section(f"#### `{term['id']}`")
        lines = [f"- **Exemplo:** {e}" for e in term["examples"]]
        lines += [f"- **Contraexemplo:** {e}" for e in term["counterexamples"]]
        lines.append(f"- **SOSE:** {term['sose_mapping']}")
        for line in lines:
            assert line in card, (term["id"], line)


def test_markdown_relations_and_views_match_json() -> None:
    relations = re.findall(r"^\| `(\w+)` \| (.+) \|$", _section("## 4."), re.MULTILINE)
    assert [row_id for row_id, _ in relations] == [r["id"] for r in _model()["relation_types"]]
    for (_, rest), relation in zip(relations, _model()["relation_types"], strict=True):
        cells = rest.split(" | ")
        assert cells[0] == _code(relation["source_kinds"])
        assert cells[1] == _code(relation["target_kinds"])
        cardinality = relation["cardinality"]
        assert cells[2] == f"{cardinality['per_source']} / {cardinality['per_target']}"
        assert cells[3] == f"`{relation['authority']}`"
        assert cells[5] == _code(relation["does_not_imply"])
    views = re.findall(r"^\| `(\w+)` \| (.+) \|$", _section("## 5."), re.MULTILINE)
    assert [view_id for view_id, _ in views] == [v["id"] for v in _model()["views"]]
    for (_, rest), view in zip(views, _model()["views"], strict=True):
        assert rest.split(" | ")[:3] == [
            _code(view["relation_types"]), _code(view["member_kinds"]),
            _code(view["container_kinds"]),
        ]


def test_markdown_identities_invariants_examples_and_gaps_match_json() -> None:
    records = re.findall(r"^\| `(\w+)` \| (.+) \| (.+) \|$", _section("### 7.1"), re.MULTILINE)
    assert records == [
        (name, _code(spec["required"]), _code(spec["optional"]) or "—")
        for name, spec in _model()["record_fields"].items()
    ]
    identities = re.findall(r"^\| `(\w+)` \| ", _section("### 6.1"), re.MULTILINE)
    assert identities == [i["id"] for i in _model()["identities"]]
    invariants = re.findall(r"^\| `(\w+)` \| (.+) \|$", _section("### 7.2"), re.MULTILINE)
    assert invariants == [
        (i["code"], i["rule"]) for i in _model()["invariants"]
    ]
    examples = re.findall(r"^\| `(\w+)` \| (\d+) \| (\d+) \| (\d+) \| ", _section("## 8."), re.MULTILINE)
    assert examples == [
        (e["id"], str(len(e["nodes"])), str(len(e["relations"])), str(len(e["bindings"])))
        for e in _model()["examples"]
    ]
    counter = re.findall(r"^\| `(\w+)` \| `(\w+)` \| (.+) \|$", _section("## 8."), re.MULTILINE)
    assert counter == [
        (c["id"], c["violates"], c["description"]) for c in _model()["counterexamples"]
    ]
    gaps = re.findall(r"^\| (M\d+) \| ([^|]+) \| (.+) \|$", _section("## 9."), re.MULTILINE)
    assert gaps == [
        (g["id"], f"#{g['depends_on']}" if g["depends_on"] else "—", g["gap"])
        for g in _model()["gaps"]
    ]
    policy = _section("## 10.")
    for key, rule in _model()["update_policy"].items():
        assert f"- **`{key}`:** {rule}" in policy, key
