"""Keep the #796 reference-catalog Markdown twin in sync with its JSON.

Every table and list of organization-reference-catalog.md is rendered here from
organization-reference-catalog.v1.json and must appear verbatim in the Markdown, so a
field, vocabulary term, source, concept, archetype, relation, claim, rejection code or
fingerprint cannot drift between the two.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DOCS = ROOT / "docs/architecture"
CATALOG_JSON = DOCS / "organization-reference-catalog.v1.json"
CATALOG_MD = DOCS / "organization-reference-catalog.md"


@cache
def _catalog() -> dict:
    return json.loads(CATALOG_JSON.read_text(encoding="utf-8"))


def _code(items: list) -> str:
    return ", ".join(f"`{item}`" for item in items) or "—"


def _cell(value: object) -> str:
    return "—" if value is None else f"`{value}`"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def render_header() -> str:
    catalog = _catalog()
    lifecycle = catalog["lifecycle"]
    return "\n".join([
        (f"- **Versão do catálogo:** `{catalog['catalog_version']}` (esquema "
         f"`{catalog['schema_version']}`, ciclo de vida `{lifecycle['status']}`; machine-readable: "
         f"[`{CATALOG_JSON.name}`]({CATALOG_JSON.name}))."),
        (f"- **Fingerprint canônico:** `{catalog['fingerprint']['algorithm']}:"
         f"{catalog['fingerprint']['value']}`."),
    ])


def render_schema() -> str:
    rows = []
    for name, spec in _catalog()["schema"]["records"].items():
        rows += [[f"`{name}`", f"`{spec['collection']}`", f"`{field}`", f"`{ftype}`"]
                 for field, ftype in spec["fields"].items()]
    return _table(["Registro", "Coleção", "Campo", "Tipo"], rows)


def render_field_types() -> str:
    return _table(["Tipo", "Regra"], [[f"`{k}`", v]
                                      for k, v in _catalog()["schema"]["field_types"].items()])


def render_ref_grammar() -> str:
    return _table(["Prefixo", "Documento (fonte)", "Grupos"], [
        [f"`{prefix}`", _cell(g["document"]), _code(g["groups"])]
        for prefix, g in _catalog()["ref_grammar"].items()
    ])


def render_statuses() -> str:
    return _table(["Status", "Rótulo", "Aplica-se a", "Exige", "Proíbe", "Tipos de fonte",
                   "Confiança máxima", "Regra"], [
        [f"`{s['id']}`", s["label"], _code(s["applies_to"]), _code(s["requires"]),
         _code(s["forbids"]), _code(s["source_kinds"]), f"`{s['max_confidence']}`", s["rule"]]
        for s in _catalog()["vocabularies"]["evidence_statuses"]
    ])


def render_vocabularies() -> str:
    vocabularies = _catalog()["vocabularies"]
    lines = []
    for name in ("source_kinds", "verification_states", "concept_kinds", "archetype_statuses",
                 "admission_states", "catalog_statuses"):
        lines.append(f"- **`{name}`:** " + "; ".join(
            f"`{t['id']}` — {t['definition']}" for t in vocabularies[name]))
    lines.append("- **`confidence_levels`** (sequência, da mais fraca à mais forte): "
                 + _code(vocabularies["confidence_levels"]))
    return "\n".join(lines)


def render_relation_types() -> str:
    return _table(["Tipo", "Sujeito", "Objeto", "Definição"], [
        [f"`{t['id']}`", f"`{t['subject']}`", f"`{t['object']}`", t["definition"]]
        for t in _catalog()["vocabularies"]["relation_types"]
    ])


def render_sources() -> str:
    return _table(["Fonte", "Tipo", "Título", "Publicador", "Versão", "Data", "Localizador",
                   "Entrada #785", "Verificação"], [
        [f"`{s['id']}`", f"`{s['kind']}`", s["title"], s["publisher"], f"`{s['version']}`",
         _cell(s["date"]), s["locator"] or "—", _cell(s["registry_entry"]),
         f"`{s['verification']}`"]
        for s in _catalog()["sources"]
    ])


def render_concepts() -> str:
    return _table(["Conceito", "Rótulo", "Tipo", "Termo", "Definido em"], [
        [f"`{c['id']}`", c["label"], f"`{c['kind']}`", f"`{c['term']}`", f"`{c['defined_in']}`"]
        for c in _catalog()["concepts"]
    ])


def render_archetypes() -> str:
    return _table(["Arquétipo", "Rótulo", "Quadrante", "Âncora", "Modelo de referência", "Status",
                   "Admissão", "OrganizationDefinition", "Caso candidato"], [
        [f"`{a['id']}`", a["label"], f"`{a['quadrant']}`", f"`{a['anchor']}`",
         f"`{a['reference_model']}`", f"`{a['status']}`", f"`{a['admission']}`",
         _cell(a["organization_definition"]),
         f"{_cell(a['candidate_organization'])} (`{a['candidate_status']}`)"]
        for a in _catalog()["archetypes"]
    ])


def render_relations() -> str:
    return _table(["Relação", "Tipo", "Sujeito", "Objeto", "Status", "Fontes", "Justificativa"], [
        [f"`{r['id']}`", f"`{r['type']}`", f"`{r['subject']}`", f"`{r['object']}`",
         f"`{r['evidence_status']}`", _code(r["sources"]), r["rationale"] or "—"]
        for r in _catalog()["relations"]
    ])


def _provenance(claim: dict) -> str:
    parts = [f"fontes: {_code(claim['sources'])}"] if claim["sources"] else []
    parts += [f"evidência: {_code(claim['evidence'])}"] if claim["evidence"] else []
    parts += [f"deriva de: {_code(claim['derived_from'])}"] if claim["derived_from"] else []
    parts += [f"justificativa: {claim['rationale']}"] if claim["rationale"] else []
    return "<br>".join(parts)


def render_claims() -> str:
    return _table(["Claim", "Sujeito", "Afirmação", "Status", "Confiança", "Escopo", "Ressalvas",
                   "Proveniência"], [
        [f"`{c['id']}`", f"`{c['subject']}`", c["statement"], f"`{c['evidence_status']}`",
         f"`{c['confidence']}`", c["scope"], "; ".join(c["caveats"]) or "—", _provenance(c)]
        for c in _catalog()["claims"]
    ])


def render_invariants() -> str:
    return _table(["Código", "Regra"], [[f"`{i['code']}`", i["rule"]]
                                        for i in _catalog()["invariants"]])


def render_counterexamples() -> str:
    return _table(["Contraexemplo", "Viola", "Descrição"], [
        [f"`{c['id']}`", f"`{c['violates']}`", c["description"]]
        for c in _catalog()["counterexamples"]
    ])


def render_canonical() -> str:
    schema = _catalog()["schema"]
    return "\n".join([
        "- **Excluídos do digest:** `fingerprint` e `counterexamples`.",
        "- **Sequências (ordem preservada):** " + _code(schema["canonical_sequences"]) + ".",
        "- **Conjuntos:** toda outra lista é ordenada pela serialização canônica de seus elementos.",
        ("- **Bytes:** JSON UTF-8 com chaves ordenadas, separadores `,` e `:` sem espaço e "
         "`ensure_ascii` desligado; o digest é SHA-256."),
    ])


def render_history() -> str:
    return _table(["Versão", "Data", "Mudança"], [
        [f"`{h['version']}`", h["date"], h["change"]] for h in _catalog()["lifecycle"]["history"]
    ])


def render_gaps() -> str:
    return _table(["ID", "Sujeito", "Lacuna"], [
        [f"`{g['id']}`", _cell(g["subject"]), g["gap"]] for g in _catalog()["gaps"]
    ])


def render_policy() -> str:
    return "\n".join(f"- **`{k}`:** {v}" for k, v in _catalog()["update_policy"].items())


def blocks() -> dict[str, str]:
    return {
        "header": render_header(), "schema": render_schema(), "field_types": render_field_types(),
        "ref_grammar": render_ref_grammar(), "statuses": render_statuses(),
        "vocabularies": render_vocabularies(), "relation_types": render_relation_types(),
        "sources": render_sources(), "concepts": render_concepts(),
        "archetypes": render_archetypes(), "relations": render_relations(),
        "claims": render_claims(), "invariants": render_invariants(),
        "counterexamples": render_counterexamples(), "canonical": render_canonical(),
        "history": render_history(), "gaps": render_gaps(), "policy": render_policy(),
    }


def test_blocks_appear_verbatim() -> None:
    text = CATALOG_MD.read_text(encoding="utf-8")
    assert [name for name, block in blocks().items() if block not in text] == []


def test_traceability_and_verification_are_stated() -> None:
    text = CATALOG_MD.read_text(encoding="utf-8")
    assert "#796 → #783 → #779" in text
    assert "tests/unit/sose/examples/test_organization_reference_catalog.py" in text
    assert "tests/unit/sose/examples/test_organization_reference_catalog_docs.py" in text


def test_relative_links_resolve() -> None:
    for target in re.findall(r"\]\(([^)#:]+)\)", CATALOG_MD.read_text(encoding="utf-8")):
        assert (CATALOG_MD.parent / target).exists(), target


def test_the_index_lists_the_catalog() -> None:
    readme = (DOCS / "README.md").read_text(encoding="utf-8")
    assert f"]({CATALOG_MD.name})" in readme and f"]({CATALOG_JSON.name})" in readme
