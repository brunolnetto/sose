"""Make the #791-#794 archetype reference models checkable.

docs/architecture/organization-archetype-models.v1.json holds one non-executable
reference model per MIT CISR quadrant (Unification #791, Coordination #792,
Replication #793, Diversification #794). This module holds its validator:

- the structure, operating-model assessment, autonomy records, component domains and
  decision rights of each model validate under the #787, #788 and #789 validators;
- every reference `<model>:<group>:<id>` resolves (the #790 grammar plus `790:` for
  the anchor selection and `local:` for the model's own records);
- each model matches its #790 anchor card: same quadrant, the #788 reader derives
  that quadrant from the model's assessment, and every defining facet of the card is
  observed in the card's pole;
- every cited SOSE domain exists in the matrix and in the executable catalog, and each
  capability is owned by a node bound to a component of that domain;
- `demonstrated` cites `path::symbol` evidence that exists, including a test, with an
  explicit scope; `modeled` and `desired` cite none, and `desired` names its blocker;
- unit-to-unit failure propagation follows the integration pole, and the blast radius of
  every failure scenario is the one derived from the declared dependencies;
- the Trading Company is never promoted beyond what #790 demonstrated.

The models must validate with no violation, and every counterexample must produce exactly
the one violation code it declares.
"""
from __future__ import annotations

import copy
import json
from functools import cache
from pathlib import Path

import pytest

from sose.examples.catalog import builtin_catalog
from tests.unit.sose.examples.test_organization_anchor_archetypes import (
    _apply,
    evidence_resolves,
)
from tests.unit.sose.examples.test_organization_anchor_archetypes import (
    _selection as _anchors,
)
from tests.unit.sose.examples.test_organization_anchor_archetypes import (
    resolves as resolves_anchor_grammar,
)
from tests.unit.sose.examples.test_organization_decision_rights_model import (
    validate as validate_decision_rights,
)
from tests.unit.sose.examples.test_organization_operating_model import _model as _operating
from tests.unit.sose.examples.test_organization_operating_model import reading
from tests.unit.sose.examples.test_organization_operating_model import (
    validate as validate_operating_model,
)

ROOT = Path(__file__).resolve().parents[4]
MODELS_JSON = ROOT / "docs/architecture/organization-archetype-models.v1.json"
ISSUE_QUADRANT = {791: "unification", 792: "coordination", 793: "replication",
                  794: "diversification"}
# What each issue's acceptance list requires; the JSON `requires` must repeat it.
ISSUE_REQUIRES = {
    791: {"decision_categories": ["uniform", "delegated"],
          "scenario_kinds": ["master_data_divergence", "policy_conflict", "shared_service_outage"],
          "contract_topics": [], "neighbours": ["coordination", "replication"],
          "real_autonomy": False, "non_integration": False, "incompatibility": False},
    792: {"decision_categories": ["local", "coordinated"], "scenario_kinds": ["integration_break"],
          "contract_topics": ["interoperability"], "neighbours": ["unification", "diversification"],
          "real_autonomy": True, "non_integration": False, "incompatibility": True},
    793: {"decision_categories": ["uniform", "local"], "scenario_kinds": ["unit_degradation"],
          "contract_topics": ["brand", "training", "compliance", "reporting"],
          "neighbours": ["unification", "diversification"],
          "real_autonomy": False, "non_integration": False, "incompatibility": False},
    794: {"decision_categories": ["group", "subsidiary"],
          "scenario_kinds": ["subsidiary_restructuring"], "contract_topics": ["selective_sharing"],
          "neighbours": ["coordination"],
          "real_autonomy": False, "non_integration": True, "incompatibility": False},
}
CATEGORY_MODES = {"uniform": {"central"}, "group": {"central"}, "delegated": {"delegated"},
                  "local": {"local"}, "subsidiary": {"local"}, "coordinated": {"joint", "central"}}
STATUSES = ("demonstrated", "modeled", "desired")
ASSESSED = ("integration", "standardization")
LOCAL_GROUPS = {
    "node": ("structure", "nodes"), "relation": ("structure", "relations"),
    "binding": ("structure", "bindings"), "assessment": ("operating_model", "assessments"),
    "autonomy": ("operating_model", "autonomy"), "allocation": (None, "allocations"),
    "rule": (None, "rules"), "policy": (None, "policies"), "provider": (None, "providers"),
}
MODEL_COLLECTIONS = ("profile", "boundaries", "dependencies", "capabilities", "decisions",
                     "contracts", "non_integration", "failure_scenarios", "distinctions")
OWN_GROUPS = {"dependency": "dependencies", "capability": "capabilities",
              "contract": "contracts", "scenario": "failure_scenarios"}
FACET_OF_DEPENDENCY = {"shared_record": "shared_data", "end_to_end_flow": "end_to_end_flow"}


@cache
def _document() -> dict:
    return json.loads(MODELS_JSON.read_text(encoding="utf-8"))


@cache
def _matrix() -> dict:
    return json.loads((ROOT / _document()["pins"]["domain_matrix"]["path"]).read_text("utf-8"))


def _term(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


# ------------------------------------------------------------------ references


@cache
def _anchor_vocabulary() -> dict[str, frozenset[str]]:
    selection = _anchors()
    cards = selection["archetypes"]
    tc = selection["trading_company"]
    return {
        "anchor": frozenset(c["id"] for c in cards),
        "property": frozenset(p["id"] for c in cards for p in c["defining_properties"]),
        "boundary": frozenset(b["id"] for c in cards for b in c["exclusion_boundaries"]),
        "falsifier": frozenset(f["id"] for c in cards for f in c["falsifiers"]),
        "trading_demonstrated": frozenset(i["id"] for i in tc["demonstrated"]),
        "trading_desired": frozenset(i["id"] for i in tc["desired"]),
        "hybrid": frozenset(i["id"] for i in selection["hybrid_cases"]),
        "uncovered": frozenset(i["id"] for i in selection["uncovered_cases"]),
    }


def _local_ids(model: dict, group: str) -> set[str]:
    if group in OWN_GROUPS:
        return {r["id"] for r in model[OWN_GROUPS[group]]}
    if group not in LOCAL_GROUPS:
        return set()
    section, key = LOCAL_GROUPS[group]
    reference = model["reference"]
    records = reference[key] if section is None else reference[section][key]
    return {r["id"] for r in records}


def resolves(ref: object, model: dict, group: str | None = None) -> bool:
    if not isinstance(ref, str) or ref.count(":") != 2:
        return False
    source, kind, term = ref.split(":")
    if group is not None and kind != group:
        return False
    if source == "local":
        return term in _local_ids(model, kind)
    if source == "790":
        return kind in _document()["ref_grammar"]["790"] and term in _anchor_vocabulary().get(
            kind, frozenset())
    return resolves_anchor_grammar(ref)


def _nodes(model: dict) -> dict[str, dict]:
    return {n["id"]: n for n in model["reference"]["structure"]["nodes"]}


def _record(model: dict, ref: str) -> dict | None:
    if not resolves(ref, model):
        return None
    _, kind, term = ref.split(":")
    if kind in OWN_GROUPS:
        records = model[OWN_GROUPS[kind]]
    else:
        section, key = LOCAL_GROUPS[kind]
        reference = model["reference"]
        records = reference[key] if section is None else reference[section][key]
    return next(r for r in records if r["id"] == term)


def _node_fields(model: dict) -> list[object]:
    values: list[object] = []
    values += [n for b in model["boundaries"] for n in b["nodes"]]
    values += [n for d in model["dependencies"] for n in (d["dependent"], d["provider"])]
    values += [c["owner"] for c in model["capabilities"]]
    values += [p for c in model["contracts"] for p in c["parties"]]
    values += [u for n in model["non_integration"] for u in n["units"]]
    for scenario in model["failure_scenarios"]:
        values += [scenario["origin"], *scenario["blast_radius"]]
        values += scenario.get("removed", []) + scenario.get("unaffected", [])
    return values


def _refs(model: dict) -> list[object]:
    refs: list[object] = [model["anchor"], model["quadrant"]]
    refs += [r for p in model["profile"] for r in p["refs"]]
    refs += [d["basis"] for d in model["dependencies"]]
    refs += [c["decision"] for c in model["capabilities"] if c["decision"] is not None]
    refs += [r for c in model["capabilities"] for r in c["anchor_refs"]]
    refs += [d["allocation"] for d in model["decisions"]]
    refs += [c["basis"] for c in model["contracts"]]
    for scenario in model["failure_scenarios"]:
        refs += scenario["mechanisms"] + scenario["anchor_refs"]
        refs += scenario.get("changed_records", [])
    refs += [r for d in model["distinctions"] for r in (d["versus"], d["facet"])]
    case = model["candidate_case"]["matrix_organization"]
    return refs + ([case] if case is not None else [])


def _reference_errors(model: dict) -> list[str]:
    nodes = _nodes(model)
    ok = all(resolves(r, model) for r in _refs(model)) and all(
        n in nodes for n in _node_fields(model))
    return [] if ok else ["unresolved_ref"]


# ------------------------------------------------------------- anchor and models


def _card(model: dict) -> dict | None:
    anchor = model["anchor"]
    if not resolves(anchor, model, "anchor"):
        return None
    return next(c for c in _anchors()["archetypes"] if c["id"] == _term(anchor))


def _primary(model: dict) -> dict | None:
    assessments = model["reference"]["operating_model"]["assessments"]
    return next((a for a in assessments if a["id"] == model["primary_assessment"]), None)


def _pole_of(dimension: str, level: str) -> str:
    return next(p for p, levels in _operating()["poles"][dimension].items() if level in levels)


def _facet_dimension(facet: str) -> str:
    return next(f["dimension"] for f in _operating()["facets"] if f["id"] == facet)


def _quadrant_poles(quadrant_ref: str) -> dict[str, str]:
    archetype = next(a for a in _operating()["archetypes"] if a["id"] == _term(quadrant_ref))
    return {d: archetype[d] for d in ASSESSED}


def _anchor_errors(model: dict) -> list[str]:
    card = _card(model)
    if card is None:
        return []
    expected = f"788:archetype:{ISSUE_QUADRANT.get(model['issue'])}"
    if card["quadrant"] != model["quadrant"] or model["quadrant"] != expected:
        return ["anchor_mismatch"]
    primary = _primary(model)
    if primary is None:
        return ["anchor_pole_mismatch"]
    errors = [] if reading(primary) == _term(model["quadrant"]) else ["anchor_pole_mismatch"]
    for prop in card["defining_properties"]:
        facet = _term(prop["facet"])
        value = primary[_facet_dimension(facet)].get(facet)
        if value is None or _pole_of(_facet_dimension(facet), value["level"]) != prop["pole"]:
            errors.append("anchor_pole_mismatch")
    return errors


def _model_errors(model: dict) -> list[str]:
    reference = model["reference"]
    structure = reference["structure"]
    operating = {"structure": structure, **reference["operating_model"]}
    item = {"structure": structure, "operating_model": reference["operating_model"],
            **{k: reference[k] for k in ("allocations", "rules", "policies", "providers")}}
    invalid = validate_decision_rights(item) or validate_operating_model(operating)
    return ["invalid_reference_model"] if invalid else []


# ---------------------------------------------------------- domains and evidence


def _domain_errors(model: dict) -> list[str]:
    catalog = set(builtin_catalog().names(kind="domain"))
    reference = model["reference"]
    bound = [d["domain"] for d in reference["operating_model"]["component_domains"]]
    cited = [_term(c["domain"]) for c in model["capabilities"]]
    ok = all(d in catalog and resolves(f"matrix:domain:{d}", model) for d in bound + cited) and all(
        resolves(c["domain"], model, "domain") for c in model["capabilities"])
    return [] if ok else ["unknown_domain"]


def _owner_errors(model: dict) -> list[str]:
    reference = model["reference"]
    node_of = {b["id"]: b["node"] for b in reference["structure"]["bindings"]}
    owned = {(node_of.get(d["binding"]), d["domain"])
             for d in reference["operating_model"]["component_domains"]}
    ok = all((c["owner"], _term(c["domain"])) in owned for c in model["capabilities"]
             if resolves(c["domain"], model, "domain"))
    return [] if ok else ["capability_owner_mismatch"]


def _status_errors(row: dict) -> list[str]:
    status = row["status"]
    if status not in STATUSES:
        return ["evidence_status_mismatch"]
    evidence, blocked = row.get("evidence"), row.get("blocked_by")
    if status == "demonstrated":
        errors = [] if row["scope"].strip() and blocked is None else ["evidence_status_mismatch"]
        if not evidence or not all(evidence_resolves(e) for e in evidence):
            errors.append("unresolved_evidence")
        if not any(e.startswith("tests/") for e in evidence or ()):
            errors.append("demonstrated_without_test")
        return errors
    if evidence is not None or (status == "desired") != (blocked is not None):
        return ["evidence_status_mismatch"]
    if blocked is not None and not (ROOT / blocked).is_file():
        return ["unresolved_evidence"]
    return []


def _evidence_rows(model: dict) -> list[dict]:
    return model["capabilities"] + model["failure_scenarios"]


@cache
def _trading_files() -> frozenset[str]:
    flows = [f for f in _matrix()["composed_flows"] if f["organization_id"] == "trading_company"]
    return frozenset(p for f in flows for p in [f["implementation_path"], *f["test_paths"]])


def _trading_errors(model: dict) -> list[str]:
    tc = _anchors()["trading_company"]
    scopes = {i["id"]: i["scope"] for i in tc["demonstrated"]}
    errors = []
    case = model["candidate_case"]
    if case["matrix_organization"] == tc["matrix_organization"] and case["status"] != tc["verdict"]:
        errors.append("trading_company_overclaim")
    for row in _evidence_rows(model):
        if row["status"] != "demonstrated":
            continue
        refs = row.get("anchor_refs", [])
        if any(r.startswith("790:trading_desired:") for r in refs):
            errors.append("trading_company_overclaim")
        if any(e.partition("::")[0] in _trading_files() for e in row.get("evidence") or ()):
            matched = [scopes.get(_term(r)) for r in refs if r.startswith("790:trading_demonstrated:")]
            if not matched or any(s != row["scope"] for s in matched):
                errors.append("trading_company_overclaim")
    return errors


# ---------------------------------------------------- dependencies and failures


def blast_radius(model: dict, origin: str) -> set[str]:
    """Nodes that lose an input when `origin` fails: dependents, transitively."""
    dependents: dict[str, set[str]] = {}
    for d in model["dependencies"]:
        dependents.setdefault(d["provider"], set()).add(d["dependent"])
    seen: set[str] = set()
    frontier = [origin]
    while frontier:
        for nxt in dependents.get(frontier.pop(), set()) - seen - {origin}:
            seen.add(nxt)
            frontier.append(nxt)
    return seen


def _dependency_errors(model: dict) -> list[str]:
    primary = _primary(model) or {"units": [], "integration": {}}
    errors = []
    for d in model["dependencies"]:
        basis = _record(model, d["basis"])
        if basis is None:
            continue
        kind = d["kind"]
        if kind == "shared_service":
            ok = (basis.get("type") == "shared_service_provision"
                  and (basis["source"], basis["target"]) == (d["provider"], d["dependent"]))
        elif kind == "joint_decision":
            parties = set(basis.get("holders", [])) | set(basis.get("affected", []))
            ok = basis.get("mode") == "joint" and {d["dependent"], d["provider"]} <= parties
        elif kind in FACET_OF_DEPENDENCY:
            value = primary["integration"].get(FACET_OF_DEPENDENCY[kind])
            ok = (basis is primary and d["dependent"] in primary["units"] and value is not None
                  and _pole_of("integration", value["level"]) == "high")
        else:
            ok = False
        if not ok:
            errors.append("dependency_basis_mismatch")
    return errors


def _coupling_errors(model: dict) -> list[str]:
    primary = _primary(model)
    if primary is None or not resolves(model["quadrant"], model, "archetype"):
        return []
    units = set(primary["units"])
    coupled = any(blast_radius(model, u) & (units - {u}) for u in units)
    high = _quadrant_poles(model["quadrant"])["integration"] == "high"
    errors = [] if coupled == high else ["coupling_pole_mismatch"]
    for item in model["non_integration"]:
        listed = set(item["units"])
        if any(blast_radius(model, u) & (listed - {u}) for u in listed):
            errors.append("coupling_pole_mismatch")
    return errors


def _references_node(record: dict, nodes: set[str]) -> bool:
    values = [v for v in record.values() if isinstance(v, (str, list))]
    flat = [x for v in values for x in (v if isinstance(v, list) else [v])]
    return bool(nodes & set(flat))


def _restructuring_errors(model: dict, scenario: dict) -> list[str]:
    removed, unaffected = set(scenario["removed"]), set(scenario["unaffected"])
    reference = model["reference"]
    candidates = [("allocation", r) for r in reference["allocations"]]
    candidates += [("rule", r) for r in reference["rules"]]
    candidates += [("policy", r) for r in reference["policies"]]
    candidates += [("provider", r) for r in reference["providers"]]
    candidates += [("contract", r) for r in model["contracts"]]
    candidates += [("dependency", r) for r in model["dependencies"]]
    changed = set()
    for group, record in candidates:
        mentions = {x for v in record.values() for x in (v if isinstance(v, list) else [v])
                    if isinstance(x, str) and x in _nodes(model)}
        if mentions & removed and mentions - removed:
            changed.add(f"local:{group}:{record['id']}")
            held = set(record.get("holders", [])) | {record.get("accountable"), record.get("owner"),
                                                     record.get("by")}
            if held & unaffected:
                return ["restructuring_mismatch"]
    return [] if changed == set(scenario["changed_records"]) else ["restructuring_mismatch"]


def _scenario_errors(model: dict) -> list[str]:
    errors = []
    for scenario in model["failure_scenarios"]:
        if blast_radius(model, scenario["origin"]) != set(scenario["blast_radius"]):
            errors.append("blast_radius_mismatch")
        if "removed" in scenario:
            errors += _restructuring_errors(model, scenario)
    return errors


# ----------------------------------------------------- decisions and contracts


def _decision_errors(model: dict) -> list[str]:
    errors = []
    for d in model["decisions"]:
        allocation = _record(model, d["allocation"])
        if allocation is not None and allocation["mode"] not in CATEGORY_MODES.get(
                d["category"], ()):
            errors.append("decision_mode_mismatch")
    return errors


def _contract_errors(model: dict) -> list[str]:
    errors = []
    for c in model["contracts"]:
        basis = _record(model, c["basis"])
        if basis is None:
            continue
        if "type" in basis:
            allowed = {basis["source"], basis["target"]}
            ok = set(c["parties"]) == allowed
        else:
            allowed = set()
            for key in ("holders", "affected", "executes", "consulted", "informed",
                        "applies_to", "consumers"):
                allowed |= set(basis.get(key, []))
            allowed |= {basis.get("owner"), basis.get("node")}
            ok = set(c["parties"]) <= allowed
        if not ok:
            errors.append("contract_basis_mismatch")
    return errors


def _distinction_errors(model: dict) -> list[str]:
    errors = []
    for d in model["distinctions"]:
        other = next((c for c in _anchors()["archetypes"] if c["id"] == _term(d["versus"])), None)
        if other is None or not resolves(d["facet"], model, "facet"):
            continue
        dimension = _facet_dimension(_term(d["facet"]))
        if dimension not in ASSESSED:
            errors.append("distinction_mismatch")
            continue
        this = _quadrant_poles(model["quadrant"])[dimension]
        that = _quadrant_poles(other["quadrant"])[dimension]
        if (d["this_pole"], d["other_pole"]) != (this, that) or this == that:
            errors.append("distinction_mismatch")
    return errors


def _autonomy_errors(model: dict) -> list[str]:
    if not model["requires"]["real_autonomy"]:
        return []
    primary = _primary(model) or {"units": []}
    reference = model["reference"]
    for unit in primary["units"]:
        self_directed = any(
            a["unit"] == unit and a["level"] == "self_directed" and a["facet"] in (
                "decision", "execution")
            for a in reference["operating_model"]["autonomy"])
        local = any(a["mode"] == "local" and a["holders"] == [unit] and a["policy"] is None
                    for a in reference["allocations"])
        if not (self_directed and local):
            return ["nominal_autonomy"]
    return []


def _acceptance_errors(model: dict) -> list[str]:
    requires = model["requires"]
    expected = ISSUE_REQUIRES.get(model["issue"])
    if expected is None or {**requires, "neighbours": [_term(n).removeprefix("anchor_") for n in requires["neighbours"]]
                            } != expected:
        return ["acceptance_gap"]
    present = (
        set(requires["decision_categories"]) <= {d["category"] for d in model["decisions"]}
        and set(requires["scenario_kinds"]) <= {s["kind"] for s in model["failure_scenarios"]}
        and set(requires["contract_topics"]) <= {c["topic"] for c in model["contracts"]}
        and set(requires["neighbours"]) <= {d["versus"] for d in model["distinctions"]}
        and (not requires["non_integration"] or bool(model["non_integration"]))
        and (not requires["incompatibility"] or any(c["incompatibility"] for c in model["contracts"]))
    )
    return [] if present else ["acceptance_gap"]


def _boundary_errors(model: dict) -> list[str]:
    listed = [n for b in model["boundaries"] for n in b["nodes"]]
    return ["boundary_overlap"] if len(listed) != len(set(listed)) else []


def _sector_errors(model: dict) -> list[str]:
    reserved = set(model) & set(_document()["reserved_fields"])
    unconditional = not model["candidate_case"]["condition"].strip()
    return ["sector_as_definition"] if reserved or unconditional else []


def _duplicates(values: list[str]) -> bool:
    return len(values) != len(set(values))


def model_errors(model: dict) -> list[str]:
    if _duplicates([r["id"] for key in MODEL_COLLECTIONS for r in model[key]]):
        return ["duplicate_id"]
    return (
        _reference_errors(model) + _model_errors(model) + _anchor_errors(model)
        + _domain_errors(model) + _owner_errors(model)
        + [e for row in _evidence_rows(model) for e in _status_errors(row)]
        + _trading_errors(model) + _dependency_errors(model) + _coupling_errors(model)
        + _scenario_errors(model) + _decision_errors(model) + _contract_errors(model)
        + _distinction_errors(model) + _autonomy_errors(model) + _acceptance_errors(model)
        + _boundary_errors(model) + _sector_errors(model)
    )


def validate(item: dict) -> set[str]:
    errors: list[str] = []
    if _duplicates([m["id"] for m in item["models"]]) or sorted(
            m["issue"] for m in item["models"]) != sorted(ISSUE_QUADRANT):
        errors.append("duplicate_id")
    for model in item["models"]:
        errors += model_errors(model)
    return set(errors)


def materialize(counterexample: dict) -> dict:
    """Apply a counterexample's mutations to a deep copy of the models."""
    item = copy.deepcopy({k: v for k, v in _document().items() if k != "counterexamples"})
    for mutation in counterexample["mutations"]:
        _apply(item, mutation)
    return item


# -------------------------------------------------------------------------- tests


def test_models_validate_without_violation() -> None:
    assert validate(_document()) == set()


@pytest.mark.parametrize(
    "counterexample", _document()["counterexamples"],
    ids=[c["id"] for c in _document()["counterexamples"]],
)
def test_each_counterexample_violates_exactly_its_invariant(counterexample: dict) -> None:
    assert counterexample["mutations"] and counterexample["description"]
    assert validate(materialize(counterexample)) == {counterexample["violates"]}


def test_mutations_never_touch_the_models() -> None:
    before = json.dumps(_document(), sort_keys=True)
    for counterexample in _document()["counterexamples"]:
        materialize(counterexample)
    assert json.dumps(_document(), sort_keys=True) == before


def test_every_invariant_is_enforced_by_a_counterexample() -> None:
    codes = [i["code"] for i in _document()["invariants"]]
    assert len(codes) == len(set(codes))
    assert {c["violates"] for c in _document()["counterexamples"]} == set(codes)
    assert set(_document()["reserved_fields"].values()) <= set(codes)


@pytest.mark.parametrize("issue", sorted(ISSUE_QUADRANT))
def test_one_model_per_issue_on_its_anchor_card(issue: int) -> None:
    model = next(m for m in _document()["models"] if m["issue"] == issue)
    assert model["anchor"] == f"790:anchor:anchor_{ISSUE_QUADRANT[issue]}"
    assert reading(_primary(model)) == ISSUE_QUADRANT[issue]
    assert len(model["profile"]) == 5


def test_each_model_has_a_unit_failure_and_states_every_status_honestly() -> None:
    for model in _document()["models"]:
        statuses = {row["status"] for row in _evidence_rows(model)}
        assert {"demonstrated", "modeled"} <= statuses, model["id"]
        assert model["failure_scenarios"], model["id"]


def test_integration_poles_split_unit_coupling() -> None:
    coupled = {}
    for model in _document()["models"]:
        units = set(_primary(model)["units"])
        coupled[_term(model["quadrant"])] = any(
            blast_radius(model, u) & (units - {u}) for u in units)
    assert coupled == {"unification": True, "coordination": True, "replication": False,
                       "diversification": False}


def test_trading_company_stays_a_partial_candidate() -> None:
    model = next(m for m in _document()["models"] if m["issue"] == 791)
    assert model["candidate_case"]["status"] == _anchors()["trading_company"]["verdict"]
    demonstrated = [c for c in model["capabilities"] if c["status"] == "demonstrated"]
    assert demonstrated and all(c["scope"] == "entre componentes de domínio" for c in demonstrated)


def test_pins_match_the_pinned_documents() -> None:
    pins = _document()["pins"]
    for name, pin in pins.items():
        data = json.loads((ROOT / pin["path"]).read_text(encoding="utf-8"))
        version = next(str(data[k]) for k in ("selection_version", "model_version",
                                               "crosswalk_version", "schema_version") if k in data)
        assert version == pin["version"], name


def test_models_are_non_executable_references() -> None:
    governance = _document()["governance"]
    assert governance["normative_for_sose"] is False
    assert governance["runtime_change_required"] is False
    assert governance["executable"] is False
    assert _document()["traceability"]["issues"] == sorted(ISSUE_QUADRANT)
