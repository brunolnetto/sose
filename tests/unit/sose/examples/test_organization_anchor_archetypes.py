"""Make the #790 anchor-archetype selection checkable.

docs/architecture/organization-anchor-archetypes.v1.json selects one anchor
archetype per MIT CISR quadrant (as named by the #788 model) with explicit
selection criteria. This module holds its validator: every reference resolves to a
term of the #787, #788 or #789 models or of the canonical domain matrix, every
quadrant is covered exactly once, every cited domain exists in the matrix and in
the executable catalog, the #788 reader re-derives each anchor's quadrant,
exclusion boundaries and falsifiers, witnesses come from the #788/#789 examples,
and the Trading Company split between demonstrated and desired properties cites
code and tests that exist. The selection must validate with no violation, and
every counterexample must produce exactly the one violation code it declares.
"""
from __future__ import annotations

import ast
import copy
import json
from functools import cache
from itertools import combinations
from pathlib import Path

import pytest

from sose.examples.catalog import builtin_catalog
from tests.unit.sose.examples.test_organization_operating_model import _model as _operating
from tests.unit.sose.examples.test_organization_operating_model import reading

ROOT = Path(__file__).resolve().parents[4]
SELECTION_JSON = ROOT / "docs/architecture/organization-anchor-archetypes.v1.json"
ASSESSED = ("integration", "standardization")
POLES = ("low", "high")
WITNESS_MODELS = {"788", "789"}


def _load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


@cache
def _selection() -> dict:
    return json.loads(SELECTION_JSON.read_text(encoding="utf-8"))


@cache
def _models() -> dict[str, dict]:
    pins = _selection()["pins"]
    return {
        "787": _load(pins["structure_model"]["path"]),
        "788": _load(pins["operating_model"]["path"]),
        "789": _load(pins["decision_rights_model"]["path"]),
        "matrix": _load(pins["domain_matrix"]["path"]),
    }


def _ids(records: list[dict]) -> set[str]:
    return {r["id"] for r in records}


def _787(group: str) -> set[str]:
    model = _models()["787"]
    if group in ("kind", "role"):
        return {t["id"] for t in model["terms"] if t["term_type"] == group}
    return _ids(model[{"relation_type": "relation_types", "view": "views",
                       "identity": "identities"}[group]])


GROUP_KEYS = {
    "788": {"dimension": "dimensions", "facet": "facets", "observable": "observables",
            "archetype": "archetypes", "example": "examples"},
    "789": {"role": "roles", "mode": "modes", "decision_class": "decision_classes",
            "rule_kind": "rule_kinds", "policy_layer": "policy_layers",
            "provider_role": "provider_roles", "example": "examples"},
    "matrix": {"domain": "domains", "organization": "organizations", "flow": "composed_flows"},
}


@cache
def vocabulary(model: str, group: str) -> frozenset[str]:
    """Terms of `group` in a pinned model; empty when the group is not in the grammar."""
    if group not in _selection()["ref_grammar"].get(model, ()):
        return frozenset()
    if model == "787":
        return frozenset(_787(group))
    return frozenset(_ids(_models()[model][GROUP_KEYS[model][group]]))


def resolves(ref: object, group: str | None = None) -> bool:
    if not isinstance(ref, str) or ref.count(":") != 2:
        return False
    model, kind, term = ref.split(":")
    return (group is None or kind == group) and term in vocabulary(model, kind)


def _term(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def _facet_dimension(facet_ref: str) -> str:
    return next(f["dimension"] for f in _operating()["facets"] if f["id"] == _term(facet_ref))


def _pole_of(dimension: str, level: str) -> str:
    return next(p for p, levels in _operating()["poles"][dimension].items() if level in levels)


def _quadrant(card: dict) -> dict:
    return next(a for a in _operating()["archetypes"] if a["id"] == _term(card["quadrant"]))


def _assessment(poles: dict[str, str]) -> dict:
    """A synthetic #788 assessment with one level per facet, in the requested pole."""
    record: dict = {dimension: {} for dimension in ASSESSED}
    for facet, pole in poles.items():
        dimension = _facet_dimension(facet)
        record[dimension][_term(facet)] = {"level": _operating()["poles"][dimension][pole][0]}
    return record


def _flip(pole: str) -> str:
    return POLES[1 - POLES.index(pole)]


# ------------------------------------------------------------------ the anchor cards


def _valid_properties(card: dict) -> list[dict]:
    return [p for p in card["defining_properties"]
            if resolves(p.get("facet"), "facet") and _facet_dimension(p["facet"]) in ASSESSED]


def _ideal_poles(card: dict) -> dict[str, str]:
    """The card's facets placed in the poles its quadrant gives to each dimension."""
    quadrant = _quadrant(card)
    return {p["facet"]: quadrant[_facet_dimension(p["facet"])] for p in _valid_properties(card)}


def _property_errors(prop: dict, quadrant: dict) -> list[str]:
    if not resolves(prop.get("facet")):
        return ["unresolved_ref"]
    if not resolves(prop["facet"], "facet") or _facet_dimension(prop["facet"]) not in ASSESSED:
        return ["non_defining_property"]
    dimension = _facet_dimension(prop["facet"])
    errors = [] if prop["pole"] == quadrant[dimension] else ["pole_mismatch"]
    observables = {o["id"]: o for o in _operating()["observables"]}
    cited = [observables.get(_term(o)) for o in prop["observables"]
             if resolves(o, "observable")]
    if len(cited) != len(prop["observables"]):
        return errors + ["unresolved_ref"]
    poles = [_pole_of(dimension, o["max_level"]) for o in cited]
    if (
        any(_term(prop["facet"]) not in o["facets"] for o in cited)
        or (prop["pole"] == "high" and "high" not in poles)
        or (prop["pole"] == "low" and "high" in poles)
    ):
        errors.append("observable_mismatch")
    return errors


def _coverage_errors(card: dict) -> list[str]:
    facets = [p["facet"] for p in _valid_properties(card)]
    errors = ["redundant_property"] if len(facets) != len(set(facets)) else []
    if {_facet_dimension(f) for f in facets} != set(ASSESSED):
        errors.append("dimension_not_covered")
    elif reading(_assessment({p["facet"]: p["pole"] for p in _valid_properties(card)})) != _term(
        card["quadrant"]
    ):
        errors.append("pole_mismatch")
    return errors


def _boundary_errors(card: dict) -> list[str]:
    ideal = _ideal_poles(card)
    flips = [b["flip"] for b in card["exclusion_boundaries"]]
    errors = [] if sorted(flips) == sorted(f"788:dimension:{d}" for d in ASSESSED) else [
        "missing_exclusion"
    ]
    for boundary in card["exclusion_boundaries"]:
        dimension = _term(boundary["flip"])
        flipped = {f: _flip(p) if _facet_dimension(f) == dimension else p
                   for f, p in ideal.items()}
        if boundary["reading"] != f"788:archetype:{reading(_assessment(flipped))}":
            errors.append("exclusion_mismatch")
    return errors


def _falsifier_errors(card: dict) -> list[str]:
    if not card["falsifiers"]:
        return ["not_falsifiable"]
    ideal = _ideal_poles(card)
    by_id = {p["id"]: p["facet"] for p in _valid_properties(card)}
    errors = []
    for falsifier in card["falsifiers"]:
        facet = by_id.get(falsifier["property"])
        if facet is None:
            errors.append("falsifier_mismatch")
            continue
        derived = reading(_assessment({**ideal, facet: _flip(ideal[facet])}))
        expected = derived if derived in ("hybrid", "undetermined") else f"788:archetype:{derived}"
        if falsifier["reading"] != expected:
            errors.append("falsifier_mismatch")
    return errors


def _witness_assessment(witness: dict) -> tuple[dict, dict] | None:
    if not resolves(witness["example"], "example"):
        return None
    model = witness["example"].split(":")[0]
    example = next(e for e in _models()[model]["examples"] if e["id"] == _term(witness["example"]))
    assessments = example["assessments"] if model == "788" else example["operating_model"][
        "assessments"
    ]
    found = [a for a in assessments if a["id"] == witness["assessment"]]
    return (example, found[0]) if found else None


def _witness_domains(example: dict, assessment: dict) -> set[str]:
    bindings = {b["id"] for b in example["structure"]["bindings"] if b["node"] in assessment["units"]}
    return {f"matrix:domain:{c['domain']}" for c in example.get("component_domains", ())
            if c["binding"] in bindings}


def _witness_errors(card: dict) -> list[str]:
    errors = []
    models = {w["example"].split(":")[0] for w in card["witnesses"]}
    if not WITNESS_MODELS <= models:
        errors.append("witness_mismatch")
    domains = set()
    for witness in card["witnesses"]:
        found = _witness_assessment(witness)
        if found is None or reading(found[1]) != _term(card["quadrant"]):
            errors.append("witness_mismatch")
        elif witness["example"].startswith("788:"):
            domains |= _witness_domains(*found)
    if not domains <= set(card["sose_domains"]):
        errors.append("witness_domain_missing")
    return errors


def _domain_errors(card: dict) -> list[str]:
    catalog = set(builtin_catalog().names(kind="domain"))
    ok = all(resolves(d, "domain") and _term(d) in catalog for d in card["sose_domains"])
    return [] if ok else ["unknown_domain"]


def _evidence_errors(card: dict) -> list[str]:
    evidence = card["external_evidence"]
    crosswalk = _load(_selection()["pins"]["crosswalk"]["path"])
    registry = _load(crosswalk["registry"]["path"])
    recommendation = next(
        (r for r in crosswalk["recommendations"] if r["id"] == evidence["recommendation"]), None
    )
    mapping = next((m for m in crosswalk["mappings"] if m["id"] == evidence["mapping"]), None)
    source = next((s for s in registry["sources"] if s["id"] == evidence["source"]), None)
    ok = (
        recommendation is not None and mapping is not None and source is not None
        and card["quadrant"] in recommendation["targets"]
        and mapping["id"] in recommendation["supporting_mappings"]
        and mapping["target"] == card["quadrant"]
        and {a["source"] for a in recommendation["anchors"]} == {source["id"]}
        and evidence["claim_gate"] == source["claim_gate"] == mapping["claim_gate"]
    )
    return [] if ok else ["external_evidence_mismatch"]


def _sector_errors(card: dict) -> list[str]:
    reserved = set(card) & set(_selection()["reserved_fields"])
    unconditional = any(not i["condition"].strip() for i in card["illustrative_instances"])
    return ["sector_as_definition"] if reserved or unconditional else []


def _card_refs(card: dict) -> list[object]:
    refs = [card["quadrant"], *card["characteristic_structure"],
            *card["decision_rights_illustration"]]
    refs += [r for b in card["exclusion_boundaries"] for r in (b["flip"], b["reading"])]
    refs += [i["matrix_organization"] for i in card["illustrative_instances"]
             if i["matrix_organization"] is not None]
    return refs


def _duplicates(values: list[str]) -> bool:
    return len(values) != len(set(values))


def card_errors(card: dict) -> list[str]:
    if not resolves(card["quadrant"], "archetype"):
        return ["unresolved_ref"]
    errors = [] if all(resolves(r) for r in _card_refs(card)) else ["unresolved_ref"]
    for prop in card["defining_properties"]:
        errors += _property_errors(prop, _quadrant(card))
    for collection in ("defining_properties", "exclusion_boundaries", "falsifiers"):
        if _duplicates([r["id"] for r in card[collection]]):
            errors.append("duplicate_id")
    coverage = _coverage_errors(card)
    if not set(coverage) & {"redundant_property", "dimension_not_covered"}:
        # Boundaries and falsifiers are re-derived only from a well-formed facet set.
        coverage += _boundary_errors(card) + _falsifier_errors(card)
    return (errors + coverage + _witness_errors(card) + _domain_errors(card) + _evidence_errors(card)
            + _sector_errors(card))


def _distinct(first: dict, second: dict) -> bool:
    a, b = _ideal_poles(first), _ideal_poles(second)
    return any(a[f] != b[f] for f in set(a) & set(b))


def _covers_both(card: dict) -> bool:
    return {_facet_dimension(f) for f in _ideal_poles(card)} == set(ASSESSED)


def selection_errors(cards: list[dict]) -> list[str]:
    quadrants = [c["quadrant"] for c in cards]
    expected = sorted(f"788:archetype:{a['id']}" for a in _operating()["archetypes"])
    errors = [] if sorted(quadrants) == expected else ["quadrant_coverage"]
    valid = [c for c in cards if resolves(c["quadrant"], "archetype") and _covers_both(c)]
    for first, second in combinations(valid, 2):
        if first["quadrant"] != second["quadrant"] and not _distinct(first, second):
            errors.append("indistinct_pair")
    return errors


# ------------------------------------------------------- Trading Company and the rest


def _symbol_defined(path: Path, symbol: str) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return any(isinstance(n, kinds) and n.name == symbol for n in ast.walk(tree))


def evidence_resolves(reference: str) -> bool:
    path, _, symbol = reference.partition("::")
    target = ROOT / path
    return bool(symbol) and target.is_file() and _symbol_defined(target, symbol)


def _demonstrated_errors(item: dict) -> list[str]:
    errors = [] if resolves(item["property"]) else ["unresolved_ref"]
    if not item["evidence"] or not all(evidence_resolves(e) for e in item["evidence"]):
        errors.append("unresolved_evidence")
    if not any(e.startswith("tests/") for e in item["evidence"]):
        errors.append("demonstrated_without_test")
    if item["observable"] is not None:
        prop = {"facet": item["property"], "pole": item["pole"], "observables": [item["observable"]]}
        quadrant = {d: item["pole"] for d in ASSESSED}
        errors += _property_errors(prop, quadrant)
    return errors


def _desired_errors(item: dict) -> list[str]:
    errors = [] if resolves(item["property"]) else ["unresolved_ref"]
    if "evidence" in item:
        errors.append("desired_with_evidence")
    if not (ROOT / item["blocked_by"]).is_file():
        errors.append("unresolved_evidence")
    return errors


def trading_company_errors(tc: dict) -> list[str]:
    errors = [] if resolves(tc["matrix_organization"], "organization") else ["unresolved_ref"]
    for item in tc["demonstrated"]:
        errors += _demonstrated_errors(item)
    for item in tc["desired"]:
        errors += _desired_errors(item)
    facets = {i["property"]: i["pole"] for i in tc["demonstrated"]
              if resolves(i["property"], "facet")}
    if reading(_assessment(facets)) != tc["reading"]:
        errors.append("reading_mismatch")
    return errors


def _disposition_errors(item: dict) -> list[str]:
    dispositions = item["matrix_dispositions"]
    listed = [d["organization"] for d in dispositions]
    if sorted(listed) != sorted(f"matrix:organization:{o}" for o in vocabulary("matrix", "organization")):
        return ["matrix_disposition_mismatch"]
    cards = {c["id"]: c for c in item["archetypes"]}
    uncovered = {r for case in item["uncovered_cases"] for r in case["refs"]}
    for disposition in dispositions:
        anchor = cards.get(disposition["anchor"]) if disposition["anchor"] else None
        linked = anchor is not None and disposition["organization"] in _card_refs(anchor)
        if (disposition["anchor"] is not None and not linked) or (
            disposition["disposition"] == "nao_coberto" and disposition["organization"] not in uncovered
        ):
            return ["matrix_disposition_mismatch"]
    return []


def _instance_errors(item: dict) -> list[str]:
    linked = [i["matrix_organization"] for c in item["archetypes"]
              for i in c["illustrative_instances"] if i["matrix_organization"] is not None]
    return ["shared_instance"] if _duplicates(linked) else []


def _other_refs(item: dict) -> list[object]:
    refs = [r for key in ("non_industry_rationale", "hybrid_cases", "uncovered_cases")
            for case in item[key] for r in case["refs"]]
    return refs + [c["suggested_quadrant"] for c in item["candidates"]]


def _global_ids(item: dict) -> list[str]:
    ids = [c["id"] for c in item["archetypes"]]
    ids += [i["id"] for c in item["archetypes"] for i in c["illustrative_instances"]]
    ids += [i["id"] for key in ("demonstrated", "desired") for i in item["trading_company"][key]]
    ids += [r["id"] for key in ("candidates", "non_industry_rationale", "hybrid_cases",
                                "uncovered_cases", "criteria", "gaps") for r in item[key]]
    return ids


def validate(item: dict) -> set[str]:
    errors = selection_errors(item["archetypes"])
    for card in item["archetypes"]:
        errors += card_errors(card)
    errors += trading_company_errors(item["trading_company"])
    errors += _disposition_errors(item) + _instance_errors(item)
    if not all(resolves(r) for r in _other_refs(item)):
        errors.append("unresolved_ref")
    if _duplicates(_global_ids(item)):
        errors.append("duplicate_id")
    return set(errors)


# ---------------------------------------------------------------------- mutations


def _step(node: object, key: object) -> object:
    if isinstance(key, str) and key.startswith("#"):
        return next(r for r in node if r["id"] == key[1:])
    return node[key]


def _apply(item: dict, mutation: dict) -> None:
    *parents, last = mutation["path"]
    node = item
    for key in parents:
        node = _step(node, key)
    if mutation["op"] == "append":
        _step(node, last).append(copy.deepcopy(mutation["value"]))
    elif mutation["op"] == "remove":
        node.remove(last[1:] if isinstance(last, str) and last.startswith("=") else _step(node, last))
    else:
        node[last] = copy.deepcopy(mutation["value"])


def materialize(counterexample: dict) -> dict:
    """Apply a counterexample's mutations to a deep copy of the selection."""
    item = copy.deepcopy({k: v for k, v in _selection().items() if k != "counterexamples"})
    for mutation in counterexample["mutations"]:
        _apply(item, mutation)
    return item


# -------------------------------------------------------------------------- tests


def test_selection_validates_without_violation() -> None:
    assert validate(_selection()) == set()


@pytest.mark.parametrize(
    "counterexample", _selection()["counterexamples"],
    ids=[c["id"] for c in _selection()["counterexamples"]],
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["mutations"] and counterexample["description"]
    assert validate(materialize(counterexample)) == {counterexample["violates"]}


def test_mutations_never_touch_the_selection() -> None:
    before = json.dumps(_selection(), sort_keys=True)
    for counterexample in _selection()["counterexamples"]:
        materialize(counterexample)
    assert json.dumps(_selection(), sort_keys=True) == before


def test_every_invariant_is_enforced_by_a_counterexample_and_a_criterion() -> None:
    codes = [i["code"] for i in _selection()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _selection()["counterexamples"]} == set(codes)
    enforced = [c for crit in _selection()["criteria"] for c in crit["enforced_by"]]
    assert sorted(enforced + _selection()["integrity_invariants"]) == sorted(codes)
    assert set(_selection()["reserved_fields"].values()) <= set(codes)


def test_criteria_are_the_five_the_issue_requires() -> None:
    assert [c["key"] for c in _selection()["criteria"]] == [
        "semantic_distinction", "property_coverage", "external_evidence",
        "sose_domain_mapping", "falsifiability",
    ]


def test_every_quadrant_is_covered_exactly_once() -> None:
    quadrants = [_term(c["quadrant"]) for c in _selection()["archetypes"]]
    assert sorted(quadrants) == sorted(a["id"] for a in _operating()["archetypes"])


def test_every_archetype_property_resolves_to_a_metamodel_term() -> None:
    for card in _selection()["archetypes"]:
        for prop in card["defining_properties"]:
            assert resolves(prop["facet"], "facet"), prop["id"]
            assert all(resolves(o, "observable") for o in prop["observables"]), prop["id"]
        for ref in card["characteristic_structure"] + card["decision_rights_illustration"]:
            assert resolves(ref) and ref.split(":")[0] in ("787", "789"), ref


def test_every_cited_domain_exists_in_the_matrix_and_the_catalog() -> None:
    catalog = set(builtin_catalog().names(kind="domain"))
    cited = {d for c in _selection()["archetypes"] for d in c["sose_domains"]}
    assert cited
    for ref in cited:
        assert resolves(ref, "domain") and _term(ref) in catalog, ref


def test_the_same_domain_core_appears_in_every_quadrant() -> None:
    cores = [set(c["sose_domains"]) for c in _selection()["archetypes"]]
    assert set.intersection(*cores) >= {"matrix:domain:order_to_cash",
                                       "matrix:domain:warehouse_fulfillment"}


def test_trading_company_demonstrations_cite_the_matrix_flow_tests() -> None:
    tc = _selection()["trading_company"]
    tests = {e.split("::")[0] for i in tc["demonstrated"] for e in i["evidence"]
             if e.startswith("tests/")}
    flows = {f["id"]: f for f in _models()["matrix"]["composed_flows"]}
    cited_by_matrix = {p for f in flows.values() for p in f["test_paths"]}
    assert tests and tests <= cited_by_matrix
    assert {i["property"] for i in tc["demonstrated"]}.isdisjoint(
        i["property"] for i in tc["desired"]
    )
    assert tc["reading"] == "undetermined" and tc["verdict"] == "candidato_parcial"


def test_pins_match_the_pinned_models() -> None:
    pins = _selection()["pins"]
    assert pins["structure_model"]["version"] == _models()["787"]["model_version"]
    assert pins["operating_model"]["version"] == _models()["788"]["model_version"]
    assert pins["decision_rights_model"]["version"] == _models()["789"]["model_version"]
    crosswalk = _load(pins["crosswalk"]["path"])
    assert pins["crosswalk"]["version"] == crosswalk["crosswalk_version"]
    assert pins["domain_matrix"]["version"] == str(_models()["matrix"]["schema_version"])


def test_selection_is_a_non_executable_reference() -> None:
    governance = _selection()["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert governance["executable"] is False
    assert _selection()["traceability"]["issue"] == 790
