"""Make the #786 framework crosswalk checkable.

docs/architecture/organization-framework-crosswalk.v1.json relates concepts of the
external frameworks registered in #785 to SOSE targets (#787 kinds and relations,
#788 dimensions and archetypes, #789 roles, catalog domains and SOSE contracts).
This module holds its validator: the crosswalk itself must validate with no
violation, and every counterexample (an incorrect mapping or recommendation) must
produce exactly the one violation code it declares. Gates are read from the #785
registry through its own loader, so no relation can claim more than the registry
allows, and the #787 and #788 validators show that external concepts never enter
their closed vocabularies.
"""
from __future__ import annotations

import copy
import json
from functools import cache
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_operating_model import (
    _model as _operating_model,
)
from tests.unit.sose.examples.test_organization_operating_model import (
    validate as validate_operating_model,
)
from tests.unit.sose.examples.test_organization_reference_frameworks import (
    _expected_gate,
    _registry,
)
from tests.unit.sose.examples.test_organization_structure_model import (
    _model as _structure_model,
)
from tests.unit.sose.examples.test_organization_structure_model import (
    validate as validate_structure,
)

ROOT = Path(__file__).resolve().parents[4]
CROSSWALK_JSON = ROOT / "docs/architecture/organization-framework-crosswalk.v1.json"
STRONG = {"equivalent", "broader", "narrower"}


@cache
def _crosswalk() -> dict:
    return json.loads(CROSSWALK_JSON.read_text(encoding="utf-8"))


def _sources() -> dict[str, dict]:
    return {s["id"]: s for s in _registry()["sources"]}


def _cited() -> set[str]:
    return {f["id"] for f in _crosswalk()["frameworks"]}


def _targets() -> dict[str, dict]:
    return {t["id"]: t for t in _crosswalk()["targets"]}


def _group(target_id: str) -> str:
    target = _targets()[target_id]
    return f"{target['model']}:{target['group']}"


def target_sources(target_id: str) -> set[str]:
    """Registry entries a SOSE target itself cites as its source."""
    target = _targets()[target_id]
    if target["model"] != "788":
        return set()
    if target["group"] == "archetype":
        archetypes = {a["id"]: a for a in _operating_model()["archetypes"]}
        return {archetypes[target["ref"]]["source"]}
    dimensions = {d["id"]: d for d in _operating_model()["dimensions"]}
    return {dimensions[target["ref"]]["external_anchor"]} - {None}


# --------------------------------------------------------------------- records


def _field_errors(record: dict, record_type: str) -> list[str]:
    fields = _crosswalk()["record_fields"][record_type]
    reserved = _crosswalk()["reserved_fields"]
    allowed = set(fields["required"]) | set(fields["optional"])
    errors = [reserved[name] for name in record if name in reserved]
    if set(record) - allowed - set(reserved) or not set(fields["required"]) <= set(record):
        errors.append("unknown_field")
    return errors


def _registry_text(source: dict, field: str) -> str:
    value = source[field]
    return " ".join(value) if isinstance(value, list) else value


def _concept_errors(concept: dict) -> list[str]:
    errors = _field_errors(concept, "concept")
    if concept.get("framework") not in _cited():
        return [*errors, "unknown_framework"]
    field = concept.get("registry_field")
    label = concept.get("label")
    if (
        field not in _crosswalk()["concept_fields"]
        or not isinstance(label, str) or not label.strip()
        or label not in _registry_text(_sources()[concept["framework"]], field)
    ):
        errors.append("concept_not_in_registry")
    return errors


def _target_errors(mapping: dict) -> list[str]:
    target = mapping.get("target")
    if mapping["relation"] == "no_mapping":
        return [] if target is None else ["no_mapping_with_target"]
    return [] if target in _targets() else ["unknown_target"]


def _claim_errors(mapping: dict, framework: str) -> list[str]:
    gate = _sources()[framework]["claim_gate"]
    errors = [] if mapping.get("claim_gate") == gate else ["gate_mismatch"]
    if mapping.get("standing") != _crosswalk()["standing_by_gate"][gate]:
        errors.append("standing_mismatch")
    return errors


def _relation_errors(mapping: dict, framework: str) -> list[str]:
    relation, target = mapping["relation"], mapping.get("target")
    if relation not in STRONG or target not in _targets():
        return []
    category = _sources()[framework]["category"]
    if _group(target) not in _crosswalk()["strong_relation_targets"][category]:
        return ["category_target_mismatch"]
    if relation == "equivalent" and framework not in target_sources(target):
        return ["equivalence_without_shared_source"]
    return []


def _mapping_errors(mapping: dict, concepts: dict[str, dict]) -> list[str]:
    errors = _field_errors(mapping, "mapping")
    if mapping.get("relation") not in {r["id"] for r in _crosswalk()["relation_types"]}:
        return [*errors, "unknown_relation"]
    errors += _target_errors(mapping)
    rationale = mapping.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        errors.append("missing_rationale")
    concept = concepts.get(mapping.get("concept"))
    if concept is None:
        return [*errors, "unknown_concept"]
    if concept["framework"] not in _cited():
        return errors
    return errors + _claim_errors(mapping, concept["framework"]) + _relation_errors(
        mapping, concept["framework"],
    )


# ------------------------------------------------------------- recommendations


def derived_status(anchors: list[dict]) -> str:
    roles = {anchor.get("role") for anchor in anchors}
    if "primary" in roles:
        return "ancorar_com_ressalva"
    if "candidate_after_verification" in roles:
        return "bloqueado_ate_verificacao"
    return "sem_ancora_externa"


def _anchor_errors(anchor: dict, support: list[dict], concepts: dict[str, dict]) -> list[str]:
    errors = _field_errors(anchor, "anchor")
    source = anchor.get("source")
    if source not in _cited():
        return [*errors, "unknown_framework"]
    if _crosswalk()["anchor_roles"].get(anchor.get("role")) != _sources()[source]["claim_gate"]:
        errors.append("anchor_role_gate_mismatch")
    if not any(concepts[m["concept"]]["framework"] == source for m in support):
        errors.append("anchor_without_mapping")
    return errors


def _recommendation_errors(
    record: dict, mappings: dict[str, dict], concepts: dict[str, dict],
) -> list[str]:
    errors = _field_errors(record, "recommendation")
    targets = record.get("targets") or []
    if not targets or not set(targets) <= set(_targets()):
        errors.append("unknown_target")
    supporting = record.get("supporting_mappings", [])
    if not set(supporting) <= set(mappings):
        return [*errors, "unknown_mapping"]
    support = [
        mappings[i] for i in supporting
        if mappings[i]["relation"] != "no_mapping" and mappings[i]["target"] in targets
    ]
    anchors = record.get("anchors", [])
    for anchor in anchors:
        errors += _anchor_errors(anchor, support, concepts)
    if record.get("status") != derived_status(anchors):
        errors.append("status_mismatch")
    return errors


# ------------------------------------------------------------------- validator


def _duplicates(records: list[dict]) -> list[str]:
    ids = [r.get("id") for r in records]
    return ["duplicate_id"] if len(ids) != len(set(ids)) else []


def validate(item: dict) -> set[str]:
    """Return the violation codes of a crosswalk or counterexample (empty when valid).

    A counterexample is evaluated against the crosswalk: its own concepts and
    mappings are added to the declared ones, and only its own records are checked.
    """
    base = _crosswalk()
    own = item is base
    concepts = {c["id"]: c for c in base["concepts"]}
    concepts |= {c["id"]: c for c in item["concepts"] if c.get("framework") in _cited()}
    mappings = {m["id"]: m for m in base["mappings"]}
    if not own:
        mappings |= {m["id"]: m for m in item["mappings"]}
    errors: list[str] = []
    for records in (item["concepts"], item["mappings"], item["recommendations"]):
        errors += _duplicates(records)
    for concept in item["concepts"]:
        errors += _concept_errors(concept)
    for mapping in item["mappings"]:
        errors += _mapping_errors(mapping, concepts)
    for record in item["recommendations"]:
        errors += _recommendation_errors(record, mappings, concepts)
    return set(errors)


# ----------------------------------------------------------------------- tests


def test_crosswalk_validates_without_violation() -> None:
    assert validate(_crosswalk()) == set()


@pytest.mark.parametrize(
    "counterexample", _crosswalk()["counterexamples"],
    ids=[c["id"] for c in _crosswalk()["counterexamples"]],
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["description"].strip()
    assert validate(counterexample) == {counterexample["violates"]}


def test_every_invariant_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _crosswalk()["invariants"]]
    counterexamples = _crosswalk()["counterexamples"]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in counterexamples} == set(codes)
    assert len({c["id"] for c in counterexamples}) == len(counterexamples)
    assert set(_crosswalk()["reserved_fields"].values()) <= set(codes)


def test_claims_never_exceed_the_registry_gate() -> None:
    standing = _crosswalk()["standing_by_gate"]
    assert set(standing) == set(_registry()["claim_gates"])
    assert set(_crosswalk()["anchor_roles"].values()) == set(_registry()["claim_gates"])
    concepts = {c["id"]: c for c in _crosswalk()["concepts"]}
    for mapping in _crosswalk()["mappings"]:
        source = _sources()[concepts[mapping["concept"]]["framework"]]
        # The registry's own gate rule (#785) still derives the gate carried here.
        assert mapping["claim_gate"] == _expected_gate(source) == source["claim_gate"]
    primaries = {
        anchor["source"] for r in _crosswalk()["recommendations"] for anchor in r["anchors"]
        if anchor["role"] == "primary"
    }
    assert {_sources()[s]["claim_gate"] for s in primaries} == {"citavel_com_ressalva"}


def test_relation_vocabulary_covers_the_issue_classes() -> None:
    relation_types = _crosswalk()["relation_types"]
    assert [r["id"] for r in relation_types] == [
        "equivalent", "broader", "narrower", "related", "no_mapping",
    ]
    assert {r["issue_class"] for r in relation_types} == set(_crosswalk()["issue_classes"])
    used = {m["relation"] for m in _crosswalk()["mappings"]}
    assert used == {r["id"] for r in relation_types}
    assert set(_crosswalk()["strong_relation_targets"]) == {
        c["id"] for c in _registry()["categories"]
    }
    groups = {_group(t) for t in _targets()}
    assert set().union(*_crosswalk()["strong_relation_targets"].values()) <= groups


def test_every_concept_is_mapped_or_listed_and_unanchored_targets_are_listed() -> None:
    mapped = {m["concept"] for m in _crosswalk()["mappings"]}
    assert mapped == {c["id"] for c in _crosswalk()["concepts"]}
    assert {c["framework"] for c in _crosswalk()["concepts"]} <= _cited()
    anchored = {m["target"] for m in _crosswalk()["mappings"] if m["relation"] != "no_mapping"}
    listed = [u["target"] for u in _crosswalk()["unanchored_targets"]]
    assert listed == [t for t in _targets() if t not in anchored]
    assert all(u["reason"].strip() for u in _crosswalk()["unanchored_targets"])


def test_recommendations_partition_every_target() -> None:
    placed = [t for r in _crosswalk()["recommendations"] for t in r["targets"]]
    assert sorted(placed) == sorted(_targets())
    statuses = {r["status"] for r in _crosswalk()["recommendations"]}
    assert statuses == set(_crosswalk()["recommendation_statuses"])
    roles = {a["role"] for r in _crosswalk()["recommendations"] for a in r["anchors"]}
    assert roles == set(_crosswalk()["anchor_roles"])


def test_sector_frameworks_never_define_organization_structure() -> None:
    concepts = {c["id"]: c for c in _crosswalk()["concepts"]}
    for mapping in _crosswalk()["mappings"]:
        category = _sources()[concepts[mapping["concept"]]["framework"]]["category"]
        if mapping["target"] and _targets()[mapping["target"]]["model"] == "787":
            assert category in {"legal_entity_hierarchy", "organizational_governance"}, mapping["id"]
            assert mapping["relation"] != "equivalent", mapping["id"]


def test_coverage_cells_cite_registry_fields() -> None:
    aspects = [a["id"] for a in _crosswalk()["aspects"]]
    coverage = _crosswalk()["coverage"]
    assert list(coverage) == list(_sources())
    for framework, cells in coverage.items():
        assert list(cells) == aspects, framework
        assert any(c.startswith("declarado@") for c in cells.values()), framework
        for aspect, cell in cells.items():
            if cell == "nao_declarado":
                continue
            status, _, basis = cell.partition("@")
            assert status in {"declarado", "excluido"}, (framework, aspect)
            field, _, index = basis.partition("[")
            value = _sources()[framework][field]
            if index:
                assert isinstance(value, list) and int(index[:-1]) < len(value)
            else:
                assert isinstance(value, str) and value.strip()
            assert (field == "not_for") <= (status == "excluido"), (framework, aspect)
            assert (field == "reference_for") <= (status == "declarado"), (framework, aspect)


def _structure_example() -> dict:
    return copy.deepcopy(_structure_model()["examples"][0])


def _operating_example() -> dict:
    return copy.deepcopy(_operating_model()["examples"][0])


@pytest.mark.parametrize("concept", [c["id"] for c in _crosswalk()["concepts"]])
def test_external_concepts_never_enter_the_787_and_788_vocabularies(concept: str) -> None:
    # Mappings are annotations: the #787 and #788 validators reject an external
    # concept used as a node kind or as a facet.
    structure = _structure_example()
    assert validate_structure(structure) == set()
    structure["nodes"][0]["kind"] = concept
    assert "unknown_kind" in validate_structure(structure)
    example = _operating_example()
    assert validate_operating_model(example) == set()
    assessment = example["assessments"][0]
    dimension = next(d for d in ("integration", "standardization") if assessment[d])
    facet = next(iter(assessment[dimension]))
    assessment[dimension][concept] = assessment[dimension].pop(facet)
    assert "unknown_vocabulary" in validate_operating_model(example)
