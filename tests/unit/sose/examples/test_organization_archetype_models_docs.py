"""Keep the #791-#794 archetype-model Markdown twins in sync with their JSON.

Every diagram, table and generated list of the five documents (the index
organization-archetype-models.md and one document per archetype) is rendered here
from organization-archetype-models.v1.json and must appear verbatim in the Markdown,
so a unit, relation, owner, decision, capability status, contract, failure scenario or
distinction cannot drift between the two. The Mermaid diagram and the anchor-alignment
table are derived from the model, never written by hand.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
DOCS = ROOT / "docs/architecture"
MODELS_JSON = DOCS / "organization-archetype-models.v1.json"
INDEX_MD = DOCS / "organization-archetype-models.md"
POLE_LABEL = {"high": "alto", "low": "baixo"}
EDGE = {
    "organizational_membership": "-->", "control": "==>", "legal_ownership": "==>",
    "operational_responsibility": "-->", "delegation": "-.->", "contract": "---",
    "affiliation": "---", "shared_service_provision": "-.->", "information_exchange": "-.-",
}
EDGE_LABEL = {
    "organizational_membership": "membro", "control": "controle", "legal_ownership": "propriedade",
    "operational_responsibility": "responsável", "delegation": "delegação", "contract": "contrato",
    "affiliation": "afiliação", "shared_service_provision": "serviço compartilhado",
    "information_exchange": "informação",
}


@cache
def _document() -> dict:
    return json.loads(MODELS_JSON.read_text(encoding="utf-8"))


def _load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def archetype_md(model: dict) -> Path:
    return DOCS / f"organization-archetype-{model['quadrant'].rsplit(':', 1)[1]}.md"


def _name(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def _code(items: list) -> str:
    return ", ".join(f"`{item}`" for item in items) or "—"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


# ------------------------------------------------------------------- per model


def render_header(model: dict) -> str:
    case = model["candidate_case"]
    org = f"`{case['matrix_organization']}`" if case["matrix_organization"] else "—"
    return "\n".join([
        f"- **Modelo:** `{model['id']}` — {model['label']}. {model['summary']}",
        (f"- **Âncora (#790):** `{model['anchor']}`; quadrante `{model['quadrant']}`; "
        f"avaliação principal `{model['primary_assessment']}`."),
        (f"- **Caso candidato:** {case['label']} (matriz: {org}; status `{case['status']}`). "
        f"{case['condition']}"),
    ])


def _node_label(model: dict, node: dict) -> str:
    reference = model["reference"]
    node_of = {b["id"]: b["node"] for b in reference["structure"]["bindings"]}
    owned = [d["domain"] for d in reference["operating_model"]["component_domains"]
             if node_of[d["binding"]] == node["id"]]
    decides = [f"{a['mode']} {a['decision_class']}" for a in reference["allocations"]
               if node["id"] in a["holders"]]
    lines = [node["label"], node["kind"]]
    if owned:
        lines.append("owner: " + ", ".join(owned))
    if decides:
        lines.append("decide: " + ", ".join(dict.fromkeys(decides)))
    return f'{node["id"]}["' + "<br/>".join(lines) + '"]'


def _relation_label(relation: dict) -> str:
    detail = next((relation[k] for k in ("view", "control_mode", "contract_type",
                                         "arrangement_role") if k in relation), None)
    label = EDGE_LABEL[relation["type"]]
    return f"{label} {detail}" if detail else label


def render_diagram(model: dict) -> str:
    nodes = {n["id"]: n for n in model["reference"]["structure"]["nodes"]}
    lines = ["```mermaid", "flowchart LR"]
    placed: set[str] = set()
    for boundary in model["boundaries"]:
        lines.append(f'  subgraph {boundary["id"]}["{boundary["label"]}"]')
        for node_id in boundary["nodes"]:
            lines.append(f"    {_node_label(model, nodes[node_id])}")
            placed.add(node_id)
        lines.append("  end")
    lines += [f"  {_node_label(model, n)}" for n in nodes.values() if n["id"] not in placed]
    for relation in model["reference"]["structure"]["relations"]:
        lines.append(f"  {relation['source']} {EDGE[relation['type']]}|{_relation_label(relation)}| "
                     f"{relation['target']}")
    for dependency in model["dependencies"]:
        lines.append(f"  {dependency['dependent']} -.->|depende: {dependency['kind']}| "
                     f"{dependency['provider']}")
    lines.append("```")
    return "\n".join(lines)


def render_profile(model: dict) -> str:
    return _table(["ID", "Perfil mínimo da issue", "Realização no modelo", "Referências"], [
        [p["id"], p["requirement"], p["realization"], _code(p["refs"])] for p in model["profile"]
    ])


def render_alignment(model: dict) -> str:
    operating = _load(_document()["pins"]["operating_model"]["path"])
    dimension = {f["id"]: f["dimension"] for f in operating["facets"]}
    poles = operating["poles"]
    card = next(c for c in _load(_document()["pins"]["anchor_selection"]["path"])["archetypes"]
                if c["id"] == _name(model["anchor"]))
    primary = next(a for a in model["reference"]["operating_model"]["assessments"]
                   if a["id"] == model["primary_assessment"])
    rows = []
    for prop in card["defining_properties"]:
        facet = _name(prop["facet"])
        level = primary[dimension[facet]][facet]["level"]
        pole = next(p for p, levels in poles[dimension[facet]].items() if level in levels)
        rows.append([prop["id"], f"`{facet}`", POLE_LABEL[prop["pole"]], f"`{level}`",
                     POLE_LABEL[pole]])
    return _table(["Propriedade da ficha", "Faceta", "Polo da ficha", "Nível no modelo",
                   "Polo no modelo"], rows)


def render_boundaries(model: dict) -> str:
    return _table(["ID", "Tipo", "Fronteira", "Nós", "Significado"], [
        [b["id"], f"`{b['kind']}`", b["label"], _code(b["nodes"]), b["statement"]]
        for b in model["boundaries"]
    ])


def render_dependencies(model: dict) -> str:
    return _table(["ID", "Dependente", "Provedor", "Tipo", "Base", "Dependência"], [
        [d["id"], f"`{d['dependent']}`", f"`{d['provider']}`", f"`{d['kind']}`",
         f"`{d['basis']}`", d["statement"]]
        for d in model["dependencies"]
    ])


def _evidence(row: dict) -> str:
    if row["status"] == "demonstrated":
        return "<br>".join(f"`{e}`" for e in row["evidence"])
    if row["status"] == "desired":
        name = Path(row["blocked_by"]).name
        return f"bloqueio: [{name}]({name})"
    return "—"


def render_capabilities(model: dict) -> str:
    return _table(["ID", "Processo/capacidade", "Domínio SOSE", "Owner", "Decisão", "Status",
                   "Escopo", "Leitura", "Âncora #790", "Evidência"], [
        [c["id"], c["capability"], f"`{_name(c['domain'])}`", f"`{c['owner']}`",
         f"`{_name(c['decision'])}`" if c["decision"] else "—", f"`{c['status']}`",
         c["scope"] or "—", c["statement"], _code(c["anchor_refs"]), _evidence(c)]
        for c in model["capabilities"]
    ])


def render_decisions(model: dict) -> str:
    allocations = {a["id"]: a for a in model["reference"]["allocations"]}
    rows = []
    for d in model["decisions"]:
        a = allocations[_name(d["allocation"])]
        rows.append([d["id"], f"`{d['category']}`", f"`{a['id']}`", f"`{a['decision_class']}`",
                     a["decision_scope"], f"`{a['mode']}`", _code(a["holders"]),
                     _code(a["affected"]), d["rationale"]])
    return _table(["ID", "Categoria", "Alocação", "Classe", "Escopo", "Modo", "Titulares",
                   "Afetados", "Por quê"], rows)


def render_rules_and_policies(model: dict) -> str:
    reference = model["reference"]
    rules = _table(["Regra", "Tipo", "Alocação", "Por", "Gatilho"], [
        [f"`{r['id']}`", f"`{r['kind']}`", f"`{r['allocation']}`", f"`{r['by']}`", r["trigger"]]
        for r in reference["rules"]
    ])
    policies = _table(["Política", "Camada", "Classe", "Owner", "Aplica-se a", "Enunciado"], [
        [f"`{p['id']}`", f"`{p['layer']}`", f"`{p['decision_class']}`", f"`{p['owner']}`",
         _code(p["applies_to"]), p["statement"]]
        for p in reference["policies"]
    ])
    return rules + ("\n\n" + policies if reference["policies"] else "")


def render_contracts(model: dict) -> str:
    return _table(["ID", "Tema", "Partes", "Base", "Obrigações", "Incompatibilidade local"], [
        [c["id"], f"`{c['topic']}`", _code(c["parties"]), f"`{c['basis']}`", c["obligations"],
         c["incompatibility"] or "—"]
        for c in model["contracts"]
    ])


def render_non_integration(model: dict) -> str:
    return _table(["ID", "Assunto", "Unidades", "Ausência de integração"], [
        [n["id"], n["subject"], _code(n["units"]), n["statement"]] for n in model["non_integration"]
    ])


def render_autonomy(model: dict) -> str:
    return _table(["ID", "Unidade", "Relativa a", "Faceta", "Nível", "Observável", "Nota"], [
        [f"`{a['id']}`", f"`{a['unit']}`", f"`{a['relative_to']}`", f"`{a['facet']}`",
         f"`{a['level']}`", f"`{a['evidence'][0]['observable']}`", a["evidence"][0]["note"]]
        for a in model["reference"]["operating_model"]["autonomy"]
    ])


def render_scenarios(model: dict) -> str:
    rows = []
    for s in model["failure_scenarios"]:
        rows.append([s["id"], f"`{s['kind']}`", s["label"], f"`{s['origin']}`",
                     _code(s["blast_radius"]), s["trigger"], s["containment"], s["response"],
                     _code(s["mechanisms"]), f"`{s['status']}`", s["scope"] or "—", _evidence(s)])
    return _table(["ID", "Tipo", "Cenário", "Origem", "Raio de impacto", "Gatilho", "Contenção",
                   "Resposta", "Mecanismos", "Status", "Escopo", "Evidência"], rows)


def render_restructuring(model: dict) -> str:
    rows = [[s["id"], _code(s["removed"]), _code(s["unaffected"]), _code(s["changed_records"])]
            for s in model["failure_scenarios"] if "removed" in s]
    return _table(["Cenário", "Removidos", "Não afetados", "Registros alterados"], rows)


def render_distinctions(model: dict) -> str:
    return _table(["ID", "Vizinho", "Faceta", "Polo aqui", "Polo no vizinho", "Distinção"], [
        [d["id"], f"`{_name(d['versus'])}`", f"`{_name(d['facet'])}`",
         POLE_LABEL[d["this_pole"]], POLE_LABEL[d["other_pole"]], d["statement"]]
        for d in model["distinctions"]
    ])


def model_blocks(model: dict) -> dict[str, str]:
    blocks = {
        "header": render_header(model), "diagram": render_diagram(model),
        "profile": render_profile(model), "alignment": render_alignment(model),
        "boundaries": render_boundaries(model), "dependencies": render_dependencies(model),
        "capabilities": render_capabilities(model), "decisions": render_decisions(model),
        "rules_and_policies": render_rules_and_policies(model),
        "scenarios": render_scenarios(model), "distinctions": render_distinctions(model),
    }
    if model["contracts"]:
        blocks["contracts"] = render_contracts(model)
    if model["non_integration"]:
        blocks["non_integration"] = render_non_integration(model)
    if model["reference"]["operating_model"]["autonomy"]:
        blocks["autonomy"] = render_autonomy(model)
    if any("removed" in s for s in model["failure_scenarios"]):
        blocks["restructuring"] = render_restructuring(model)
    return blocks


# ----------------------------------------------------------------------- index


def render_models() -> str:
    return _table(["Issue", "Modelo", "Quadrante", "Âncora", "Caso candidato", "Documento"], [
        [f"#{m['issue']}", f"`{m['id']}`", f"`{_name(m['quadrant'])}`", f"`{_name(m['anchor'])}`",
         f"`{m['candidate_case']['status']}`",
         f"[{archetype_md(m).name}]({archetype_md(m).name})"]
        for m in _document()["models"]
    ])


def render_statuses() -> str:
    return _table(["Status", "Regra"], [[f"`{s['id']}`", s["rule"]]
                                        for s in _document()["evidence_statuses"]])


def render_dependency_kinds() -> str:
    return _table(["Tipo de dependência", "Regra"], [[f"`{s['id']}`", s["rule"]]
                                                     for s in _document()["dependency_kinds"]])


def render_status_summary() -> str:
    rows = []
    for m in _document()["models"]:
        items = m["capabilities"] + m["failure_scenarios"]
        rows.append([f"`{m['id']}`"] + [str(sum(i["status"] == s for i in items))
                                         for s in ("demonstrated", "modeled", "desired")])
    return _table(["Modelo", "`demonstrated`", "`modeled`", "`desired`"], rows)


def render_invariants() -> str:
    return _table(["Código", "Invariante"], [[f"`{i['code']}`", i["rule"]]
                                             for i in _document()["invariants"]])


def render_counterexamples() -> str:
    return _table(["Contraexemplo", "Viola", "Descrição"], [
        [f"`{c['id']}`", f"`{c['violates']}`", c["description"]]
        for c in _document()["counterexamples"]
    ])


def render_gaps() -> str:
    return _table(["ID", "Lacuna"], [[g["id"], g["gap"]] for g in _document()["gaps"]])


def render_policy() -> str:
    return "\n".join(f"- **`{k}`:** {v}" for k, v in _document()["update_policy"].items())


def index_blocks() -> dict[str, str]:
    return {
        "models": render_models(), "statuses": render_statuses(),
        "dependency_kinds": render_dependency_kinds(), "status_summary": render_status_summary(),
        "invariants": render_invariants(), "counterexamples": render_counterexamples(),
        "gaps": render_gaps(), "policy": render_policy(),
    }


# ----------------------------------------------------------------------- tests


def test_index_blocks_appear_verbatim() -> None:
    text = INDEX_MD.read_text(encoding="utf-8")
    assert [name for name, block in index_blocks().items() if block not in text] == []


@pytest.mark.parametrize("model", _document()["models"], ids=[m["id"] for m in _document()["models"]])
def test_model_blocks_appear_verbatim(model: dict) -> None:
    text = archetype_md(model).read_text(encoding="utf-8")
    assert [name for name, block in model_blocks(model).items() if block not in text] == []
    assert f"#{model['issue']} → #782 → #779" in text


def test_index_header_pins_and_traceability() -> None:
    text = INDEX_MD.read_text(encoding="utf-8")
    assert f"`{_document()['models_version']}`" in text
    for name, pin in _document()["pins"].items():
        assert f"`{pin['path'].rsplit('/', 1)[1]}` `{pin['version']}`" in text, name
    assert "#791–#794 → #782 → #779" in text


def test_relative_links_resolve() -> None:
    for path in [INDEX_MD] + [archetype_md(m) for m in _document()["models"]]:
        for target in re.findall(r"\]\(([^)#:]+)\)", path.read_text(encoding="utf-8")):
            assert (path.parent / target).exists(), (path.name, target)
