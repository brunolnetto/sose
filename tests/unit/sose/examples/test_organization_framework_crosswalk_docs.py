"""Keep the #786 framework crosswalk pinned, resolvable and documented.

Checks the version pins against the #785 registry and the #787, #788 and #789
models, resolves every SOSE target in those models, in the domain matrix and in
the code, rejects id collisions with the vocabularies it references, and compares
the Markdown twin's tables with the JSON. The #789 model is still in an open pull
request: its targets resolve against the pinned vocabulary snapshot, and against
the model itself once it is on the branch.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from tests.unit.sose.examples.test_organization_framework_crosswalk import (
    _crosswalk,
    _sources,
    _targets,
)
from tests.unit.sose.examples.test_organization_operating_model import (
    _domains,
)
from tests.unit.sose.examples.test_organization_operating_model import (
    _model as _operating_model,
)
from tests.unit.sose.examples.test_organization_operating_model_docs import (
    _code,
    _dataclass_fields,
    _table_rows,
)
from tests.unit.sose.examples.test_organization_reference_frameworks import _registry
from tests.unit.sose.examples.test_organization_structure_model import (
    _model as _structure_model,
)

ROOT = Path(__file__).resolve().parents[4]
CROSSWALK_MD = ROOT / "docs/architecture/organization-framework-crosswalk.md"
CELL = {"declarado": "D", "excluido": "E", "nao_declarado": "—"}


@cache
def _markdown() -> str:
    return CROSSWALK_MD.read_text(encoding="utf-8")


def _section(heading: str) -> str:
    text = _markdown()
    start = text.index(heading)
    level = len(heading.split(" ", 1)[0])
    following = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(text, start + len(heading))
    return text[start:] if following is None else text[start:following.start()]


def _decision_rights_ids(model: dict) -> dict[str, set[str]]:
    keys = _crosswalk()["decision_rights_model"]["vocabulary_snapshot"]
    return {key: {item["id"] for item in model[key]} for key in keys}


# ------------------------------------------------------------- pins and targets


def test_header_traceability_and_governance() -> None:
    crosswalk = _crosswalk()
    assert crosswalk["schema_version"] == 1
    assert re.fullmatch(r"\d+\.\d+\.\d+", crosswalk["crosswalk_version"])
    assert crosswalk["traceability"] == {
        "issue": 786, "parent": 780, "epic": 779, "depends_on": [784, 785],
        "related": [782, 787, 788, 789],
    }
    governance = crosswalk["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert governance["no_content_copy"] is True
    assert f"`{crosswalk['crosswalk_version']}`" in _markdown()


def test_pins_match_the_785_registry_and_the_787_788_models() -> None:
    crosswalk = _crosswalk()
    pins = (
        ("registry", "registry_version", _registry()),
        ("structure_model", "model_version", _structure_model()),
        ("operating_model", "model_version", _operating_model()),
    )
    for key, field, model in pins:
        assert (ROOT / crosswalk[key]["path"]).is_file(), key
        assert crosswalk[key][field] == model[field], key
        assert f"`{model[field]}`" in _markdown(), key
    matrix = crosswalk["domain_matrix"]
    assert json.loads((ROOT / matrix["path"]).read_text())["schema_version"] == matrix["schema_version"]


def test_frameworks_are_cited_exactly_as_the_registry_records_them() -> None:
    cited = _crosswalk()["frameworks"]
    assert [f["id"] for f in cited] == list(_sources())
    for framework in cited:
        entry = _sources()[framework["id"]]
        assert framework["category"] == entry["category"]
        assert framework["claim_gate"] == entry["claim_gate"]
        assert framework["verification"] == {
            k: entry[k]["verification"] for k in ("edition", "date", "primary_url")
        }
        if "verificado_na_fonte_primaria" not in framework["verification"].values():
            assert framework["caveat"] == "metadados não verificados na fonte primária"


def _resolves(target: dict) -> bool:
    model, group, ref = target["model"], target["group"], target["ref"]
    if model == "787":
        key = {"kind": "terms", "relation_type": "relation_types"}[group]
        return any(item["id"] == ref for item in _structure_model()[key])
    if model == "788":
        return any(item["id"] == ref for item in _operating_model()[f"{group}s"])
    if model == "789":
        return ref in _crosswalk()["decision_rights_model"]["vocabulary_snapshot"][f"{group}s"]
    if model == "matrix":
        return ref in _domains()
    path, symbol = ref.split("::")
    return symbol in _dataclass_fields(ROOT / path)


def test_every_target_resolves_in_its_model_or_in_the_code() -> None:
    for target_id, target in _targets().items():
        assert target_id == f"{target['model']}:{target['group']}:{target['ref']}" or (
            target["model"] == "sose" and target_id.startswith("sose:contract:")
        ), target_id
        assert _resolves(target), target_id
    domains = {t["ref"] for t in _targets().values() if t["model"] == "matrix"}
    assert domains == _domains()


def test_789_targets_resolve_against_the_snapshot_and_the_model_when_present() -> None:
    pin = _crosswalk()["decision_rights_model"]
    snapshot = {key: set(ids) for key, ids in pin["vocabulary_snapshot"].items()}
    path = ROOT / pin["path"]
    if path.is_file():
        model = json.loads(path.read_text(encoding="utf-8"))
        assert model["model_version"] == pin["model_version"]
        assert _decision_rights_ids(model) == snapshot
    else:
        assert pin["status"] == "pr_aberto"
    assert {t["ref"] for t in _targets().values() if t["model"] == "789"} <= snapshot["roles"]


def _foreign_ids() -> set[str]:
    registry = _registry()
    structure = _structure_model()
    operating = _operating_model()
    ids = {s["id"] for s in registry["sources"]} | {c["id"] for c in registry["categories"]}
    ids |= {g["id"] for g in registry["gaps"]}
    for key in ("terms", "relation_types", "views", "gaps", "examples", "counterexamples"):
        ids |= {item["id"] for item in structure[key]}
    for key in ("dimensions", "facets", "observables", "scales", "archetypes", "hypotheses",
                "composition_rules", "gaps", "examples", "counterexamples"):
        ids |= {item["id"] for item in operating[key]}
    pin = _crosswalk()["decision_rights_model"]
    ids |= set().union(*map(set, pin["vocabulary_snapshot"].values()))
    path = ROOT / pin["path"]
    if path.is_file():
        model = json.loads(path.read_text(encoding="utf-8"))
        for key in ("hypotheses", "composition_rules", "gaps", "examples", "counterexamples"):
            ids |= {item["id"] for item in model[key]}
    return ids


def test_own_ids_are_unique_and_do_not_collide_with_referenced_vocabularies() -> None:
    crosswalk = _crosswalk()
    own = [
        item["id"]
        for key in ("aspects", "relation_types", "concepts", "targets", "mappings",
                    "incompatibilities", "recommendations", "counterexamples", "gaps", "follow_ups")
        for item in crosswalk[key]
    ]
    own += [m["id"] for c in crosswalk["counterexamples"] for m in c["mappings"]]
    own += [r["id"] for c in crosswalk["counterexamples"] for r in c["recommendations"]]
    own += [k["id"] for c in crosswalk["counterexamples"] for k in c["concepts"]]
    duplicates = {i for i in own if own.count(i) > 1}
    # The only repetition allowed is the one the duplicate_id counterexample needs.
    assert duplicates == {"XC14"}
    assert not set(own) & _foreign_ids()
    assert set(crosswalk["issue_classes"]).isdisjoint(own)


def test_incompatibilities_name_distinct_cited_frameworks() -> None:
    for incompatibility in _crosswalk()["incompatibilities"]:
        frameworks = incompatibility["frameworks"]
        assert len(frameworks) == len(set(frameworks)) >= 2, incompatibility["id"]
        assert set(frameworks) <= set(_sources()), incompatibility["id"]
        assert incompatibility["incompatibility"].strip() and incompatibility["consequence"].strip()


def test_coverage_reading_in_the_markdown_holds() -> None:
    declaring: dict[str, set[str]] = {}
    for framework, cells in _crosswalk()["coverage"].items():
        for aspect, cell in cells.items():
            if cell.startswith("declarado@"):
                declaring.setdefault(aspect, set()).add(framework)
    categories = {s: _sources()[s]["category"] for s in _sources()}
    assert declaring["units"] == declaring["relations"] == {"ms_d365_org_hierarchies"}
    assert declaring["operating_model_typology"] == {"mit_cisr_operating_models_2005"}
    assert {categories[s] for s in declaring["governance"]} == {"organizational_governance"}
    assert declaring["operational_levels"] == {"isa_95_00_01_2025", "iec_62264"}


# -------------------------------------------------------------------- markdown


def test_markdown_sources_and_vocabulary_match_json() -> None:
    crosswalk = _crosswalk()
    standing = crosswalk["standing_by_gate"]
    assert _table_rows(_section("## 2.")) == [
        [f"`{f['id']}`", f"`{f['category']}`", f"`{f['claim_gate']}`",
         f"`{standing[f['claim_gate']]}`",
         " / ".join(f"`{f['verification'][k]}`" for k in ("edition", "date", "primary_url")),
         f["role"]]
        for f in crosswalk["frameworks"]
    ]
    assert _table_rows(_section("### 3.1")) == [
        [f"`{r['id']}`", f"`{r['issue_class']}`", r["label"], r["definition"]]
        for r in crosswalk["relation_types"]
    ]
    roles = {gate: role for role, gate in crosswalk["anchor_roles"].items()}
    assert _table_rows(_section("### 3.2")) == [
        [f"`{gate}`", f"`{value}`", f"`{roles[gate]}`"] for gate, value in standing.items()
    ]
    assert _table_rows(_section("### 3.3")) == [
        [f"`{category}`", _code(groups)]
        for category, groups in crosswalk["strong_relation_targets"].items()
    ]
    assert _table_rows(_section("### 3.4")) == [
        [f"`{a['id']}`", a["label"], a["definition"]] for a in crosswalk["aspects"]
    ]
    aspects = [a["id"] for a in crosswalk["aspects"]]
    assert _table_rows(_section("## 4.")) == [
        [f"`{framework}`"] + [CELL[cells[a].partition("@")[0]] for a in aspects]
        for framework, cells in crosswalk["coverage"].items()
    ]


def test_markdown_concepts_targets_and_mappings_match_json() -> None:
    crosswalk = _crosswalk()
    classes = {r["id"]: r["issue_class"] for r in crosswalk["relation_types"]}
    frameworks = {c["id"]: c["framework"] for c in crosswalk["concepts"]}
    assert _table_rows(_section("## 5.")) == [
        [f"`{c['id']}`", f"`{c['framework']}`", c["label"], f"`{c['registry_field']}`"]
        for c in crosswalk["concepts"]
    ]
    assert _table_rows(_section("## 6.")) == [
        [f"`{t['id']}`", f"`{t['model']}`", f"`{t['group']}`", f"`{t['ref']}`"]
        for t in crosswalk["targets"]
    ]
    rows = _table_rows(_section("## 7."))
    mapping_rows = [
        [m["id"], f"`{m['concept']}`", f"`{m['relation']}`", f"`{classes[m['relation']]}`",
         f"`{m['target']}`" if m["target"] else "—", f"`{m['claim_gate']}`", f"`{m['standing']}`",
         m["rationale"]]
        for m in crosswalk["mappings"]
    ]
    unmapped = [
        [f"`{m['concept']}`", f"`{frameworks[m['concept']]}`", m["id"]]
        for m in crosswalk["mappings"] if m["relation"] == "no_mapping"
    ]
    unanchored = [[f"`{u['target']}`", u["reason"]] for u in crosswalk["unanchored_targets"]]
    assert rows == mapping_rows + unmapped + unanchored
    assert _table_rows(_section("### 7.1")) == unmapped
    assert _table_rows(_section("### 7.2")) == unanchored


def test_markdown_incompatibilities_rejections_and_recommendations_match_json() -> None:
    crosswalk = _crosswalk()
    assert _table_rows(_section("## 8.")) == [
        [i["id"], _code(i["frameworks"]), i["incompatibility"], i["consequence"]]
        for i in crosswalk["incompatibilities"]
    ]
    assert _table_rows(_section("### 9.1")) == [
        [f"`{i['code']}`", i["rule"]] for i in crosswalk["invariants"]
    ]
    assert _table_rows(_section("### 9.2")) == [
        [f"`{c['id']}`", f"`{c['violates']}`", c["description"]]
        for c in crosswalk["counterexamples"]
    ]
    assert _table_rows(_section("## 10.")) == [
        [r["id"], r["dimension"], _code(r["targets"]),
         ", ".join(f"`{a['source']}` ({a['role']})" for a in r["anchors"]) or "—",
         ", ".join(r["supporting_mappings"]) or "—", f"`{r['status']}`", r["justification"],
         r["not_anchored"]]
        for r in crosswalk["recommendations"]
    ]
    for key, text in crosswalk["recommendation_statuses"].items():
        assert f"- **`{key}`:** {text}" in _section("## 10."), key


def test_markdown_gaps_follow_ups_and_policy_match_json() -> None:
    crosswalk = _crosswalk()
    assert _table_rows(_section("### 11.1")) == [
        [g["id"], f"#{g['depends_on']}" if g["depends_on"] else "—", g["gap"]]
        for g in crosswalk["gaps"]
    ]
    assert _table_rows(_section("### 11.2")) == [
        [f["id"], f"#{f['issue']}", f["action"]] for f in crosswalk["follow_ups"]
    ]
    for key, rule in crosswalk["update_policy"].items():
        assert f"- **`{key}`:** {rule}" in _section("## 12."), key
