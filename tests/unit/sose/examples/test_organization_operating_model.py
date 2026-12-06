"""Make the #788 operating-model dimensions checkable.

docs/architecture/organization-operating-model.v1.json is a reference model, not a
runtime API. This module holds its validator: every positive example must validate
with no violation and produce the archetype readings it declares, and every
counterexample must produce exactly the one violation code it declares. The
structure each example rests on is validated by the #787 validator, so the
dimensions bind to #787 nodes and views instead of redefining them.
"""
from __future__ import annotations

import json
from datetime import date
from functools import cache
from itertools import pairwise
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_structure_model import (
    validate as validate_structure,
)

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-operating-model.v1.json"
STRUCTURE_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
ASSESSED = ("integration", "standardization")


@cache
def _model() -> dict:
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


@cache
def _structure_model() -> dict:
    return json.loads(STRUCTURE_JSON.read_text(encoding="utf-8"))


@cache
def _domains() -> frozenset[str]:
    matrix = json.loads(MATRIX_JSON.read_text(encoding="utf-8"))
    return frozenset(d["id"] for d in matrix["domains"])


def _dimensions() -> dict[str, dict]:
    return {d["id"]: d for d in _model()["dimensions"]}


def _ranks(dimension: str) -> dict[str, int]:
    scale = next(s for s in _model()["scales"] if s["id"] == _dimensions()[dimension]["scale"])
    return {level["id"]: level["rank"] for level in scale["levels"]}


def _observables() -> dict[str, dict]:
    return {o["id"]: o for o in _model()["observables"]}


def _views() -> dict[str, dict]:
    return {v["id"]: v for v in _structure_model()["views"]}


def _structure(item: dict) -> dict:
    if "structure" in item:
        return item["structure"]
    return next(e for e in _model()["examples"] if e["id"] == item["structure_from"])["structure"]


# --------------------------------------------------------------------- records


def _parse(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _field_errors(record: dict, record_type: str, *, variants: bool = True) -> list[str]:
    fields = _model()["record_fields"][record_type]
    reserved = _model()["reserved_fields"]
    allowed = set(fields["required"]) | set(fields["optional"])
    if not variants:
        allowed.discard("variants")
    errors = [reserved[name] for name in record if name in reserved]
    if set(record) - allowed - set(reserved) or not set(fields["required"]) <= set(record):
        errors.append("unknown_field")
    return errors


def _interval(record: dict) -> tuple[date, date | None] | None:
    start, end = _parse(record.get("valid_from")), record.get("valid_to")
    if start is None or (end is not None and (_parse(end) is None or _parse(end) <= start)):
        return None
    return start, None if end is None else _parse(end)


def _common_errors(record: dict) -> list[str]:
    errors = []
    scope = record.get("process_scope")
    if not isinstance(scope, str) or not scope.strip():
        errors.append("missing_process_scope")
    if _interval(record) is None:
        errors.append("invalid_interval")
    return errors


def _evidence_errors(facet: str, evidence: list) -> list[str]:
    errors = []
    for item in evidence:
        errors += _field_errors(item, "evidence")
        observable = _observables().get(item.get("observable"))
        if observable is None:
            errors.append("unknown_vocabulary")
        elif facet not in observable["facets"]:
            errors.append("observable_facet_mismatch")
    return errors


def _level_errors(dimension: str, facet: str, value: dict) -> list[str]:
    ranks = _ranks(dimension)
    if value.get("level") not in ranks:
        return ["unknown_vocabulary"]
    evidence = value.get("evidence")
    if not isinstance(evidence, list):
        return ["unknown_field"]
    errors = _evidence_errors(facet, evidence)
    reach = [ranks[_observables()[e["observable"]]["max_level"]] for e in evidence]
    if not errors and ranks[value["level"]] > max(reach, default=0):
        errors.append("level_without_observable")
    return errors


def _facet_errors(dimension: str, facet: str, value: object) -> list[str]:
    spec = _dimensions()[dimension]
    if facet not in spec["facets"]:
        return ["unknown_vocabulary"]
    if not isinstance(value, dict):
        return ["unknown_field"]
    errors = _field_errors(value, "facet_value", variants=spec["accepts_variants"])
    errors += _level_errors(dimension, facet, value)
    variants = value.get("variants", [])
    if spec["accepts_variants"] and (
        (value.get("level") == "effective_with_variants") != bool(variants)
        or not all(isinstance(v, str) and v.strip() for v in variants)
    ):
        errors.append("variant_mismatch")
    return errors


# ------------------------------------------------------------------- structure


def _container_at(memberships: list[dict], instant: date) -> dict[str, str]:
    return {
        r["source"]: r["target"] for r in memberships
        if _parse(r["valid_from"]) <= instant
        and (r["valid_to"] is None or instant < _parse(r["valid_to"]))
    }


def _reaches(unit: str, container: str, parents: dict[str, str]) -> bool:
    seen: set[str] = set()
    while unit in parents and unit not in seen:
        seen.add(unit)
        unit = parents[unit]
        if unit == container:
            return True
    return False


def _in_view(record: dict, structure: dict) -> bool:
    start, end = _interval(record)
    memberships = [
        r for r in structure["relations"]
        if r["type"] == "organizational_membership" and r["view"] == record["view"]
    ]
    bounds = {_parse(r[k]) for r in memberships for k in ("valid_from", "valid_to") if r[k]}
    instants = [start] + [b for b in bounds if start < b and (end is None or b < end)]
    return all(
        _reaches(unit, record["container"], _container_at(memberships, instant))
        for instant in instants for unit in record["units"]
    )


def _node_errors(record: dict, nodes: dict[str, dict], roles: dict[str, str]) -> list[str]:
    """`roles` maps each node-valued field of `record` to the kinds list it must use."""
    errors = []
    for field, allowed in roles.items():
        values = record.get(field)
        for node_id in values if isinstance(values, list) else [values]:
            if node_id not in nodes:
                errors.append("unknown_node")
            elif nodes[node_id]["kind"] not in _model()[allowed]:
                errors.append("kind_not_allowed")
    return errors


def _assessment_errors(record: dict, structure: dict) -> list[str]:
    errors = _field_errors(record, "assessment") + _common_errors(record)
    if record.get("view") not in _views():
        errors.append("unknown_vocabulary")
    assessed = [record.get(d) for d in ASSESSED]
    if not all(isinstance(values, dict) for values in assessed):
        return [*errors, "unknown_field"]
    if not any(assessed):
        errors.append("empty_assessment")
    for dimension, values in zip(ASSESSED, assessed, strict=True):
        for facet, value in values.items():
            errors += _facet_errors(dimension, facet, value)
    nodes = {n["id"]: n for n in structure["nodes"]}
    errors += _node_errors(record, nodes, {"units": "assessable_kinds"})
    if record.get("container") not in nodes:
        errors.append("unknown_node")
    if len(set(record.get("units") or ())) < 2:
        errors.append("too_few_units")
    elif not errors and not _in_view(record, structure):
        errors.append("scope_not_in_view")
    return errors


def _autonomy_errors(record: dict, structure: dict) -> list[str]:
    errors = _field_errors(record, "autonomy") + _common_errors(record)
    value = {"level": record.get("level"), "evidence": record.get("evidence")}
    errors += _facet_errors("autonomy", record.get("facet"), value)
    nodes = {n["id"]: n for n in structure["nodes"]}
    errors += _node_errors(
        record, nodes, {"unit": "assessable_kinds", "relative_to": "autonomy_reference_kinds"},
    )
    if record.get("unit") == record.get("relative_to"):
        errors.append("autonomy_self_reference")
    return errors


def _overlap_errors(records: list[dict], key: object) -> list[str]:
    spans: dict[object, list[tuple[date, date | None]]] = {}
    for record in records:
        interval = _interval(record)
        if interval is not None:
            spans.setdefault(key(record), []).append(interval)
    far = date.max
    for intervals in spans.values():
        ordered = sorted(intervals, key=lambda interval: interval[0])
        for (_, end), (start, _) in pairwise(ordered):
            if start < (end or far):
                return ["overlapping_record"]
    return []


def _assessment_key(record: dict) -> tuple:
    return (frozenset(record.get("units") or ()), record.get("view"),
            str(record.get("process_scope")).strip())


def _autonomy_key(record: dict) -> tuple:
    return (record.get("unit"), record.get("relative_to"), record.get("facet"),
            str(record.get("process_scope")).strip())


def _domain_errors(item: dict, structure: dict) -> list[str]:
    bindings = {b["id"] for b in structure["bindings"]}
    errors = []
    for record in item["component_domains"]:
        errors += _field_errors(record, "component_domain")
        if record.get("binding") not in bindings or record.get("domain") not in _domains():
            errors.append("unknown_domain")
    return errors


def validate(item: dict) -> set[str]:
    """Return the violation codes of one example (empty when valid)."""
    structure = _structure(item)
    if validate_structure(structure):
        return {"invalid_structure"}
    ids = [r["id"] for r in item["assessments"] + item["autonomy"]]
    errors = ["duplicate_id"] if len(ids) != len(set(ids)) else []
    for record in item["assessments"]:
        errors += _assessment_errors(record, structure)
    for record in item["autonomy"]:
        errors += _autonomy_errors(record, structure)
    errors += _overlap_errors(item["assessments"], _assessment_key)
    errors += _overlap_errors(item["autonomy"], _autonomy_key)
    return set(errors + _domain_errors(item, structure))


def reading(assessment: dict) -> str:
    """Derive the archetype reading of a valid assessment (never stored in the record)."""
    poles = []
    for dimension in ASSESSED:
        partition = _model()["poles"][dimension]
        found = {
            pole for value in assessment[dimension].values()
            for pole, levels in partition.items() if value["level"] in levels
        }
        poles.append(found)
    if not all(poles):
        return "undetermined"
    if any(len(found) > 1 for found in poles):
        return "hybrid"
    integration, standardization = (found.pop() for found in poles)
    return next(
        a["id"] for a in _model()["archetypes"]
        if (a["integration"], a["standardization"]) == (integration, standardization)
    )


# ----------------------------------------------------------------------- tests


def _ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


def _example(example_id: str) -> dict:
    return next(e for e in _model()["examples"] if e["id"] == example_id)


@pytest.mark.parametrize("example", _model()["examples"], ids=_ids(_model()["examples"]))
def test_positive_examples_validate_and_read_as_declared(example: dict) -> None:
    assert validate(example) == set()
    assert example["demonstrates"] and example["description"]
    readings = {a["id"]: reading(a) for a in example["assessments"]}
    assert readings == example["expected_readings"]


@pytest.mark.parametrize(
    "counterexample", _model()["counterexamples"], ids=_ids(_model()["counterexamples"]),
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert validate(counterexample) == {counterexample["violates"]}


def test_every_invariant_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _model()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _model()["counterexamples"]} == set(codes)
    assert len(set(_ids(_model()["counterexamples"]))) == len(_model()["counterexamples"])
    assert set(_model()["reserved_fields"].values()) <= set(codes)


def test_examples_cover_every_facet_observable_and_reading() -> None:
    examples = _model()["examples"]
    used = {
        (dimension, facet) for e in examples for a in e["assessments"]
        for dimension in ASSESSED for facet in a[dimension]
    } | {("autonomy", r["facet"]) for e in examples for r in e["autonomy"]}
    assert used == {(d["id"], f) for d in _model()["dimensions"] for f in d["facets"]}
    readings = {r for e in examples for r in e["expected_readings"].values()}
    assert readings == {a["id"] for a in _model()["archetypes"]} | {"hybrid", "undetermined"}
    assert set(_model()["readings"]) == {"archetype", "hybrid", "undetermined"}
    cited = set()
    for item in examples:
        for record in item["assessments"]:
            for dimension in ASSESSED:
                for value in record[dimension].values():
                    cited |= {e["observable"] for e in value.get("evidence", ())}
        cited |= {e["observable"] for r in item["autonomy"] for e in r["evidence"]}
    assert set(_observables()) <= cited


def test_same_domain_collection_occupies_four_quadrants() -> None:
    example = _example("same_domains_four_quadrants")
    structure = example["structure"]
    unit_of = {b["id"]: b["node"] for b in structure["bindings"]}
    collections = {}
    for assessment in example["assessments"]:
        units = set(assessment["units"])
        collections[assessment["id"]] = frozenset(
            d["domain"] for d in example["component_domains"] if unit_of[d["binding"]] in units
        )
    # Every organization binds exactly the same collection of SOSE domains ...
    assert len(set(collections.values())) == 1
    assert len(next(iter(collections.values()))) >= 2
    # ... and the four organizations still read as four different archetypes.
    readings = {reading(a) for a in example["assessments"]}
    assert readings == {a["id"] for a in _model()["archetypes"]}


def test_autonomy_is_separate_and_not_inferred_from_the_archetype() -> None:
    assert "autonomy" not in _model()["record_fields"]["assessment"]["required"]
    assert _model()["reserved_fields"]["autonomy"] == "autonomy_not_separate"
    assert all(set(a) >= {"integration", "standardization"} for a in _model()["archetypes"])
    assert not any("autonomy" in a for a in _model()["archetypes"])
    assert _dimensions()["autonomy"]["external_anchor"] is None
    example = _example("same_archetype_different_autonomy")
    assert len({reading(a) for a in example["assessments"]}) == 1
    profiles: dict[str, dict[str, str]] = {}
    for record in example["autonomy"]:
        profiles.setdefault(record["unit"], {})[record["facet"]] = record["level"]
    assert len(profiles) == 2
    first, second = profiles.values()
    assert set(first) == set(second) == set(_dimensions()["autonomy"]["facets"])
    assert first != second


def test_matrix_units_read_per_view_and_reference_node() -> None:
    example = _example("matrix_views")
    views = {a["view"] for a in example["assessments"]}
    assert len(views) == 2
    assert len({reading(a) for a in example["assessments"]}) == 2
    references = {r["relative_to"] for r in example["autonomy"] if r["unit"] == "dep_fin_1"}
    containers = {
        r["target"] for r in example["structure"]["relations"]
        if r["type"] == "organizational_membership" and r["source"] == "dep_fin_1"
    }
    assert references == containers and len(references) == 2


def test_change_over_time_is_successive_and_transition_is_hybrid() -> None:
    example = _example("transition_over_time")
    ordered = sorted(example["assessments"], key=lambda a: a["valid_from"])
    for before, after in pairwise(ordered):
        assert before["valid_to"] == after["valid_from"]
    assert ordered[-1]["valid_to"] is None
    assert [reading(a) for a in ordered][1] == "hybrid"
    assert reading(ordered[0]) != reading(ordered[-1])


def test_communication_and_published_artifacts_stay_in_the_low_pole() -> None:
    poles = _model()["poles"]
    observables = _observables()
    assert observables["communication_frequency"]["max_level"] in poles["integration"]["low"]
    assert observables["reporting_exchange"]["max_level"] in poles["integration"]["low"]
    for artifact in ("common_template", "shared_data_definition", "same_platform",
                     "policy_config_reference"):
        assert observables[artifact]["max_level"] in poles["standardization"]["low"], artifact


def test_poles_partition_scales_and_archetypes_cover_the_grid_once() -> None:
    for dimension, partition in _model()["poles"].items():
        ranks = _ranks(dimension)
        assert sorted(partition["low"] + partition["high"]) == sorted(ranks)
        assert max(ranks[level] for level in partition["low"]) < min(
            ranks[level] for level in partition["high"]
        )
    grid = [(a["integration"], a["standardization"]) for a in _model()["archetypes"]]
    assert sorted(grid) == sorted((i, s) for i in ("low", "high") for s in ("low", "high"))
