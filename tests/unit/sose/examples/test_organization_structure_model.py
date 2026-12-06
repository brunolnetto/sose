"""Make the #787 organizational structure model checkable.

docs/architecture/organization-structure-model.v1.json is a reference model and
vocabulary, not a runtime API. This module holds its validator: every positive
example must validate with no violation, and every counterexample must produce
exactly the one violation code it declares. Each invariant has a counterexample,
so weakening the validator (or the model) fails a test.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
INTERNAL_ONLY_ONE_SIDE = {"contract", "information_exchange"}
ENUM_ATTRIBUTES = ("view", "control_mode", "contract_type", "arrangement_role")


@cache
def _model() -> dict:
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


def _kinds() -> dict[str, dict]:
    return {t["id"]: t for t in _model()["terms"] if t["term_type"] == "kind"}


def _relation_types() -> dict[str, dict]:
    return {r["id"]: r for r in _model()["relation_types"]}


def _views() -> dict[str, dict]:
    return {v["id"]: v for v in _model()["views"]}


# --------------------------------------------------------------------- records


def _field_errors(record: dict, record_type: str) -> list[str]:
    fields = _model()["record_fields"][record_type]
    allowed = set(fields["required"]) | set(fields["optional"])
    extra = set(record) - allowed
    errors = ["derived_relation"] if "derived_from" in extra else []
    if extra - {"derived_from"} or not set(fields["required"]) <= set(record):
        errors.append("unknown_field")
    return errors


def _authority_ok(source: object) -> bool:
    return (
        isinstance(source, dict)
        and source.get("kind") in _model()["authority_kinds"]
        and isinstance(source.get("reference"), str)
        and bool(source["reference"].strip())
    )


def _node_errors(node: dict) -> list[str]:
    errors = _field_errors(node, "node")
    kind = _kinds().get(node.get("kind"))
    if kind is None:
        return [*errors, "unknown_kind"]
    identity = node.get("legal_identity")
    if identity is not None and node["kind"] != "legal_entity":
        errors.append("legal_identity_on_non_legal_entity")
    if node["kind"] == "legal_entity":
        if identity is None:
            errors.append("legal_entity_without_legal_identity")
        else:
            errors += _field_errors(identity, "legal_identity")
            if not _authority_ok(identity.get("authority_source")):
                errors.append("missing_authority")
    roles = node.get("external_roles")
    external = node["kind"] == "external_party"
    if (roles is not None) != external or (external and not roles):
        errors.append("kind_field_mismatch")
    return errors


def _parse(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _temporal_errors(relation: dict) -> list[str]:
    if relation.get("valid_from") is None:
        return ["missing_validity"]
    start, end = _parse(relation["valid_from"]), relation.get("valid_to")
    if start is None or (end is not None and (_parse(end) is None or _parse(end) <= start)):
        return ["invalid_interval"]
    return []


def _attribute_errors(relation: dict, spec: dict) -> list[str]:
    errors = []
    for name, vocabulary in spec["attributes"].items():
        value = relation.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors.append("missing_attribute")
        elif isinstance(vocabulary, list) and value not in vocabulary:
            errors.append("invalid_attribute")
    if set(relation) & (set(ENUM_ATTRIBUTES) | {"scope"}) - set(spec["attributes"]):
        errors.append("unknown_field")
    return errors


def _endpoint_errors(relation: dict, spec: dict, nodes: dict[str, dict]) -> list[str]:
    source, target = nodes[relation["source"]], nodes[relation["target"]]
    if source["kind"] not in spec["source_kinds"] or target["kind"] not in spec["target_kinds"]:
        return ["kind_not_allowed_for_relation"]
    errors = []
    if spec["id"] in INTERNAL_ONLY_ONE_SIDE and source["kind"] == target["kind"] == "external_party":
        errors.append("external_only_relation")
    if (
        spec["id"] == "shared_service_provision"
        and source["kind"] == "external_party"
        and "outsourcer" not in source["external_roles"]
    ):
        errors.append("kind_field_mismatch")
    view = _views().get(relation.get("view"))
    if spec["id"] == "organizational_membership" and view is not None and (
        source["kind"] not in view["member_kinds"]
        or target["kind"] not in view["container_kinds"]
    ):
        errors.append("view_not_allowed")
    allowed_roles = _model()["arrangement_roles"].get(target["kind"], ())
    if spec["id"] == "affiliation" and relation.get("arrangement_role") not in allowed_roles:
        errors.append("arrangement_role_mismatch")
    return errors


def _relation_errors(relation: dict, nodes: dict[str, dict]) -> list[str]:
    errors = _field_errors(relation, "relation")
    spec = _relation_types().get(relation.get("type"))
    if spec is None:
        return [*errors, "unknown_relation_type"]
    errors += _temporal_errors(relation) + _attribute_errors(relation, spec)
    if isinstance(relation.get("authority_source"), dict):
        errors += _field_errors(relation["authority_source"], "authority_source")
    if spec["authority"] == "required" and not _authority_ok(relation.get("authority_source")):
        errors.append("missing_authority")
    if relation.get("source") not in nodes or relation.get("target") not in nodes:
        return [*errors, "dangling_endpoint"]
    if relation["source"] == relation["target"]:
        return [*errors, "self_relation"]
    return errors + _endpoint_errors(relation, spec, nodes)


def _binding_errors(binding: dict, nodes: dict[str, dict]) -> list[str]:
    errors = _field_errors(binding, "binding")
    node = nodes.get(binding.get("node"))
    if node is None:
        return [*errors, "binding_unknown_node"]
    if node["kind"] not in _model()["binding_kinds"]:
        errors.append("binding_kind_not_allowed")
    return errors


# ------------------------------------------------------------ structural rules


def _active(relation: dict, instant: date) -> bool:
    end = relation["valid_to"]
    return _parse(relation["valid_from"]) <= instant and (end is None or instant < _parse(end))


def _instants(relations: list[dict]) -> list[date]:
    bounds = {r["valid_from"] for r in relations} | {r["valid_to"] for r in relations}
    return sorted(_parse(b) for b in bounds if b is not None)


def _has_cycle(edges: list[tuple[str, str]]) -> bool:
    graph: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        graph[source].add(target)
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: str) -> bool:
        if node in done:
            return False
        if node in visiting:
            return True
        visiting.add(node)
        found = any(visit(child) for child in graph[node])
        visiting.discard(node)
        done.add(node)
        return found

    return any(visit(node) for node in list(graph))


def _control_errors(active: list[dict]) -> list[str]:
    controls = [r for r in active if r["type"] == "control"]
    errors = ["hierarchy_cycle"] if _has_cycle([(r["source"], r["target"]) for r in controls]) else []
    modes: dict[str, list[str]] = defaultdict(list)
    for relation in controls:
        modes[relation["target"]].append(relation["control_mode"])
    if any(m.count("sole") > 1 or ("sole" in m and "joint" in m) for m in modes.values()):
        errors.append("conflicting_sole_control")
    return errors


def _hierarchy_errors(active: list[dict]) -> list[str]:
    errors = []
    memberships = [r for r in active if r["type"] == "organizational_membership"]
    for view in _views():
        edges = [(r["source"], r["target"]) for r in memberships if r["view"] == view]
        if len({source for source, _ in edges}) != len(edges):
            errors.append("multiple_containers_in_view")
        if _has_cycle(edges):
            errors.append("hierarchy_cycle")
    operated = [r["target"] for r in active if r["type"] == "operational_responsibility"]
    if len(set(operated)) != len(operated):
        errors.append("multiple_operational_responsibles")
    return errors + _control_errors(active)


def _identity_errors(structure: dict) -> list[str]:
    errors = []
    bound = [(b["organization_id"], b["component_id"]) for b in structure["bindings"]]
    if len(set(bound)) != len(bound):
        errors.append("component_bound_twice")
    legal = {
        n["legal_identity"]["identifier"]
        for n in structure["nodes"] if isinstance(n.get("legal_identity"), dict)
    }
    sose_ids = {
        b[key] for b in structure["bindings"] for key in ("organization_id", "component_id", "owner_id")
    }
    if legal & sose_ids:
        errors.append("legal_identifier_reuses_sose_id")
    return errors


def validate(structure: dict) -> set[str]:
    """Return the violation codes of one example structure (empty when valid)."""
    nodes = {n["id"]: n for n in structure["nodes"]}
    ids = [n["id"] for n in structure["nodes"]] + [
        r["id"] for r in structure["relations"]
    ] + [b["id"] for b in structure["bindings"]]
    errors = ["duplicate_id"] if len(ids) != len(set(ids)) else []
    for node in structure["nodes"]:
        errors += _node_errors(node)
    sound = []
    for relation in structure["relations"]:
        relation_errors = _relation_errors(relation, nodes)
        errors += relation_errors
        if not relation_errors:
            sound.append(relation)
    for binding in structure["bindings"]:
        errors += _binding_errors(binding, nodes)
    for instant in _instants(sound):
        errors += _hierarchy_errors([r for r in sound if _active(r, instant)])
    return set(errors + _identity_errors(structure))


# ----------------------------------------------------------------------- tests


def _ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


@pytest.mark.parametrize("example", _model()["examples"], ids=_ids(_model()["examples"]))
def test_positive_examples_validate(example: dict) -> None:
    assert validate(example) == set()
    assert example["demonstrates"] and example["description"]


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


def test_examples_cover_every_kind_relation_view_and_role() -> None:
    examples = _model()["examples"]
    nodes = [n for e in examples for n in e["nodes"]]
    relations = [r for e in examples for r in e["relations"]]
    assert {n["kind"] for n in nodes} == set(_kinds())
    assert {r["type"] for r in relations} == set(_relation_types())
    assert {r["view"] for r in relations if "view" in r} == set(_views())
    glossary_roles = {t["id"] for t in _model()["terms"] if t["term_type"] == "role"}
    arrangement_roles = {r["arrangement_role"] for r in relations if "arrangement_role" in r}
    external_roles = {role for n in nodes for role in n.get("external_roles", ())}
    declared = {r for values in _model()["arrangement_roles"].values() for r in values}
    assert arrangement_roles == declared
    assert external_roles == {"customer", "supplier", "regulator", "outsourcer", "contractual_partner"}
    assert arrangement_roles | external_roles <= glossary_roles


def _example(example_id: str) -> dict:
    return next(e for e in _model()["examples"] if e["id"] == example_id)


def test_legal_entity_contains_several_operating_units_under_distinct_views() -> None:
    relations = _example("group_with_multiple_views")["relations"]
    legal = defaultdict(set)
    operational = {}
    for r in relations:
        if r["type"] == "organizational_membership" and r["view"] == "legal":
            legal[r["target"]].add(r["source"])
        if r["type"] == "organizational_membership" and r["view"] == "operational":
            operational[r["source"]] = r["target"]
    assert {"ou_dc", "ou_store"} <= legal["sub_a"]
    # The operational container spans two legal entities: views are distinct hierarchies.
    assert operational["ou_dc"] == operational["ou_b"] == "bu_retail"
    assert "ou_b" in legal["sub_b"]


def test_network_without_corporate_hierarchy_and_sharing_without_control() -> None:
    relations = _example("franchise_network_without_ownership")["relations"]
    types = {r["type"] for r in relations}
    assert "information_exchange" in types and "contract" in types
    assert not types & {"control", "legal_ownership", "delegation"}
    for spec in _relation_types().values():
        if spec["id"] in {"information_exchange", "shared_service_provision", "contract"}:
            assert {"legal_ownership", "control", "delegation"} <= set(spec["does_not_imply"])


def test_temporal_change_of_control_is_valid_only_without_overlap() -> None:
    example = _example("change_of_control_over_time")
    assert validate(example) == set()
    shifted = json.loads(json.dumps(example))
    shifted["relations"][1]["valid_from"] = "2024-06-30"
    assert validate(shifted) == {"conflicting_sole_control"}


def test_operating_units_are_never_legal_persons() -> None:
    legal_person = {kind_id: kind["legal_person"] for kind_id, kind in _kinds().items()}
    # Only legal_entity is a legal person; an external party's legal nature is not modelled.
    assert legal_person.pop("legal_entity") is True
    assert legal_person.pop("external_party") is None
    assert set(legal_person.values()) == {False}
    assert "legal_entity" not in _model()["binding_kinds"]
    assert "external_party" not in _model()["binding_kinds"]


def test_examples_contain_no_real_legal_facts() -> None:
    structures = _model()["examples"] + _model()["counterexamples"]
    for structure in structures:
        for node in structure["nodes"]:
            identity = node.get("legal_identity")
            if identity:
                assert identity["scheme"] == identity["jurisdiction"] == "synthetic"
                assert identity["identifier"].startswith("SYN-")
                assert identity["authority_source"]["reference"].startswith("synthetic:")
        for relation in structure["relations"]:
            source = relation.get("authority_source")
            if source:
                assert source["reference"].startswith("synthetic:"), relation["id"]
