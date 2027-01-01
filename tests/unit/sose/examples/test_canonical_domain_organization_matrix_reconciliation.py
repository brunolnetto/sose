"""Make the #797 reconciliation of the canonical x domain x organization matrix checkable.

The matrix (docs/architecture/canonical-domain-organization-matrix.v1.json) now indexes
the #790-#796 organization reference models. Reconciliation is documentation only: it
never creates an OrganizationDefinition, admission or runtime (#494-#496 keep that
authority) and never turns a hypothesis into executable evidence. Rules checked here:

- pins: every pinned reference document has the version the matrix records;
- separation: the five concurrency canonicals carry no operating-model field and no
  operating-model term is a canonical or a mapped domain;
- authority: the matrix cites the #494-#496 documents and restates none of their contracts;
- classification: each of the ten organizations stays a domain-composition template; its
  verdict and criterion are re-derived by the #795 ordered criteria from the matrix's own
  owner bindings, its #790 disposition and #796 catalog archetype are mirrored, and it is
  reclassified, never replaced (no #795 scenario compares it);
- mappings: the four reference archetypes mirror the catalog, use exactly its
  `uses_domain` relations, and their capabilities, evidence levels, demonstrated scopes,
  audited maturity and Trading Company flow evidence are re-derived from the pinned
  #791-#794 models, the matrix domains and the matrix flows;
- executable evidence: a mapping is executable only with an existing test `path::symbol`
  taken from the model's demonstrated capabilities; any other mapping has no evidence;
- flow scope: the Trading Company flows are boundary/process evidence, never proof of a
  whole organization, in the matrix, the catalog claims and the reference models;
- coverage: domains without archetype, organizations without anchor, unclassified
  organizations and mappings without demonstrated or audited evidence are re-derived.

Every rule has a counterexample that violates it alone (exactly one code).
"""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

from tests.unit.sose.examples.test_organization_anchor_archetypes import evidence_resolves

ROOT = Path(__file__).resolve().parents[4]
MATRIX_JSON = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
MATRIX_MD = ROOT / "docs/architecture/canonical-domain-organization-matrix.md"

CANONICAL_FIELDS = frozenset({"id", "short", "mechanism", "definition_path"})
MATRIX_KEYS = frozenset({
    "schema_version", "matrix_version", "purpose", "governance", "inventory", "canonicals", "domains",
    "workload_domains", "organizations", "integrated_organizations", "composed_flows", "reconciliation",
    "history",
})
TEMPLATE = "domain_composition_template"
COMPOSITION_STATUSES = frozenset({TEMPLATE, "bounded_executable_flows"})
UNBOUND = "unbound_template"
FLOW_SCOPE = {"evidence_scope": "boundary_and_process_execution",
              "organization_evidence": "not_whole_organization"}
WHOLE_ORGANIZATION_SCOPES = frozenset({"organização inteira"})
REPLENISHMENT_TEST = ("tests/integration/sose/composition/test_trading_company_replenishment_path.py"
                      "::test_replenishment_path_keeps_warehouse_management_as_stock_owner")


@cache
def _load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def _matrix() -> dict:
    return json.loads(MATRIX_JSON.read_text(encoding="utf-8"))


def _pinned(matrix: dict, key: str) -> dict:
    return _load(matrix["reconciliation"]["pins"][key]["path"])


def _term(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def _sources(matrix: dict) -> dict:
    """The pinned documents a matrix copy reads; tests may substitute mutated copies."""
    return {key: _pinned(matrix, key) for key in matrix["reconciliation"]["pins"]}


# ------------------------------------------------------------------------ rules


def pin_errors(matrix: dict, _docs: dict) -> list[str]:
    for pin in matrix["reconciliation"]["pins"].values():
        path = ROOT / pin["path"]
        if not path.is_file() or str(_load(pin["path"]).get(pin["version_key"])) != pin["version"]:
            return ["pin_mismatch"]
    return []


def separation_errors(matrix: dict, _docs: dict) -> list[str]:
    canonical_ids = {c["id"] for c in matrix["canonicals"]}
    quadrants = {a["quadrant"] for a in matrix["reconciliation"]["archetype_mappings"]}
    mapped = {r["domain"] for a in matrix["reconciliation"]["archetype_mappings"] for r in a["domains"]}
    closed = all(set(c) == CANONICAL_FIELDS for c in matrix["canonicals"])
    if not closed or canonical_ids & (quadrants | mapped):
        return ["canonical_operating_model_conflation"]
    return []


def authority_errors(matrix: dict, _docs: dict) -> list[str]:
    authority = matrix["governance"]["composition_runtime_authority"]
    if set(matrix) != MATRIX_KEYS or not authority or not all((ROOT / p).is_file() for p in authority):
        return ["authority_duplication"]
    return []


def derived_criterion(organization: dict) -> str:
    """The first #795 criterion that applies to a matrix organization (in #795 order).

    `single_unit`: fewer than two components bound to an internal unit. The matrix records
    no #788 assessment, so with two or more bound units the next criterion is
    `no_assessment`; neither ever yields a quadrant.
    """
    bound = [c for c in organization["process_components"] if c["owner_binding"] != UNBOUND]
    return "single_unit" if len(bound) < 2 else "no_assessment"


def _criteria(docs: dict) -> dict[str, dict]:
    return {c["code"]: c for c in docs["archetype_falsification"]["criteria"]}


def _catalog_candidates(docs: dict) -> dict[str, str]:
    return {_term(a["candidate_organization"]): a["id"]
            for a in docs["reference_catalog"]["archetypes"] if a["candidate_organization"]}


def _dispositions(docs: dict) -> dict[str, dict]:
    return {_term(d["organization"]): d for d in docs["anchor_archetypes"]["matrix_dispositions"]}


def _classification_codes(org: dict, docs: dict, decisions: set[str]) -> list[str]:
    rc = org["reference_classification"]
    criterion = _criteria(docs).get(derived_criterion(org))
    falsifiers = {f["id"] for f in docs["archetype_falsification"]["falsifiers"]}
    disposition = _dispositions(docs).get(org["id"], {})
    checks = {
        "template_promoted": rc["kind"] == TEMPLATE and org["composition_status"] in COMPOSITION_STATUSES
        and rc["verdict"] == criterion["verdict"],
        "criterion_mismatch": rc["criterion"] == criterion["code"]
        and "F2" in rc["falsifiers"] and set(rc["falsifiers"]) <= falsifiers,
        "disposition_mismatch": (rc["anchor_disposition"], rc["anchor"]) == (
            disposition.get("disposition"), disposition.get("anchor")),
        "catalog_mismatch": rc["catalog_archetype"] == _catalog_candidates(docs).get(org["id"]),
        "replacement_without_comparison": rc["decision"] == "reclassified_not_replaced"
        and rc["decision"] in decisions,
        "missing_provenance": bool(rc["justification"].strip()) and bool(rc["sources"])
        and set(rc["sources"]) <= set(docs),
    }
    return [code for code, ok in checks.items() if not ok]


def classification_errors(matrix: dict, docs: dict) -> list[str]:
    decisions = {d["id"] for d in matrix["reconciliation"]["decisions"]}
    errors = [e for org in matrix["organizations"] for e in _classification_codes(org, docs, decisions)]
    if {o["id"] for o in matrix["organizations"]} != set(_dispositions(docs)):
        errors.append("disposition_mismatch")
    return errors


def _model(docs: dict, model_id: str) -> dict:
    return next(m for m in docs["archetype_models"]["models"] if m["id"] == model_id)


def _uses_domain(docs: dict, archetype_id: str) -> dict[str, dict]:
    return {_term(r["object"]).removeprefix("domain_"): r for r in docs["reference_catalog"]["relations"]
            if r["type"] == "uses_domain" and r["subject"] == f"catalog:archetype:{archetype_id}"}


def _catalog_archetype_mirror(mapping: dict, archetype: dict) -> bool:
    candidate = archetype["candidate_organization"]
    return (mapping["quadrant"] == _term(archetype["quadrant"]).removeprefix("quadrant_")
            and mapping["anchor"] == _term(archetype["anchor"])
            and mapping["reference_model"] == _term(archetype["reference_model"])
            and mapping["status"] == archetype["status"] == "proposed_archetype"
            and mapping["admission"] == archetype["admission"] == "not_admitted"
            and mapping["candidate_organization"] == (_term(candidate) if candidate else None))


def _row_catalog_ok(row: dict, relations: dict[str, dict]) -> bool:
    relation = relations.get(row["domain"])
    return relation is not None and (row["relation"], row["relation_type"], row["relation_status"]) == (
        relation["id"], relation["type"], relation["evidence_status"])


def _model_view(row: dict, model: dict) -> tuple:
    caps = [c for c in model["capabilities"] if c["domain"] == f"matrix:domain:{row['domain']}"]
    demonstrated = [c for c in caps if c["status"] == "demonstrated"]
    return ([c["id"] for c in caps], sorted({c["status"] for c in caps}),
            sorted({c["scope"] for c in demonstrated}))


def _flows_of(matrix: dict, organization: str | None, domain: str) -> list[str]:
    return [f["id"] for f in matrix["composed_flows"] if f["organization_id"] == organization
            and any(domain in (e["producer"], e["consumer"]) for e in f["boundary_registrations"])]


def _row_codes(matrix: dict, mapping: dict, row: dict, model: dict, relations: dict) -> list[str]:
    maturity = {d["id"]: d["audit"]["maturity"] for d in matrix["domains"]}
    checks = {
        "catalog_mismatch": _row_catalog_ok(row, relations),
        "model_mismatch": (row["capabilities"], row["evidence_levels"], row["scope"]) == _model_view(row, model),
        "maturity_mismatch": row["audited_maturity"] == maturity.get(row["domain"]),
        "flow_mismatch": row["flow_evidence"] == _flows_of(
            matrix, mapping["candidate_organization"], row["domain"]),
    }
    return [code for code, ok in checks.items() if not ok]


def mapping_errors(matrix: dict, docs: dict) -> list[str]:
    archetypes = {a["id"]: a for a in docs["reference_catalog"]["archetypes"]}
    mappings = matrix["reconciliation"]["archetype_mappings"]
    if [m["catalog_archetype"] for m in mappings] != list(archetypes):
        return ["catalog_mismatch"]
    errors = []
    for mapping in mappings:
        relations = _uses_domain(docs, mapping["catalog_archetype"])
        if not _catalog_archetype_mirror(mapping, archetypes[mapping["catalog_archetype"]]) or (
                [r["domain"] for r in mapping["domains"]] != list(relations)):
            errors.append("catalog_mismatch")
            continue
        model = _model(docs, mapping["reference_model"])
        errors += [e for row in mapping["domains"] for e in _row_codes(matrix, mapping, row, model, relations)]
    return errors


def _demonstrated_evidence(model: dict, domain: str) -> set[str]:
    return {e for c in model["capabilities"] if c["domain"] == f"matrix:domain:{domain}"
            and c["status"] == "demonstrated" for e in c["evidence"]}


def _is_test_symbol(reference: str) -> bool:
    path, _, symbol = reference.partition("::")
    return path.startswith("tests/") and symbol.startswith("test_") and evidence_resolves(reference)


def _row_evidence_codes(row: dict, model: dict) -> list[str]:
    if "demonstrated" not in row["evidence_levels"]:
        return ["hypothesis_as_executable"] if row["evidence"] else []
    ok = (row["evidence"] and set(row["evidence"]) <= _demonstrated_evidence(model, row["domain"])
          and all(evidence_resolves(e) for e in row["evidence"])
          and any(_is_test_symbol(e) for e in row["evidence"]))
    return [] if ok else ["executable_without_test_evidence"]


def executable_evidence_errors(matrix: dict, docs: dict) -> list[str]:
    errors = []
    for mapping in matrix["reconciliation"]["archetype_mappings"]:
        model = _model(docs, mapping["reference_model"])
        errors += [e for row in mapping["domains"] for e in _row_evidence_codes(row, model)]
    return errors


def _flow_files(matrix: dict) -> set[str]:
    return {p for f in matrix["composed_flows"] for p in [f["implementation_path"], *f["test_paths"]]}


def _cites(evidence: list[str], files: set[str]) -> bool:
    return any(e.split("::")[0] in files for e in evidence)


def flow_scope_errors(matrix: dict, docs: dict) -> list[str]:
    files = _flow_files(matrix)
    scoped = [(c["scope"], c["evidence"]) for c in docs["reference_catalog"]["claims"]]
    scoped += [(c["scope"], c.get("evidence", [])) for m in docs["archetype_models"]["models"]
               for c in m["capabilities"]]
    whole = any(scope in WHOLE_ORGANIZATION_SCOPES and _cites(evidence, files) for scope, evidence in scoped)
    bounded = all({k: f[k] for k in FLOW_SCOPE} == FLOW_SCOPE for f in matrix["composed_flows"])
    return ["flow_as_organization"] if whole or not bounded else []


def derived_coverage(matrix: dict, docs: dict) -> dict[str, list[str]]:
    mappings = matrix["reconciliation"]["archetype_mappings"]
    mapped = {r["domain"] for a in mappings for r in a["domains"]}
    maturity = {d["id"]: d["audit"]["maturity"] for d in matrix["domains"]}
    dispositions = _dispositions(docs)
    criteria = _criteria(docs)
    rows = [(a["catalog_archetype"], r) for a in mappings for r in a["domains"]]
    return {
        "domains_without_archetype": [d["id"] for d in matrix["domains"] if d["id"] not in mapped],
        "organizations_without_anchor": [o["id"] for o in matrix["organizations"]
                                         if dispositions.get(o["id"], {}).get("anchor") is None],
        "unclassified_organizations": [o["id"] for o in matrix["organizations"]
                                       if criteria[derived_criterion(o)]["verdict"] != "archetype"],
        "mappings_without_demonstrated_evidence": [
            f"{a}:{r['domain']}" for a, r in rows
            if "demonstrated" not in _model_view(r, _model(docs, _mapping(matrix, a)["reference_model"]))[1]],
        "mappings_on_unaudited_domains": [f"{a}:{r['domain']}" for a, r in rows
                                          if maturity.get(r["domain"]) == "PC0"],
    }


def _mapping(matrix: dict, archetype_id: str) -> dict:
    return next(m for m in matrix["reconciliation"]["archetype_mappings"]
                if m["catalog_archetype"] == archetype_id)


def coverage_errors(matrix: dict, docs: dict) -> list[str]:
    return [] if matrix["reconciliation"]["coverage"] == derived_coverage(matrix, docs) else [
        "coverage_mismatch"]


RULES: tuple[Callable[[dict, dict], list[str]], ...] = (
    pin_errors, separation_errors, authority_errors, classification_errors, mapping_errors,
    executable_evidence_errors, flow_scope_errors, coverage_errors,
)


def validate(matrix: dict, docs: dict | None = None) -> set[str]:
    docs = _sources(matrix) if docs is None else docs
    return {code for rule in RULES for code in rule(matrix, docs)}


# ------------------------------------------------------------- counterexamples


def _org(matrix: dict, org_id: str) -> dict:
    return next(o for o in matrix["organizations"] if o["id"] == org_id)


def _row(matrix: dict, archetype_id: str, domain: str) -> dict:
    return next(r for r in _mapping(matrix, archetype_id)["domains"] if r["domain"] == domain)


def _rc(org_id: str, field: str, value: object) -> Callable[[dict, dict], None]:
    def mutate(matrix: dict, _docs: dict) -> None:
        _org(matrix, org_id)["reference_classification"][field] = value
    return mutate


def _set_row(archetype_id: str, domain: str, field: str, value: object) -> Callable[[dict, dict], None]:
    def mutate(matrix: dict, _docs: dict) -> None:
        _row(matrix, archetype_id, domain)[field] = value
    return mutate


def _stale_pin(matrix: dict, _docs: dict) -> None:
    matrix["reconciliation"]["pins"]["reference_catalog"]["version"] = "1.0.0"


def _canonical_quadrant(matrix: dict, _docs: dict) -> None:
    matrix["canonicals"][0]["operating_model"] = "unification"


def _restated_runtime(matrix: dict, _docs: dict) -> None:
    matrix["runtime_contract"] = {"admission": "OrganizationDefinition admitted by this matrix"}


def _template_as_instance(matrix: dict, _docs: dict) -> None:
    _org(matrix, "hospitality_operator")["composition_status"] = "organization_instance"


def _dropped_organization(matrix: dict, _docs: dict) -> None:
    matrix["organizations"] = [o for o in matrix["organizations"] if o["id"] != "construction_company"]
    coverage = matrix["reconciliation"]["coverage"]
    for key in ("organizations_without_anchor", "unclassified_organizations"):
        coverage[key].remove("construction_company")


def _mapping_executable_relation(matrix: dict, _docs: dict) -> None:
    _row(matrix, "archetype_replication", "hospitality")["relation_status"] = "sose_executable"


def _whole_organization_claim(_matrix: dict, docs: dict) -> None:
    claim = next(c for c in docs["reference_catalog"]["claims"] if c["id"] == "claim_trading_flow")
    claim["scope"] = "organização inteira"


def _whole_organization_flow(matrix: dict, _docs: dict) -> None:
    matrix["composed_flows"][0]["organization_evidence"] = "whole_organization"


def _hidden_domain_gap(matrix: dict, _docs: dict) -> None:
    matrix["reconciliation"]["coverage"]["domains_without_archetype"].remove("mro")


def _dropped_capability(matrix: dict, _docs: dict) -> None:
    _row(matrix, "archetype_unification", "order_to_cash")["capabilities"].remove("UC9")


def _canonical_named_as_mapped_domain(matrix: dict, _docs: dict) -> None:
    # Closed fields, but a canonical's id collides with a domain an archetype maps:
    # only the id-overlap half of the separation rule catches this.
    matrix["canonicals"][0]["id"] = "order_to_cash"


COUNTEREXAMPLES = {
    "stale_catalog_pin": (_stale_pin, "pin_mismatch"),
    "canonical_carries_operating_model": (_canonical_quadrant, "canonical_operating_model_conflation"),
    "canonical_named_as_mapped_domain": (
        _canonical_named_as_mapped_domain, "canonical_operating_model_conflation"),
    "matrix_restates_runtime_contract": (_restated_runtime, "authority_duplication"),
    "template_read_as_archetype": (_rc("hospitality_operator", "verdict", "replication"), "template_promoted"),
    "template_promoted_to_instance": (_template_as_instance, "template_promoted"),
    "criterion_out_of_795_order": (_rc("trading_company", "criterion", "no_assessment"), "criterion_mismatch"),
    "sector_falsifier_dropped": (_rc("airport_ecosystem", "falsifiers", []), "criterion_mismatch"),
    "conditional_disposition_upgraded": (
        _rc("industrial_manufacturer", "anchor_disposition", "candidato_parcial"), "disposition_mismatch"),
    "organization_replaced_by_removal": (_dropped_organization, "disposition_mismatch"),
    "candidate_not_in_catalog": (
        _rc("financial_services_group", "catalog_archetype", "archetype_diversification"), "catalog_mismatch"),
    "replaced_without_comparison": (_rc("transport_operator", "decision", "replaced"),
                                    "replacement_without_comparison"),
    "classification_without_justification": (_rc("utility_operator", "justification", " "),
                                             "missing_provenance"),
    "assumed_relation_as_executable": (_mapping_executable_relation, "catalog_mismatch"),
    "capability_dropped": (_dropped_capability, "model_mismatch"),
    "unaudited_domain_as_pc5": (_set_row("archetype_replication", "hospitality", "audited_maturity", "PC5"),
                                "maturity_mismatch"),
    "trading_flow_lent_to_another_archetype": (
        _set_row("archetype_coordination", "logistics", "flow_evidence", ["trading_customer"]),
        "flow_mismatch"),
    "executable_mapping_without_test": (
        _set_row("archetype_unification", "order_to_cash", "evidence",
                 ["src/sose/composition/trading_company_customer.py::run_customer_demand_path"]),
        "executable_without_test_evidence"),
    "executable_mapping_with_invented_test": (
        _set_row("archetype_unification", "logistics", "evidence",
                 ["tests/integration/sose/composition/test_trading_company_customer_path.py::test_invented"]),
        "executable_without_test_evidence"),
    # A real, existing test that no demonstrated capability of this domain cites.
    "executable_mapping_borrows_foreign_test": (
        _set_row("archetype_unification", "logistics", "evidence", [REPLENISHMENT_TEST]),
        "executable_without_test_evidence"),
    "hypothesis_with_executable_evidence": (
        _set_row("archetype_coordination", "p2p", "evidence",
                 [REPLENISHMENT_TEST]),
        "hypothesis_as_executable"),
    "trading_flow_as_whole_organization_claim": (_whole_organization_claim, "flow_as_organization"),
    "trading_flow_as_whole_organization": (_whole_organization_flow, "flow_as_organization"),
    "coverage_gap_hidden": (_hidden_domain_gap, "coverage_mismatch"),
}


def test_matrix_reconciliation_validates_without_violation() -> None:
    assert validate(_matrix()) == set()


@pytest.mark.parametrize("name", sorted(COUNTEREXAMPLES))
def test_each_counterexample_violates_exactly_its_rule(name: str) -> None:
    mutate, code = COUNTEREXAMPLES[name]
    matrix = _matrix()
    docs = copy.deepcopy(_sources(matrix))
    mutate(matrix, docs)
    assert validate(matrix, docs) == {code}


def test_every_rule_code_has_a_counterexample() -> None:
    codes = {code for _mutate, code in COUNTEREXAMPLES.values()}
    assert codes == {
        "pin_mismatch", "canonical_operating_model_conflation", "authority_duplication",
        "template_promoted", "criterion_mismatch", "disposition_mismatch", "catalog_mismatch",
        "replacement_without_comparison", "missing_provenance", "model_mismatch", "maturity_mismatch",
        "flow_mismatch", "executable_without_test_evidence", "hypothesis_as_executable",
        "flow_as_organization", "coverage_mismatch",
    }


def test_counterexamples_never_touch_the_committed_documents() -> None:
    before = (_matrix(), copy.deepcopy(_sources(_matrix())))
    for mutate, _code in COUNTEREXAMPLES.values():
        matrix = _matrix()
        mutate(matrix, copy.deepcopy(_sources(matrix)))
    assert (_matrix(), _sources(_matrix())) == before


def test_criterion_derivation_follows_the_795_order() -> None:
    org = copy.deepcopy(_org(_matrix(), "trading_company"))
    assert derived_criterion(org) == "single_unit"
    for component in org["process_components"][:2]:
        component["owner_binding"] = "bound_unit"
    assert derived_criterion(org) == "no_assessment"
    criteria = [c["code"] for c in sorted(_sources(_matrix())["archetype_falsification"]["criteria"],
                                          key=lambda c: c["order"])]
    assert criteria[:2] == ["single_unit", "no_assessment"]


def test_reconciliation_keeps_od5_ground_truth_and_admission_out_of_scope() -> None:
    matrix = _matrix()
    assert matrix["governance"]["not_an_admission"] is True
    assert matrix["governance"]["scientific_status"].startswith("OD-5a NOT_ADMITTED")
    text = json.dumps(matrix["reconciliation"], ensure_ascii=False)
    for untouched in ("ADR-0003", "adr-0003", "OD-5b", "OD-5a"):
        assert untouched not in text
    assert matrix["history"][-1]["version"] == matrix["matrix_version"]


# ------------------------------------------------------------------- Markdown


def _cell(value: object) -> str:
    return "—" if value in (None, []) else ", ".join(f"`{v}`" for v in (
        value if isinstance(value, list) else [value]))


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def render_classification(matrix: dict) -> str:
    rows = []
    for org in matrix["organizations"]:
        rc = org["reference_classification"]
        rows.append([f"`{org['id']}`", _cell(org["previous_composition_status"]), _cell(org["composition_status"]),
                     _cell(rc["verdict"]), _cell(rc["criterion"]), _cell(rc["falsifiers"]),
                     _cell(rc["anchor_disposition"]), _cell(rc["anchor"]), _cell(rc["catalog_archetype"]),
                     _cell(rc["decision"]), rc["justification"]])
    return _table(["Organização", "Antes", "Agora", "Veredito", "Critério #795", "Falsificadores",
                   "Disposição #790", "Âncora", "Arquétipo #796", "Decisão", "Justificativa"], rows)


def render_mappings(matrix: dict) -> str:
    rows = []
    for mapping in matrix["reconciliation"]["archetype_mappings"]:
        for row in mapping["domains"]:
            rows.append([f"`{mapping['catalog_archetype']}`", f"`{row['domain']}`", f"`{row['relation']}`",
                         _cell(row["relation_type"]), _cell(row["relation_status"]),
                         _cell(row["capabilities"]), _cell(row["evidence_levels"]),
                         "; ".join(row["scope"]) or "—", _cell(row["audited_maturity"]),
                         _cell(row["flow_evidence"]), str(len(row["evidence"]))])
    return _table(["Arquétipo (#796)", "Domínio", "Relação (#796)", "Tipo", "Status da relação",
                   "Capacidades #791–#794", "Níveis de evidência", "Escopo demonstrado", "PC auditado",
                   "Fluxos (fronteira/processo)", "Evidências"], rows)


def render_archetypes(matrix: dict) -> str:
    return _table(["Arquétipo (#796)", "Quadrante", "Âncora #790", "Modelo #791–#794", "Status",
                   "Admissão", "Caso candidato da matriz", "Fontes"], [
        [f"`{m['catalog_archetype']}`", _cell(m["quadrant"]), _cell(m["anchor"]),
         _cell(m["reference_model"]), _cell(m["status"]), _cell(m["admission"]),
         _cell(m["candidate_organization"]), _cell(m["sources"])]
        for m in matrix["reconciliation"]["archetype_mappings"]])


def render_pins(matrix: dict) -> str:
    return _table(["Pino", "Documento", "Campo de versão", "Versão"], [
        [f"`{key}`", f"`{p['path']}`", _cell(p["version_key"]), _cell(p["version"])]
        for key, p in matrix["reconciliation"]["pins"].items()])


def render_coverage(matrix: dict) -> str:
    return _table(["Cobertura", "Itens"], [
        [f"`{key}`", _cell(items)] for key, items in matrix["reconciliation"]["coverage"].items()])


def render_gaps(matrix: dict) -> str:
    return _table(["ID", "Lacuna"], [[g["id"], g["gap"]] for g in matrix["reconciliation"]["gaps"]])


def render_history(matrix: dict) -> str:
    return _table(["Versão", "Data", "Base", "Issue", "Mudança"], [
        [f"`{h['version']}`", h["date"], _cell(h["base"]), "—" if h["issue"] is None else f"#{h['issue']}",
         h["change"]] for h in matrix["history"]])


def render_flow_scope(matrix: dict) -> str:
    return _table(["Fluxo", "Escopo da evidência", "Evidência de organização", "Limites"], [
        [f"`{f['id']}`", _cell(f["evidence_scope"]), _cell(f["organization_evidence"]), f["evidence_limits"]]
        for f in matrix["composed_flows"]])


RENDERERS = (render_pins, render_classification, render_archetypes, render_mappings, render_flow_scope,
             render_coverage, render_gaps, render_history)


@pytest.mark.parametrize("renderer", RENDERERS, ids=lambda r: r.__name__)
def test_markdown_tables_are_rendered_from_the_json(renderer: Callable[[dict], str]) -> None:
    assert renderer(_matrix()) in MATRIX_MD.read_text(encoding="utf-8")


def test_markdown_header_states_the_matrix_version() -> None:
    text = MATRIX_MD.read_text(encoding="utf-8")
    assert re.search(rf"Revisão da matriz:\*\* `{re.escape(_matrix()['matrix_version'])}`", text)
