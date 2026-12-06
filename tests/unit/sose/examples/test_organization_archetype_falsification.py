"""Make the #795 archetype falsification scenarios checkable.

docs/architecture/organization-archetype-falsification.v1.json holds controlled scenarios
in which the same collection of SOSE domains is configured as each of the four archetypes
and only organizational properties change, plus negative, hybrid and unclassifiable cases.
This module holds the reader and the validator:

- every configuration and case validates under the #787, #788 and #789 validators through
  the #791-#794 validator (`_model_errors`), which also checks dependency bases and the
  anchor alignment; references resolve by the #791-#794 grammar;
- `observe` derives the structural observations of a configuration from its records (the
  #788 reader for poles, the #791-#794 `blast_radius` for coupling, the #789 reach for
  authority); `classify` returns an archetype only when no inconclusive or hybrid
  criterion applies;
- `validate` enforces the control of each scenario and the five minimum falsifiers of #795
  (F1 indistinct_pair, F2 sector_as_definition, F3 sharing_as_control,
  F4 undeclared_integration_mechanism, F5 holding_executes_subsidiary): every
  counterexample produces exactly the one code it declares;
- `expectation_errors` compares the observations, verdicts and discrimination rows declared
  in the JSON before evaluation with what the reader derives; it never feeds them back.
"""
from __future__ import annotations

import copy
import json
from functools import cache
from itertools import combinations
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_anchor_archetypes import _apply, _step
from tests.unit.sose.examples.test_organization_archetype_models import (
    ISSUE_QUADRANT,
    _anchor_errors,
    _coupling_errors,
    _dependency_errors,
    _model_errors,
    _pole_of,
    _primary,
    _record,
    _term,
    blast_radius,
    resolves,
)
from tests.unit.sose.examples.test_organization_decision_rights_model import _Context
from tests.unit.sose.examples.test_organization_operating_model import _model as _operating
from tests.unit.sose.examples.test_organization_operating_model import _parse, reading

ROOT = Path(__file__).resolve().parents[4]
SCENARIOS_JSON = ROOT / "docs/architecture/organization-archetype-falsification.v1.json"
ARCHETYPES = ("unification", "coordination", "replication", "diversification")
ISSUE_OF = {quadrant: issue for issue, quadrant in ISSUE_QUADRANT.items()}
AUTHORITY_TYPES = ("organizational_membership", "control", "legal_ownership", "delegation")
MEMBERSHIP_PAIR = {"organizational_membership": ("over", "holder"),
                   "control": ("holder", "over"), "legal_ownership": ("holder", "over")}
CARRIED_BY_CASES = ("units", "process_scope")


@cache
def _document() -> dict:
    return json.loads(SCENARIOS_JSON.read_text(encoding="utf-8"))


def _duplicates(values: list[str]) -> bool:
    return len(values) != len(set(values))


def _configurations(item: dict) -> list[dict]:
    return [c for s in item["scenarios"] for c in s["configurations"]]


# --------------------------------------------------------------------------- reader


def _units(org: dict) -> set[str]:
    primary = _primary(org)
    return set(primary["units"]) if primary else set()


def _closure(org: dict) -> set[str]:
    """The assessed units and their #789 ancestors (membership and control)."""
    primary = _primary(org)
    context = _Context(org["reference"])
    instant = _parse(primary["valid_from"])
    return _units(org).union(*(context._ancestors(u, instant) for u in _units(org)))


def _pole(assessment: dict, dimension: str) -> str:
    poles = {_pole_of(dimension, v["level"]) for v in assessment[dimension].values()}
    if not poles:
        return "undetermined"
    return poles.pop() if len(poles) == 1 else "mixed"


def _modes(org: dict, decision_class: str, closure: set[str]) -> list[str]:
    return sorted({a["mode"] for a in org["reference"]["allocations"]
                   if a["decision_class"] == decision_class and set(a["affected"]) & closure})


def _shared_execution(org: dict, closure: set[str]) -> list[str]:
    structure = org["reference"]["structure"]
    kinds = {n["id"]: n["kind"] for n in structure["nodes"]}
    outside = {e for a in org["reference"]["allocations"] if set(a["affected"]) & closure
               for e in a["executes"]}
    outside |= {r["source"] for r in structure["relations"]
                if r["type"] == "operational_responsibility" and r["target"] in closure}
    return sorted({kinds[n] for n in outside - closure})


def observe(org: dict) -> dict[str, object]:
    """Derive the structural observations of one configuration (never stored)."""
    primary = _primary(org)
    units, closure = _units(org), _closure(org)
    relations = org["reference"]["structure"]["relations"]
    return {
        "integration_pole": _pole(primary, "integration"),
        "unit_coupling": any(blast_radius(org, u) & (units - {u}) for u in units),
        "integration_mechanisms": sorted({d["kind"] for d in org["dependencies"]
                                          if d["dependent"] in units
                                          and d["kind"] != "shared_service"}),
        "standardization_pole": _pole(primary, "standardization"),
        "standards_authority": _modes(org, "product_process_standards", closure),
        "operational_decision_authority": _modes(org, "capacity_allocation", closure),
        "authority_basis": sorted({r["type"] for r in relations if r["type"] in AUTHORITY_TYPES
                                   and {r["source"], r["target"]} & closure}),
        "shared_execution": _shared_execution(org, closure),
        "contract_scope": sorted({r["contract_type"] for r in relations if r["type"] == "contract"
                                  and {r["source"], r["target"]} <= closure}),
    }


def signature(org: dict) -> tuple:
    observed = observe(org)
    return tuple(json.dumps(observed[o["id"]]) for o in _document()["observations"])


def differing(first: dict, second: dict) -> list[str]:
    a, b = observe(first), observe(second)
    return sorted(o for o in a if a[o] != b[o])


def mechanism_gaps(org: dict) -> list[str]:
    """High-pole integration facets with no declared mechanism linking assessed units."""
    primary = _primary(org)
    if primary is None:
        return []
    units = _units(org)
    gaps = []
    for facet, value in primary["integration"].items():
        if _pole_of("integration", value["level"]) != "high":
            continue
        kinds = set(_document()["integration_mechanisms"][facet])
        deps = [d for d in org["dependencies"] if d["kind"] in kinds and d["dependent"] in units]
        shared = {p: {d["dependent"] for d in deps if d["provider"] == p}
                  for p in {d["provider"] for d in deps}}
        if not any(p in units or len(dependents) >= 2 for p, dependents in shared.items()):
            gaps.append(facet)
    return gaps


def _bound_units(org: dict) -> set[str]:
    structure = org["reference"]["structure"]
    kinds = {n["id"]: n["kind"] for n in structure["nodes"]}
    return {b["node"] for b in structure["bindings"]
            if kinds.get(b["node"]) in _operating()["assessable_kinds"]}


def classify(org: dict) -> tuple[str, str | None]:
    """Verdict and criterion; an archetype only when no criterion applies."""
    assessments = org["reference"]["operating_model"]["assessments"]
    if not assessments:
        return ("inconclusive", "single_unit" if len(_bound_units(org)) < 2 else "no_assessment")
    primary = _primary(org)
    peers = [a for a in assessments if set(a["units"]) == set(primary["units"])
             and a["process_scope"] == primary["process_scope"]]
    if len({reading(a) for a in peers}) > 1:
        return ("hybrid", "view_dependent")
    result = reading(primary)
    if result == "undetermined":
        return ("inconclusive", "undetermined_dimension")
    if result == "hybrid":
        return ("hybrid", "mixed_poles")
    if mechanism_gaps(org):
        return ("inconclusive", "uncorroborated_integration")
    return (result, None)


# ------------------------------------------------------------------------ validator


def _node_refs(org: dict) -> list[str]:
    values = [n for d in org["dependencies"] for n in (d["dependent"], d["provider"])]
    values += [n for c in org["claims"] for n in (c["holder"], c["over"])]
    return values + [u for n in org["non_integration"] for u in n["units"]]


def _reference_errors(org: dict) -> list[str]:
    nodes = {n["id"] for n in org["reference"]["structure"]["nodes"]}
    refs = [d["basis"] for d in org["dependencies"]] + [c["basis"] for c in org["claims"]]
    refs += [org[k] for k in ("archetype", "quadrant", "anchor", "resembles") if org.get(k)]
    refs += org.get("refs", [])
    ok = all(resolves(r, org) for r in refs) and set(_node_refs(org)) <= nodes
    return [] if ok else ["unresolved_ref"]


def _claim_errors(org: dict) -> list[str]:
    kinds = {k["id"]: k["basis"] for k in _document()["claim_kinds"]}
    errors = []
    for c in org["claims"]:
        record = _record(org, c["basis"])
        if record is None:
            continue
        group = c["basis"].split(":")[1]
        basis = record["type"] if group == "relation" else group
        if basis in _document()["sharing_bases"]:
            errors.append("sharing_as_control")
        elif basis not in kinds.get(c["kind"], ()):
            errors.append("claim_basis_mismatch")
        elif basis == "allocation":
            if c["holder"] not in record["holders"] or c["over"] not in record["affected"]:
                errors.append("claim_basis_mismatch")
        elif (record["source"], record["target"]) != tuple(
                c[k] for k in MEMBERSHIP_PAIR[basis]):
            errors.append("claim_basis_mismatch")
    return errors


def _holding_errors(org: dict) -> list[str]:
    reference = org["reference"]
    context = _Context(reference)
    nodes = [n["id"] for n in reference["structure"]["nodes"]]
    relations = reference["structure"]["relations"]
    for control in (r for r in relations if r["type"] == "control"):
        holder, entity = control["source"], control["target"]
        instant = _parse(control["valid_from"])
        under = {n for n in nodes if entity in context._ancestors(n, instant)} | {entity}
        executes = any(holder in a["executes"] and holder not in a["affected"]
                       and set(a["affected"]) & under for a in reference["allocations"])
        runs = any(r["type"] == "operational_responsibility" and r["source"] == holder
                   and r["target"] in under for r in relations)
        provides = any(d["provider"] == holder and d["dependent"] in under
                       and d["kind"] in ("shared_record", "end_to_end_flow")
                       for d in org["dependencies"])
        if executes or runs or provides:
            return ["holding_executes_subsidiary"]
    return []


def _sector_errors(record: dict) -> list[str]:
    return [_document()["reserved_fields"][k] for k in record if k in _document()["reserved_fields"]]


def org_errors(org: dict, *, configuration: bool) -> list[str]:
    own = [r["id"] for key in ("dependencies", "claims", "non_integration") for r in org[key]]
    if _duplicates(own):
        return ["duplicate_id"]
    errors = (_model_errors(org) + _reference_errors(org) + _dependency_errors(org)
              + _claim_errors(org) + _holding_errors(org) + _sector_errors(org))
    if configuration and mechanism_gaps(org):
        errors.append("undeclared_integration_mechanism")
    return errors


def _constants(config: dict) -> str:
    reference = config["reference"]
    primary = _primary(config) or {}
    units = sorted(primary.get("units", []))
    nodes = [n for n in reference["structure"]["nodes"] if n["id"] in units]
    return json.dumps([nodes, reference["structure"]["bindings"],
                       reference["operating_model"]["component_domains"], units,
                       primary.get("process_scope")], sort_keys=True)


def _control_errors(scenario: dict) -> list[str]:
    domains = sorted(_term(d) for d in scenario["domain_collection"])
    expected = {"units": sorted(scenario["units"]), "process_scope": scenario["process_scope"]}
    for config in scenario["configurations"]:
        primary = _primary(config) or {"units": [], "process_scope": None}
        bound = sorted({d["domain"] for d in config["reference"]["operating_model"]
                        ["component_domains"]})
        if bound != domains or {"units": sorted(primary["units"]),
                                "process_scope": primary["process_scope"]} != expected:
            return ["uncontrolled_variation"]
    if len({_constants(c) for c in scenario["configurations"]}) != 1:
        return ["uncontrolled_variation"]
    return []


def _indistinct_errors(scenario: dict) -> list[str]:
    """F1: the four archetypes are present and pairwise structurally distinct."""
    configs = scenario["configurations"]
    if sorted(_term(c["archetype"]) for c in configs) != sorted(ARCHETYPES):
        return ["indistinct_pair"]
    if any(signature(a) == signature(b) for a, b in combinations(configs, 2)):
        return ["indistinct_pair"]
    return []


def validate(item: dict) -> set[str]:
    errors: list[str] = []
    ids = [s["id"] for s in item["scenarios"]] + [c["id"] for c in _configurations(item)]
    ids += [c["id"] for c in item["cases"]] + [r["id"] for r in item["discrimination_matrix"]]
    ids += [f["id"] for f in item["falsifiers"]] + [c["code"] for c in item["criteria"]]
    if _duplicates(ids):
        errors.append("duplicate_id")
    for scenario in item["scenarios"]:
        errors += _sector_errors(scenario) + _control_errors(scenario)
        errors += _indistinct_errors(scenario)
        for config in scenario["configurations"]:
            errors += org_errors(config, configuration=True)
    for case in item["cases"]:
        errors += org_errors(case, configuration=False)
    refs = [r for c in item["criteria"] for r in c["refs"]]
    refs += [r for p in item["varied_properties"] for r in p["refs"]]
    refs += [r for row in item["discrimination_matrix"] for r in row["pair"]]
    refs += [d for s in item["scenarios"] for d in s["domain_collection"]]
    if not all(resolves(r, {}) for r in refs):
        errors.append("unresolved_ref")
    return set(errors)


def _mutate(item: dict, mutation: dict) -> None:
    if mutation["op"] != "copy":
        _apply(item, mutation)
        return
    source = item
    for key in mutation["from"]:
        source = _step(source, key)
    _apply(item, {"op": "set", "path": mutation["path"], "value": source})


def materialize(counterexample: dict) -> dict:
    """Apply a counterexample's mutations to a deep copy of the scenarios."""
    item = copy.deepcopy({k: v for k, v in _document().items() if k != "counterexamples"})
    for mutation in counterexample["mutations"]:
        _mutate(item, mutation)
    return item


# ---------------------------------------------------------------------- expectations


def _configuration_expectation_errors(config: dict) -> list[str]:
    errors = []
    expected = config["expected"]
    archetype = _term(config["archetype"])
    if observe(config) != expected["observations"]:
        errors.append(f"{config['id']}: observations")
    if classify(config) != (expected["verdict"], expected["criterion"]) or (
            expected["verdict"] != archetype):
        errors.append(f"{config['id']}: verdict")
    if _anchor_errors({**config, "issue": ISSUE_OF[archetype]}) or _coupling_errors(config):
        errors.append(f"{config['id']}: anchor")
    return errors


def expectation_errors(item: dict) -> list[str]:
    """Declared expectations that the reader does not confirm (empty when all hold)."""
    errors = []
    for scenario in item["scenarios"]:
        by_archetype = {_term(c["archetype"]): c for c in scenario["configurations"]}
        for config in scenario["configurations"]:
            errors += _configuration_expectation_errors(config)
        for row in item["discrimination_matrix"]:
            first, second = (by_archetype[_term(a)] for a in row["pair"])
            if differing(first, second) != sorted(row["differs_in"]):
                errors.append(f"{scenario['id']}: {row['id']}")
    for case in item["cases"]:
        verdict = classify(case)
        if verdict != (case["expected"]["verdict"], case["expected"]["criterion"]):
            errors.append(f"{case['id']}: verdict")
        if case["resembles"] and verdict[0] == _term(case["resembles"]):
            errors.append(f"{case['id']}: resembles")
    return errors


# ----------------------------------------------------------------------------- tests


def test_scenarios_validate_without_violation() -> None:
    assert validate(_document()) == set()


@pytest.mark.parametrize(
    "counterexample", _document()["counterexamples"],
    ids=[c["id"] for c in _document()["counterexamples"]],
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["mutations"] and counterexample["description"]
    assert validate(materialize(counterexample)) == {counterexample["violates"]}


def test_mutations_never_touch_the_scenarios() -> None:
    before = json.dumps(_document(), sort_keys=True)
    for counterexample in _document()["counterexamples"]:
        materialize(counterexample)
    assert json.dumps(_document(), sort_keys=True) == before


def test_every_invariant_and_falsifier_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _document()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _document()["counterexamples"]} == set(codes)
    falsifiers = _document()["falsifiers"]
    assert [f["id"] for f in falsifiers] == ["F1", "F2", "F3", "F4", "F5"]
    assert {f["code"] for f in falsifiers} <= set(codes)
    assert set(_document()["reserved_fields"].values()) <= set(codes)


def test_declared_expectations_hold() -> None:
    assert expectation_errors(_document()) == []


def test_a_wrong_prediction_is_detected() -> None:
    item = copy.deepcopy(_document())
    config = item["scenarios"][0]["configurations"][2]
    config["expected"]["observations"]["unit_coupling"] = True
    unification, coordination = item["scenarios"][1]["configurations"][:2]
    unification["expected"]["verdict"] = "hybrid"
    coordination["anchor"] = "790:anchor:anchor_unification"
    item["discrimination_matrix"][0]["differs_in"].remove("shared_execution")
    first, second = item["cases"][:2]
    first["expected"]["verdict"] = "unification"
    second["resembles"] = "788:archetype:replication"
    assert expectation_errors(item) == [
        f"{config['id']}: observations", "s1_pedidos: DM1", f"{unification['id']}: verdict",
        f"{coordination['id']}: anchor", "s2_manufatura: DM1", f"{first['id']}: verdict",
        f"{second['id']}: resembles"]


def test_expectations_cover_every_observation_and_are_not_read_by_the_reader() -> None:
    ids = [o["id"] for o in _document()["observations"]]
    assert {o["group"] for o in _document()["observations"]} == set(
        _document()["observation_groups"])
    for config in _configurations(_document()):
        assert list(config["expected"]["observations"]) == ids, config["id"]
        stripped = {k: v for k, v in config.items() if k != "expected"}
        assert observe(stripped) == config["expected"]["observations"]
        assert classify(stripped)[0] == _term(config["archetype"])


def test_scenarios_vary_only_organizational_properties() -> None:
    for scenario in _document()["scenarios"]:
        assert len(scenario["configurations"]) == len(ARCHETYPES)
        assert len({_constants(c) for c in scenario["configurations"]}) == 1
        for config in scenario["configurations"]:
            assert set(config) - {"id", "summary", "expected"} == {
                "archetype", "quadrant", "anchor", "reference", "primary_assessment",
                "dependencies", "claims", "non_integration"}
            assert config["quadrant"] == config["archetype"]
    varied = {p["id"] for p in _document()["varied_properties"]}
    assert varied == {"integration", "standardization", "autonomy", "decision_rights",
                      "ownership", "contract_scope"}


def test_discrimination_matrix_covers_the_six_pairs() -> None:
    pairs = [tuple(_term(a) for a in row["pair"]) for row in _document()["discrimination_matrix"]]
    assert sorted(map(sorted, pairs)) == sorted(map(sorted, combinations(ARCHETYPES, 2)))
    assert all(row["differs_in"] for row in _document()["discrimination_matrix"])


def test_pole_differences_show_in_the_structure_not_only_in_the_assessment() -> None:
    poles = {a["id"]: a for a in _operating()["archetypes"]}
    for row in _document()["discrimination_matrix"]:
        first, second = (poles[_term(a)] for a in row["pair"])
        dims = [d for d in ("integration", "standardization") if first[d] != second[d]]
        assert row["poles_differ"] == ("both" if len(dims) == 2 else dims[0])
        structural = set(row["differs_in"]) - {"integration_pole", "standardization_pole"}
        if "integration" in dims:
            assert {"unit_coupling", "integration_mechanisms"} <= structural, row["id"]
        if "standardization" in dims:
            assert "standards_authority" in structural, row["id"]


# ----------------------------------------------------------- minimum falsifiers (#795)


def test_f1_archetype_pairs_differ_in_structure_beyond_the_label() -> None:
    poles = {"integration_pole", "standardization_pole"}
    for scenario in _document()["scenarios"]:
        for first, second in combinations(scenario["configurations"], 2):
            assert signature(first) != signature(second), (first["id"], second["id"])
            # Never only the assessed poles: records of authority, mechanism or execution differ.
            assert set(differing(first, second)) - poles, (first["id"], second["id"])
    collapsed = materialize(next(c for c in _document()["counterexamples"]
                                 if c["id"] == "cx_f1_same_structure"))
    scenario = collapsed["scenarios"][0]
    assert _indistinct_errors(scenario) == ["indistinct_pair"]


def test_f2_classification_ignores_sector_and_domain_list() -> None:
    readings = [{classify(c)[0] for c in s["configurations"]} for s in _document()["scenarios"]]
    assert readings == [set(ARCHETYPES)] * len(_document()["scenarios"])
    collections = [set(s["domain_collection"]) for s in _document()["scenarios"]]
    assert not set.intersection(*collections)
    by_archetype: dict[str, set[tuple]] = {}
    for config in _configurations(_document()):
        by_archetype.setdefault(_term(config["archetype"]), set()).add(signature(config))
        swapped = copy.deepcopy(config)
        for record in swapped["reference"]["operating_model"]["component_domains"]:
            record["domain"] = "insurance"
        assert not org_errors(swapped, configuration=True)
        assert (observe(swapped), classify(swapped)) == (observe(config), classify(config))
    assert all(len(signatures) == 1 for signatures in by_archetype.values())
    domain_only = next(c for c in _document()["cases"] if c["id"] == "x2_domain_list_only")
    assert classify(domain_only) == ("inconclusive", "no_assessment")
    assert mechanism_gaps(domain_only) == []


def _with_sharing(org: dict) -> dict:
    shared = copy.deepcopy(org)
    relations = shared["reference"]["structure"]["relations"]
    nodes = [n["id"] for n in shared["reference"]["structure"]["nodes"]]
    relations += [{"id": f"ix_extra_{a}_{b}", "type": "information_exchange", "source": a,
                   "target": b, "valid_from": "2024-01-01", "valid_to": None,
                   "authority_source": None} for a in nodes for b in nodes if a != b]
    return shared


def test_f3_sharing_messages_or_data_never_grants_control_or_ownership() -> None:
    for org in _configurations(_document()) + _document()["cases"]:
        if _primary(org) is None:
            continue
        shared = _with_sharing(org)
        assert not org_errors(shared, configuration=org in _configurations(_document()))
        assert (observe(shared), classify(shared)) == (observe(org), classify(org)), org["id"]
    replication = _document()["scenarios"][0]["configurations"][2]
    coupled = copy.deepcopy(replication)
    first, second = sorted(_units(coupled))
    coupled["dependencies"].append({"id": "d_extra", "dependent": second, "provider": first,
                                    "kind": "shared_record",
                                    "basis": f"local:assessment:{_primary(coupled)['id']}",
                                    "statement": "dado compartilhado"})
    authority = ("standards_authority", "operational_decision_authority", "authority_basis")
    assert [observe(coupled)[k] for k in authority] == [observe(replication)[k] for k in authority]
    assert _claim_errors(coupled) == []


def test_f4_replicated_process_never_implies_integration() -> None:
    for config in _configurations(_document()):
        assert mechanism_gaps(config) == [], config["id"]
        if _term(config["archetype"]) == "replication":
            observed = observe(config)
            assert observed["standardization_pole"] == "high"
            assert (observed["unit_coupling"], observed["integration_mechanisms"]) == (False, [])
    case = next(c for c in _document()["cases"] if c["id"] == "x4_integration_without_mechanism")
    assert reading(_primary(case)) == "unification"
    assert classify(case) == ("inconclusive", "uncorroborated_integration")


def test_f5_holding_decides_but_does_not_execute_subsidiary_processes() -> None:
    holdings = 0
    for org in _configurations(_document()) + _document()["cases"]:
        relations = org["reference"]["structure"]["relations"]
        holders = {r["source"] for r in relations if r["type"] == "control"}
        holdings += bool(holders)
        assert _holding_errors(org) == [], org["id"]
        for allocation in org["reference"]["allocations"]:
            assert not holders & set(allocation["executes"]), (org["id"], allocation["id"])
        assert not any(r["type"] == "operational_responsibility" and r["source"] in holders
                       for r in relations)
    assert holdings == len(_document()["scenarios"]) + 1


# --------------------------------------------------- cases and inconclusive criteria


def test_cases_cover_negative_hybrid_unclassifiable_and_every_criterion() -> None:
    cases = _document()["cases"]
    assert {c["kind"] for c in cases} == {"negative", "hybrid", "unclassifiable"}
    criteria = sorted(_document()["criteria"], key=lambda c: c["order"])
    assert [c["order"] for c in criteria] == list(range(1, len(criteria) + 1))
    assert {c["expected"]["criterion"] for c in cases} - {None} == {c["code"] for c in criteria}
    verdict_of = {c["code"]: c["verdict"] for c in criteria}
    for case in cases:
        verdict, criterion = case["expected"]["verdict"], case["expected"]["criterion"]
        assert (criterion is None) == (verdict in ARCHETYPES), case["id"]
        assert criterion is None or verdict_of[criterion] == verdict, case["id"]
        assert (case["kind"] == "negative") == (case["resembles"] is not None), case["id"]
    assert {v["id"] for v in _document()["verdicts"]} == {"archetype", "hybrid", "inconclusive"}


def test_negative_cases_are_not_read_as_the_archetype_they_resemble() -> None:
    negatives = [c for c in _document()["cases"] if c["kind"] == "negative"]
    assert sorted(_term(c["resembles"]) for c in negatives) == sorted(ARCHETYPES)
    for case in negatives:
        assert classify(case)[0] in ARCHETYPES
        assert classify(case)[0] != _term(case["resembles"])


def test_pins_match_the_pinned_documents() -> None:
    for name, pin in _document()["pins"].items():
        data = json.loads((ROOT / pin["path"]).read_text(encoding="utf-8"))
        version = next(str(data[k]) for k in ("selection_version", "model_version",
                                               "models_version", "schema_version") if k in data)
        assert version == pin["version"], name


def test_scenarios_are_non_executable_and_make_no_benchmark_or_scientific_claim() -> None:
    governance = _document()["governance"]
    for flag in ("normative_for_sose", "runtime_change_required", "executable", "matrix_change",
                 "speed_benchmark", "scientific_claim"):
        assert governance[flag] is False, flag
    traceability = _document()["traceability"]
    assert (traceability["issue"], traceability["parent"], traceability["epic"]) == (795, 782, 779)
    assert set(ISSUE_QUADRANT) <= set(traceability["depends_on"])
