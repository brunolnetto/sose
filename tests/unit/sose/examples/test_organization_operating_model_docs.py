"""Keep the #788 operating-model dimensions coherent, bound and documented.

Checks that the vocabulary is closed, that the model binds to the #787 structure
model (kinds, views and pinned version) without redefining any of its terms, that
the only external source is cited exactly as the #785 registry records it, that
each SOSE contract it names resolves in the code, and that the Markdown twin's
tables match the JSON.
"""
from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-operating-model.v1.json"
MODEL_MD = ROOT / "docs/architecture/organization-operating-model.md"
STRUCTURE_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
REGISTRY_JSON = ROOT / "docs/architecture/organization-reference-frameworks.v1.json"
REQUIRED_FACETS = {
    "integration": {"shared_data", "causal_dependency", "decision_coordination", "end_to_end_flow"},
    "standardization": {"process", "data", "policy", "technology", "controls"},
    "autonomy": {"execution", "decision", "configuration"},
}


@cache
def _model() -> dict:
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


@cache
def _structure_model() -> dict:
    return json.loads(STRUCTURE_JSON.read_text(encoding="utf-8"))


@cache
def _registry() -> dict:
    return json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))


@cache
def _markdown() -> str:
    return MODEL_MD.read_text(encoding="utf-8")


def _code(items: list[str]) -> str:
    return ", ".join(f"`{item}`" for item in items)


def test_header_traceability_and_governance() -> None:
    model = _model()
    assert model["schema_version"] == 1
    assert re.fullmatch(r"\d+\.\d+\.\d+", model["model_version"])
    assert model["traceability"] == {
        "issue": 788, "parent": 781, "epic": 779, "depends_on": [786, 787],
        "related": [782, 783, 789],
    }
    governance = model["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert governance["provenance"] == "sose_hipotese"
    assert all(d["provenance"] == "sose_hipotese" for d in model["dimensions"])
    assert f"`{model['model_version']}`" in _markdown()


def test_binds_to_the_787_structure_model_without_redefining_it() -> None:
    pin = _model()["structure_model"]
    assert ROOT / pin["path"] == STRUCTURE_JSON
    assert pin["model_version"] == _structure_model()["model_version"]
    kinds = {t["id"]: t for t in _structure_model()["terms"] if t["term_type"] == "kind"}
    for field in ("assessable_kinds", "autonomy_reference_kinds"):
        assert set(_model()[field]) <= set(kinds), field
        assert all(kinds[k]["internal"] for k in _model()[field]), field
    # Units compared are the ones #787 lets bind to SOSE components, plus legal entities.
    assert set(_model()["assessable_kinds"]) == set(_structure_model()["binding_kinds"]) - {
        "organization"
    } | {"legal_entity"}
    structure_ids = (
        {t["id"] for t in _structure_model()["terms"]}
        | {r["id"] for r in _structure_model()["relation_types"]}
        | {v["id"] for v in _structure_model()["views"]}
    )
    own_ids = (
        {d["id"] for d in _model()["dimensions"]} | {f["id"] for f in _model()["facets"]}
        | {o["id"] for o in _model()["observables"]} | {s["id"] for s in _model()["scales"]}
    )
    assert not own_ids & structure_ids
    assert f"`{pin['model_version']}` (#787)" in _markdown()


def _registry_source(source_id: str) -> dict:
    return next(s for s in _registry()["sources"] if s["id"] == source_id)


def test_external_source_is_cited_as_the_785_registry_records_it() -> None:
    cited = {}
    for source in _model()["sources"]:
        assert ROOT / source["registry"] == REGISTRY_JSON
        assert source["registry_version"] == _registry()["registry_version"]
        entry = _registry_source(source["id"])
        assert source["claim_gate"] == entry["claim_gate"]
        assert source["claim_gate"] in {"citavel_com_ressalva"}
        assert source["verification"] == {
            "edition": entry["edition"]["verification"],
            "date": entry["date"]["verification"],
            "primary_url": entry["primary_url"]["verification"],
        }
        if "verificado_na_fonte_primaria" not in source["verification"].values():
            assert source["caveat"] == "metadados não verificados na fonte primária"
        assert entry["category"] == "operating_model"
        cited[source["id"]] = entry
    anchors = {d["external_anchor"] for d in _model()["dimensions"]} - {None}
    assert anchors <= set(cited)
    for archetype in _model()["archetypes"]:
        # Only the names come from the source, and the registry lists them.
        entry = cited[archetype["source"]]
        assert archetype["label"] in " ".join(entry["reference_for"]), archetype["id"]
    assert all(source["id"] in _markdown() for source in _model()["sources"])


def test_vocabulary_is_closed() -> None:
    dimensions = {d["id"]: d for d in _model()["dimensions"]}
    assert {k: set(v["facets"]) for k, v in dimensions.items()} == REQUIRED_FACETS
    facets = {f["id"]: f for f in _model()["facets"]}
    assert len(facets) == len(_model()["facets"])
    for dimension in dimensions.values():
        for facet in dimension["facets"]:
            assert facets[facet]["dimension"] == dimension["id"], facet
    assert set(facets) == set().union(*REQUIRED_FACETS.values())
    scales = {s["id"]: s for s in _model()["scales"]}
    assert {d["scale"] for d in dimensions.values()} == set(scales)
    for scale in scales.values():
        assert dimensions[scale["dimension"]]["scale"] == scale["id"]
        assert [level["rank"] for level in scale["levels"]] == list(range(len(scale["levels"])))
    for observable in _model()["observables"]:
        owners = {facets[f]["dimension"] for f in observable["facets"]}
        assert len(owners) == 1, observable["id"]
        levels = [lv["id"] for lv in scales[dimensions[owners.pop()]["scale"]]["levels"]]
        assert observable["max_level"] in levels[1:], observable["id"]
    codes = {i["code"] for i in _model()["invariants"]}
    assert set(_model()["reserved_fields"].values()) <= codes
    record_fields = {f for spec in _model()["record_fields"].values() for f in spec["required"]}
    assert not set(_model()["reserved_fields"]) & record_fields


def _dataclass_fields(path: Path) -> dict[str, set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name: {
            item.target.id for item in node.body
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
        }
        for node in tree.body if isinstance(node, ast.ClassDef)
    }


def test_sose_contracts_resolve_in_the_code() -> None:
    references = [o["sose_contract"] for o in _model()["observables"] if o["sose_contract"]]
    assert references
    for reference in references:
        path, symbol = reference.split("::")
        owner, _, field = symbol.partition(".")
        classes = _dataclass_fields(ROOT / path)
        assert owner in classes, reference
        assert not field or field in classes[owner], reference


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


def test_markdown_dimensions_facets_and_scales_match_json() -> None:
    assert _table_rows(_section("## 3.")) == [
        [f"`{d['id']}`", d["label"], f"`{d['scale']}`", _code(d["facets"]), d["definition"],
         d["not_confused_with"]]
        for d in _model()["dimensions"]
    ] + [
        [f"`{f['id']}`", f"`{f['dimension']}`", f["label"], f["definition"], f["does_not_count"]]
        for f in _model()["facets"]
    ]
    assert _table_rows(_section("## 4.")) == [
        [f"`{level['id']}`", str(level["rank"]), level["interpretation"]]
        for scale in _model()["scales"] for level in scale["levels"]
    ]
    headings = re.findall(r"^### 4\.\d+ `(\w+)`$", _section("## 4."), re.MULTILINE)
    assert headings == [s["id"] for s in _model()["scales"]]


def test_markdown_observables_archetypes_and_rules_match_json() -> None:
    assert _table_rows(_section("## 5.")) == [
        [f"`{o['id']}`", _code(o["facets"]), f"`{o['max_level']}`", o["proxy"], o["limit"],
         f"`{o['sose_contract']}`" if o["sose_contract"] else "—"]
        for o in _model()["observables"]
    ]
    assert _table_rows(_section("## 6.")) == [
        [f"`{dim}`", _code(p["low"]), _code(p["high"])] for dim, p in _model()["poles"].items()
    ] + [
        [f"`{a['id']}`", a["label"], f"`{a['integration']}`", f"`{a['standardization']}`"]
        for a in _model()["archetypes"]
    ]
    for key, text in _model()["readings"].items():
        assert f"- **`{key}`:** {text}" in _section("## 6."), key
    assert _table_rows(_section("### 7.1")) == [
        [h["id"], h["statement"]] for h in _model()["hypotheses"]
    ]
    assert _table_rows(_section("### 7.2")) == [
        [r["id"], r["topic"], r["rule"]] for r in _model()["composition_rules"]
    ]


def test_markdown_records_examples_gaps_and_policy_match_json() -> None:
    assert _table_rows(_section("### 8.1")) == [
        [f"`{name}`", _code(spec["required"]), _code(spec["optional"]) or "—"]
        for name, spec in _model()["record_fields"].items()
    ] + [[f"`{field}`", f"`{code}`"] for field, code in _model()["reserved_fields"].items()]
    assert _table_rows(_section("### 8.2")) == [
        [f"`{i['code']}`", i["rule"]] for i in _model()["invariants"]
    ]
    assert _table_rows(_section("## 9.")) == [
        [f"`{e['id']}`", str(len(e["assessments"])), str(len(e["autonomy"])),
         ", ".join(f"`{k}` → `{v}`" for k, v in e["expected_readings"].items()),
         e["description"]]
        for e in _model()["examples"]
    ] + [
        [f"`{c['id']}`", f"`{c['violates']}`", c["description"]]
        for c in _model()["counterexamples"]
    ]
    assert _table_rows(_section("## 11.")) == [
        [g["id"], f"#{g['depends_on']}" if g["depends_on"] else "—", g["gap"]]
        for g in _model()["gaps"]
    ]
    for key, rule in _model()["update_policy"].items():
        assert f"- **`{key}`:** {rule}" in _section("## 12."), key
