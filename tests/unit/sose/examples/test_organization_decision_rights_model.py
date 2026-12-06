"""Make the #789 decision-rights model checkable.

docs/architecture/organization-decision-rights-model.v1.json is a reference model, not a
runtime API. This module holds its validator: every positive example must validate with
no violation, and every counterexample (an example-base plus mutations) must produce
exactly the one violation code it declares. The structure of each example is validated
by the #787 validator and its operating-model assessments by the #788 validator, which
also derives the archetype reading: decision rights bind to #787 nodes and relations and
sit next to #788 readings instead of redefining either.
"""
from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import date
from functools import cache
from itertools import combinations
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_operating_model import (
    _interval,
    _parse,
    reading,
)
from tests.unit.sose.examples.test_organization_operating_model import (
    validate as validate_operating_model,
)
from tests.unit.sose.examples.test_organization_structure_model import (
    validate as validate_structure,
)

ROOT = Path(__file__).resolve().parents[4]
MODEL_JSON = ROOT / "docs/architecture/organization-decision-rights-model.v1.json"
STRUCTURE_JSON = ROOT / "docs/architecture/organization-structure-model.v1.json"
COLLECTIONS = {
    "allocations": "allocation", "rules": "rule", "policies": "policy", "providers": "provider",
}
EXECUTION_BASIS = {"operational_responsibility", "shared_service_provision"}


@cache
def _model() -> dict:
    return json.loads(MODEL_JSON.read_text(encoding="utf-8"))


@cache
def _authority_kinds() -> frozenset[str]:
    return frozenset(json.loads(STRUCTURE_JSON.read_text(encoding="utf-8"))["authority_kinds"])


def _vocabulary(key: str) -> dict[str, dict]:
    return {item["id"]: item for item in _model()[key]}


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else [value]


# ------------------------------------------------------------------- intervals


def _covers(outer: tuple | None, inner: tuple | None) -> bool:
    if outer is None or inner is None:
        return False
    return outer[0] <= inner[0] and (
        outer[1] is None or (inner[1] is not None and inner[1] <= outer[1])
    )


def _overlap(first: tuple, second: tuple) -> bool:
    far = date.max
    return first[0] < (second[1] or far) and second[0] < (first[1] or far)


# ----------------------------------------------------------------------- reach


class _Context:
    """Lookups of one example: structure nodes/relations and the model records."""

    def __init__(self, item: dict) -> None:
        structure = item["structure"]
        self.nodes = {n["id"]: n for n in structure["nodes"]}
        self.relations = {r["id"]: r for r in structure["relations"]}
        self.allocations = {a["id"]: a for a in item["allocations"]}
        self.policies = {p["id"]: p for p in item["policies"]}
        self.item = item

    def _instants(self, span: tuple) -> list[date]:
        start, end = span
        bounds = {
            _parse(r[key]) for r in self.relations.values()
            for key in ("valid_from", "valid_to") if r[key]
        }
        return [start] + sorted(b for b in bounds if start < b and (end is None or b < end))

    def _ancestors(self, unit: str, instant: date) -> set[str]:
        up: dict[str, set[str]] = defaultdict(set)
        for relation in self.relations.values():
            span = _interval(relation)
            if span is None or not (span[0] <= instant and (span[1] is None or instant < span[1])):
                continue
            if relation["type"] == "organizational_membership":
                up[relation["source"]].add(relation["target"])
            elif relation["type"] == "control":
                up[relation["target"]].add(relation["source"])
        seen: set[str] = set()
        frontier = [unit]
        while frontier:
            for parent in up[frontier.pop()] - seen:
                seen.add(parent)
                frontier.append(parent)
        return seen

    def reaches(self, holder: str, units: list[str], span: tuple) -> bool:
        """`holder` is an ancestor of every unit at every instant of `span` (DRH02)."""
        return all(
            holder in self._ancestors(unit, instant)
            for instant in self._instants(span) for unit in units
        )

    def covering_relation(self, relation_type: str, source: str, target: str, span: tuple,
                          among: list[str] | None = None) -> bool:
        candidates = (
            self.relations.values() if among is None
            else [self.relations[r] for r in among if r in self.relations]
        )
        return any(
            r["type"] == relation_type and r["source"] == source and r["target"] == target
            and _covers(_interval(r), span)
            for r in candidates
        )

    def delegator(self, allocation: dict) -> str | None:
        relation = self.relations.get(allocation.get("delegation"))
        if allocation.get("mode") != "delegated" or relation is None:
            return None
        return relation["source"] if relation["type"] == "delegation" else None


# --------------------------------------------------------------------- records


def _field_errors(record: dict, record_type: str) -> list[str]:
    fields = _model()["record_fields"][record_type]
    reserved = _model()["reserved_fields"]
    allowed = set(fields["required"]) | set(fields["optional"])
    errors = [reserved[name] for name in record if name in reserved]
    if set(record) - allowed - set(reserved) or not set(fields["required"]) <= set(record):
        errors.append("unknown_field")
    return errors


def _authority_errors(record: dict) -> list[str]:
    source = record.get("authority_source")
    if not isinstance(source, dict):
        return ["missing_authority_source"]
    errors = _field_errors(source, "authority_source")
    if source.get("kind") not in _authority_kinds() or not _text(source.get("reference")):
        errors.append("missing_authority_source")
    return errors


def _node_errors(record: dict, roles: dict[str, list[str]], ctx: _Context) -> list[str]:
    """`roles` maps each node-valued field of `record` to the kinds it admits."""
    errors = []
    for field, kinds in roles.items():
        for node_id in _as_list(record.get(field)):
            if node_id not in ctx.nodes:
                errors.append("unknown_reference")
            elif ctx.nodes[node_id]["kind"] not in kinds:
                errors.append("kind_not_allowed")
    return errors


def _allocation_roles() -> dict[str, list[str]]:
    model = _model()
    return {
        "holders": model["holder_kinds"], "accountable": model["holder_kinds"],
        "executes": model["affected_kinds"], "affected": model["affected_kinds"],
        "consulted": model["participant_kinds"], "informed": model["participant_kinds"],
    }


def _reference_errors(allocation: dict, ctx: _Context) -> list[str]:
    errors = _node_errors(allocation, _allocation_roles(), ctx)
    delegation, policy = allocation.get("delegation"), allocation.get("policy")
    if delegation is not None and delegation not in ctx.relations:
        errors.append("unknown_reference")
    if policy is not None and policy not in ctx.policies:
        errors.append("unknown_reference")
    return errors


def _delegation_errors(allocation: dict, span: tuple, ctx: _Context) -> list[str]:
    relation = ctx.relations.get(allocation["delegation"])
    if allocation["mode"] != "delegated":
        return [] if allocation["delegation"] is None else ["delegation_mismatch"]
    if (
        relation is None or relation["type"] != "delegation"
        or allocation["holders"] != [relation["target"]]
        or not _covers(_interval(relation), span)
    ):
        return ["delegation_mismatch"]
    delegator = relation["source"]
    covered = any(
        other["id"] != allocation["id"] and delegator in other["holders"]
        and other["decision_class"] == allocation["decision_class"]
        and set(allocation["affected"]) <= set(other["affected"])
        and _covers(_interval(other), span)
        for other in ctx.allocations.values()
    )
    return [] if covered else ["delegation_exceeds_delegator"]


def _mode_errors(allocation: dict, span: tuple, ctx: _Context) -> list[str]:
    mode, holders, affected = allocation["mode"], allocation["holders"], allocation["affected"]
    if mode == "delegated":
        return []
    if mode == "central":
        ok = all(h not in affected and ctx.reaches(h, affected, span) for h in holders)
    elif mode == "local":
        ok = all(
            h in affected and ctx.reaches(h, [u for u in affected if u != h], span)
            for h in holders
        )
    else:
        ok = all(h in affected or ctx.reaches(h, affected, span) for h in holders)
    return [] if ok else ["mode_reach_mismatch"]


def _role_errors(allocation: dict, ctx: _Context) -> list[str]:
    errors = []
    holders = allocation["holders"]
    if len(set(holders)) != len(holders) or (
        (len(holders) >= 2) != (allocation["mode"] == "joint")
    ):
        errors.append("holder_count_mismatch")
    accountable = allocation["accountable"]
    if accountable not in holders and accountable != ctx.delegator(allocation):
        errors.append("accountability_mismatch")
    consulted, informed = set(allocation["consulted"]), set(allocation["informed"])
    if (set(holders) | {accountable}) & (consulted | informed) or consulted & informed:
        errors.append("role_overlap")
    return errors


def _execution_errors(allocation: dict, span: tuple, ctx: _Context) -> list[str]:
    affected = allocation["affected"]
    grounded = [
        unit in affected or any(
            ctx.covering_relation(kind, unit, target, span)
            for kind in EXECUTION_BASIS for target in affected
        )
        for unit in allocation["executes"]
    ]
    return [] if grounded and all(grounded) else ["execution_without_basis"]


def _policy_link_errors(allocation: dict, span: tuple, ctx: _Context) -> list[str]:
    policy = ctx.policies.get(allocation["policy"])
    if policy is None:
        return []
    if (
        policy["decision_class"] != allocation["decision_class"]
        or not set(allocation["affected"]) <= set(policy["applies_to"])
        or not _covers(_interval(policy), span)
    ):
        return ["policy_mismatch"]
    return []


def _allocation_errors(allocation: dict, ctx: _Context) -> list[str]:
    errors = _field_errors(allocation, "allocation") + _authority_errors(allocation)
    span = _interval(allocation)
    if span is None:
        errors.append("invalid_interval")
    if not _text(allocation.get("decision_scope")) or not allocation.get("affected"):
        errors.append("missing_scope")
    if (
        allocation.get("decision_class") not in _vocabulary("decision_classes")
        or allocation.get("mode") not in _vocabulary("modes")
    ):
        return [*errors, "unknown_vocabulary"]
    references = _reference_errors(allocation, ctx)
    if references or span is None or "unknown_field" in errors:
        return errors + references
    return (
        errors + _role_errors(allocation, ctx) + _delegation_errors(allocation, span, ctx)
        + _mode_errors(allocation, span, ctx) + _execution_errors(allocation, span, ctx)
        + _policy_link_errors(allocation, span, ctx)
    )


def _sound(allocation: dict) -> bool:
    return (
        allocation.get("mode") in _vocabulary("modes")
        and allocation.get("decision_class") in _vocabulary("decision_classes")
        and _interval(allocation) is not None
    )


def _conflict_errors(ctx: _Context) -> list[str]:
    candidates = [
        a for a in ctx.allocations.values() if _sound(a) and a["mode"] != "delegated"
    ]
    for first, second in combinations(candidates, 2):
        if (
            first["decision_class"] == second["decision_class"]
            and str(first["decision_scope"]).strip() == str(second["decision_scope"]).strip()
            and set(first["affected"]) & set(second["affected"])
            and _overlap(_interval(first), _interval(second))
        ):
            return ["conflicting_allocation"]
    return []


# ----------------------------------------------------------------------- rules


def _rule_position_ok(rule: dict, allocation: dict, span: tuple, ctx: _Context) -> bool:
    by, holders = rule["by"], allocation["holders"]
    if by in holders:
        return False
    if rule["kind"] == "veto":
        return by in allocation["affected"] or ctx.reaches(by, holders, span)
    return by == ctx.delegator(allocation) or ctx.reaches(by, holders, span)


def _rule_errors(rule: dict, ctx: _Context) -> list[str]:
    errors = _field_errors(rule, "rule") + _authority_errors(rule)
    span = _interval(rule)
    if span is None:
        errors.append("invalid_interval")
    if not _text(rule.get("trigger")):
        errors.append("missing_scope")
    if rule.get("kind") not in _vocabulary("rule_kinds"):
        return [*errors, "unknown_vocabulary"]
    errors += _node_errors(rule, {"by": _model()["holder_kinds"]}, ctx)
    allocation = ctx.allocations.get(rule.get("allocation"))
    if allocation is None:
        return [*errors, "unknown_reference"]
    if errors or span is None or not _sound(allocation):
        return errors
    if not _covers(_interval(allocation), span):
        errors.append("rule_outside_allocation")
    if not _rule_position_ok(rule, allocation, span, ctx):
        errors.append("rule_authority_mismatch")
    return errors


def _escalation_errors(item: dict, ctx: _Context) -> list[str]:
    escalated = {r.get("allocation") for r in item["rules"] if r.get("kind") == "escalation"}
    joint = [a["id"] for a in ctx.allocations.values() if a.get("mode") == "joint"]
    return [] if set(joint) <= escalated else ["joint_without_escalation"]


# -------------------------------------------------------------------- policies


def _layer_errors(policy: dict, span: tuple, ctx: _Context) -> list[str]:
    layer = _vocabulary("policy_layers")[policy["layer"]]
    optional = set(_model()["record_fields"]["policy"]["optional"])
    if set(policy) & optional != set(layer["fields"]):
        return ["policy_layer_mismatch"]
    if "parent" not in layer["fields"]:
        return []
    parent = ctx.policies.get(policy["parent"])
    if parent is None:
        return ["unknown_reference"]
    if (
        parent["layer"] != "global_policy"
        or parent["decision_class"] != policy["decision_class"]
        or not set(policy["applies_to"]) <= set(parent["applies_to"])
        or not _covers(_interval(parent), span)
    ):
        return ["policy_layer_mismatch"]
    if policy["layer"] == "local_exception" and (
        policy["approved_by"] != parent["owner"] or policy["valid_to"] is None
    ):
        return ["exception_mismatch"]
    if policy["layer"] == "configurable_parameter" and (
        policy["parameter"] not in parent.get("configurable", ())
    ):
        return ["parameter_not_declared"]
    return []


def _policy_errors(policy: dict, ctx: _Context) -> list[str]:
    errors = _field_errors(policy, "policy") + _authority_errors(policy)
    span = _interval(policy)
    if span is None:
        errors.append("invalid_interval")
    if not _text(policy.get("statement")) or not policy.get("applies_to"):
        errors.append("missing_scope")
    if (
        policy.get("layer") not in _vocabulary("policy_layers")
        or policy.get("decision_class") not in _vocabulary("decision_classes")
    ):
        return [*errors, "unknown_vocabulary"]
    roles = {"owner": _model()["holder_kinds"], "applies_to": _model()["affected_kinds"]}
    if "approved_by" in policy:
        roles["approved_by"] = _model()["holder_kinds"]
    errors += _node_errors(policy, roles, ctx)
    if errors or span is None:
        return errors
    owner = policy["owner"]
    others = [u for u in policy["applies_to"] if u != owner]
    if not ctx.reaches(owner, others, span):
        errors.append("policy_owner_out_of_reach")
    return errors + _layer_errors(policy, span, ctx)


# ------------------------------------------------------------------- providers


def _provider_basis(provider: dict, span: tuple, ctx: _Context) -> bool:
    node = provider["node"]
    if provider["role"] == "shared_service":
        return all(
            ctx.covering_relation("shared_service_provision", node, consumer, span,
                                  among=provider["relations"])
            for consumer in provider["consumers"]
        )
    allocations, policies = ctx.allocations.values(), ctx.policies.values()
    return not provider["relations"] and all(
        any(node in a["consulted"] and consumer in a["affected"] for a in allocations)
        or any(p["owner"] == node and consumer in p["applies_to"] for p in policies)
        for consumer in provider["consumers"]
    )


def _provider_errors(provider: dict, ctx: _Context) -> list[str]:
    errors = _field_errors(provider, "provider")
    span = _interval(provider)
    if span is None:
        errors.append("invalid_interval")
    if not _text(provider.get("capability")) or not provider.get("consumers"):
        errors.append("missing_scope")
    role = _vocabulary("provider_roles").get(provider.get("role"))
    if role is None:
        return [*errors, "unknown_vocabulary"]
    errors += _node_errors(
        provider, {"node": role["node_kinds"], "consumers": _model()["affected_kinds"]}, ctx,
    )
    if any(r not in ctx.relations for r in provider.get("relations", ())):
        errors.append("unknown_reference")
    if errors or span is None:
        return errors
    return [] if _provider_basis(provider, span, ctx) else ["provider_without_basis"]


# -------------------------------------------------------------------- validate


def validate(item: dict) -> set[str]:
    """Return the violation codes of one example (empty when valid)."""
    structure = item["structure"]
    if validate_structure(structure):
        return {"invalid_structure"}
    operating_model = {
        "structure": structure, "assessments": item["operating_model"]["assessments"],
        "autonomy": [], "component_domains": [],
    }
    errors = ["invalid_operating_model"] if validate_operating_model(operating_model) else []
    ids = [record["id"] for collection in COLLECTIONS for record in item[collection]]
    if len(ids) != len(set(ids)):
        errors.append("duplicate_id")
    ctx = _Context(item)
    for allocation in item["allocations"]:
        errors += _allocation_errors(allocation, ctx)
    for rule in item["rules"]:
        errors += _rule_errors(rule, ctx)
    for policy in item["policies"]:
        errors += _policy_errors(policy, ctx)
    for provider in item["providers"]:
        errors += _provider_errors(provider, ctx)
    return set(errors + _conflict_errors(ctx) + _escalation_errors(item, ctx))


def _collection(item: dict, name: str) -> list[dict]:
    if name in ("nodes", "relations", "bindings"):
        return item["structure"][name]
    if name == "assessments":
        return item["operating_model"]["assessments"]
    return item[name]


def materialize(counterexample: dict) -> dict:
    """Apply a counterexample's mutations to a deep copy of its example-base."""
    item = copy.deepcopy(_example(counterexample["base"]))
    for mutation in counterexample["mutations"]:
        records = _collection(item, mutation["collection"])
        if mutation["op"] == "add":
            records.append(mutation["record"])
        elif mutation["op"] == "remove":
            records[:] = [r for r in records if r["id"] != mutation["id"]]
        else:
            target = next(r for r in records if r["id"] == mutation["id"])
            target[mutation["field"]] = mutation["value"]
    return item


# ----------------------------------------------------------------------- tests


def _ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


def _example(example_id: str) -> dict:
    return next(e for e in _model()["examples"] if e["id"] == example_id)


@pytest.mark.parametrize("example", _model()["examples"], ids=_ids(_model()["examples"]))
def test_positive_examples_validate_and_read_as_declared(example: dict) -> None:
    assert validate(example) == set()
    assert example["demonstrates"] and example["description"]
    readings = {reading(a) for a in example["operating_model"]["assessments"]}
    assert readings == {example["expected_reading"]}


@pytest.mark.parametrize(
    "counterexample", _model()["counterexamples"], ids=_ids(_model()["counterexamples"]),
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["mutations"]
    assert validate(materialize(counterexample)) == {counterexample["violates"]}


def test_mutations_never_touch_the_examples() -> None:
    before = json.dumps(_model()["examples"], sort_keys=True)
    for counterexample in _model()["counterexamples"]:
        materialize(counterexample)
    assert json.dumps(_model()["examples"], sort_keys=True) == before


def test_every_invariant_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _model()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _model()["counterexamples"]} == set(codes)
    assert len(set(_ids(_model()["counterexamples"]))) == len(_model()["counterexamples"])
    assert set(_model()["reserved_fields"].values()) <= set(codes)


def test_each_archetype_has_central_authority_and_local_autonomy() -> None:
    archetypes = set()
    for example in _model()["examples"]:
        (archetype,) = {reading(a) for a in example["operating_model"]["assessments"]}
        archetypes.add(archetype)
        modes = {a["mode"] for a in example["allocations"]}
        assert {"central", "local"} <= modes, example["id"]
    operating_model = json.loads(
        (ROOT / _model()["operating_model"]["path"]).read_text(encoding="utf-8"),
    )
    assert archetypes == {a["id"] for a in operating_model["archetypes"]}


def test_examples_cover_the_whole_vocabulary() -> None:
    examples = _model()["examples"]
    allocations = [a for e in examples for a in e["allocations"]]
    assert {a["decision_class"] for a in allocations} == set(_vocabulary("decision_classes"))
    assert {a["mode"] for a in allocations} == set(_vocabulary("modes"))
    for role in _model()["roles"]:
        assert any(_as_list(a[role["field"]]) for a in allocations), role["id"]
    assert {r["kind"] for e in examples for r in e["rules"]} == set(_vocabulary("rule_kinds"))
    layers = {p["layer"] for e in examples for p in e["policies"]}
    assert layers == set(_vocabulary("policy_layers"))
    roles = {p["role"] for e in examples for p in e["providers"]}
    assert roles == set(_vocabulary("provider_roles"))


def test_providers_never_hold_rights_by_presumption() -> None:
    for example in _model()["examples"]:
        for provider in example["providers"]:
            node = provider["node"]
            for allocation in example["allocations"]:
                if node in allocation["holders"]:
                    # A provider decides only through an explicit delegation.
                    assert allocation["mode"] == "delegated", allocation["id"]
                else:
                    assert allocation["accountable"] != node, allocation["id"]


def test_central_authority_does_not_execute_by_presumption() -> None:
    central = [
        a for e in _model()["examples"] for a in e["allocations"] if a["mode"] == "central"
    ]
    assert central
    for allocation in central:
        assert not set(allocation["holders"]) & set(allocation["executes"]), allocation["id"]


def test_delegation_keeps_the_delegators_accountability_and_escalation() -> None:
    example = _example("unified_shared_services")
    ctx = _Context(example)
    (delegated,) = [a for a in example["allocations"] if a["mode"] == "delegated"]
    delegator = ctx.delegator(delegated)
    assert delegator is not None and delegator not in delegated["holders"]
    assert delegated["accountable"] == delegator
    assert any(
        r["allocation"] == delegated["id"] and r["kind"] == "escalation" and r["by"] == delegator
        for r in example["rules"]
    )


def test_reach_ignores_service_and_information_relations() -> None:
    reach = _model()["reach"]
    assert reach["relations"] == ["organizational_membership", "control"]
    ctx = _Context(_example("unified_shared_services"))
    span = (date(2024, 1, 1), None)
    assert ctx.reaches("hold_u", ["sub_ua", "sub_ub", "ssc_u"], span)
    assert not ctx.reaches("ssc_u", ["sub_ua"], span)
    assert not ctx.reaches("sub_ua", ["ssc_u"], span)


def test_reach_follows_membership_and_control_over_time() -> None:
    ctx = _Context(_example("diversified_holding"))
    assert ctx.reaches("hold_d", ["ou_dn"], (date(2024, 1, 1), None))
    # Before the structure exists nothing is reached.
    assert not ctx.reaches("hold_d", ["ou_dn"], (date(2023, 1, 1), None))
    ctx.relations["c_dn"] = {**ctx.relations["c_dn"], "valid_to": "2025-01-01"}
    assert ctx.reaches("hold_d", ["sub_dn"], (date(2024, 1, 1), date(2025, 1, 1)))
    assert not ctx.reaches("hold_d", ["sub_dn"], (date(2024, 1, 1), None))
