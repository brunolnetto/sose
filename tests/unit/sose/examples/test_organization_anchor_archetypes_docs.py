"""Keep the #790 anchor-archetype Markdown twin in sync with its JSON.

Every table and generated list of docs/architecture/organization-anchor-archetypes.md
is rendered here from organization-anchor-archetypes.v1.json and must appear
verbatim in the Markdown, so a property, boundary, falsifier, coverage cell or
Trading Company claim cannot drift between the two. The coverage matrix is derived
from the cards, never written by hand.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SELECTION_JSON = ROOT / "docs/architecture/organization-anchor-archetypes.v1.json"
SELECTION_MD = ROOT / "docs/architecture/organization-anchor-archetypes.md"
POLE_LABEL = {"high": "alto", "low": "baixo"}


@cache
def _selection() -> dict:
    return json.loads(SELECTION_JSON.read_text(encoding="utf-8"))


@cache
def _markdown() -> str:
    return SELECTION_MD.read_text(encoding="utf-8")


def _code(items: list) -> str:
    return ", ".join(f"`{item}`" for item in items) or "—"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def _name(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def render_criteria() -> str:
    return _table(["ID", "Critério", "Enunciado", "Invariantes"], [
        [c["id"], f"{c['label']} (`{c['key']}`)", c["statement"], _code(c["enforced_by"])]
        for c in _selection()["criteria"]
    ])


def render_candidates() -> str:
    return _table(["ID", "Candidato", "Quadrante sugerido", "Decisão", "Justificativa"], [
        [c["id"], c["candidate"], f"`{_name(c['suggested_quadrant'])}`", f"`{c['decision']}`",
         c["rationale"]]
        for c in _selection()["candidates"]
    ])


def _instance(i: dict) -> list[str]:
    org = f"`{_name(i['matrix_organization'])}`" if i["matrix_organization"] else "—"
    return [f"`{i['id']}`", i["label"], org, f"`{i['status']}`", i["condition"]]


def render_card(card: dict) -> str:
    witnesses = ", ".join(f"`{w['example']}` → `{w['assessment']}`" for w in card["witnesses"])
    evidence = card["external_evidence"]
    rights = _code(card["decision_rights_illustration"])
    source = (f"recomendação `{evidence['recommendation']}`, mapeamento `{evidence['mapping']}`, "
              f"fonte `{evidence['source']}` (`{evidence['claim_gate']}`; {evidence['caveat']}).")
    parts = [
        f"- **Quadrante:** `{card['quadrant']}`",
        f"- **Ficha:** {card['label']}. {card['summary']}",
        f"- **Testemunhas (leitura derivada pelo #788):** {witnesses}",
        f"- **Domínios SOSE:** {_code([_name(d) for d in card['sose_domains']])}",
        f"- **Estrutura característica (não definidora, #787):** {_code(card['characteristic_structure'])}",
        f"- **Direitos de decisão ilustrativos (não definidores, #789):** {rights}",
        f"- **Evidência externa:** {source}",
        "",
        _table(["ID", "Faceta", "Polo", "Observáveis", "Propriedade definidora"], [
            [p["id"], f"`{_name(p['facet'])}`", POLE_LABEL[p["pole"]],
             _code([_name(o) for o in p["observables"]]), p["statement"]]
            for p in card["defining_properties"]
        ]),
        "",
        _table(["ID", "Dimensão invertida", "Leitura", "Fronteira de exclusão"], [
            [b["id"], f"`{_name(b['flip'])}`", f"`{_name(b['reading'])}`", b["statement"]]
            for b in card["exclusion_boundaries"]
        ]),
        "",
        _table(["ID", "Propriedade", "Leitura", "Falsificador"], [
            [f["id"], f["property"], f"`{f['reading']}`", f["statement"]]
            for f in card["falsifiers"]
        ]),
        "",
        _table(["Instância", "Rótulo", "Matriz", "Status", "Condição"],
               [_instance(i) for i in card["illustrative_instances"]]),
    ]
    return "\n".join(parts)


def render_coverage() -> str:
    cards = _selection()["archetypes"]
    order = [f["id"] for f in json.loads(
        (ROOT / _selection()["pins"]["operating_model"]["path"]).read_text(encoding="utf-8")
    )["facets"]]
    cells = {(_name(p["facet"]), c["id"]): POLE_LABEL[p["pole"]]
             for c in cards for p in c["defining_properties"]}
    used = [f for f in order if any((f, c["id"]) in cells for c in cards)]
    return _table(["Faceta"] + [f"`{_name(c['quadrant'])}`" for c in cards], [
        [f"`{f}`"] + [cells.get((f, c["id"]), "—") for c in cards] for f in used
    ])


def render_trading_company() -> str:
    tc = _selection()["trading_company"]
    demonstrated = _table(["ID", "Propriedade", "Polo", "Observável", "Escopo", "Demonstração",
                           "Evidência"], [
        [i["id"], f"`{i['property']}`", POLE_LABEL.get(i["pole"], "—"),
         f"`{_name(i['observable'])}`" if i["observable"] else "—", i["scope"], i["statement"],
         "<br>".join(f"`{e}`" for e in i["evidence"])]
        for i in tc["demonstrated"]
    ])
    desired = _table(["ID", "Propriedade", "Polo", "O que falta", "Bloqueio"], [
        [i["id"], f"`{i['property']}`", POLE_LABEL.get(i["pole"], "—"), i["missing"],
         f"[{Path(i['blocked_by']).name}]({Path(i['blocked_by']).name})"]
        for i in tc["desired"]
    ])
    return demonstrated + "\n\n" + desired


def render_rationale() -> str:
    return "\n".join(f"- **{r['id']}.** {r['statement']} Referências: {_code(r['refs'])}."
                     for r in _selection()["non_industry_rationale"])


def render_dispositions() -> str:
    return _table(["Organização da matriz", "Disposição", "Âncora"], [
        [f"`{_name(d['organization'])}`", f"`{d['disposition']}`",
         f"`{d['anchor']}`" if d["anchor"] else "—"]
        for d in _selection()["matrix_dispositions"]
    ])


def _cases(key: str) -> str:
    return _table(["ID", "Caso", "Leitura SOSE", "Referências", "Seguimento"], [
        [c["id"], c["label"], c["statement"], _code(c["refs"]),
         f"#{c['follow_up']}" if c["follow_up"] else "—"]
        for c in _selection()[key]
    ])


def render_invariants() -> str:
    return _table(["Código", "Invariante"], [
        [f"`{i['code']}`", i["rule"]] for i in _selection()["invariants"]
    ])


def render_counterexamples() -> str:
    return _table(["Contraexemplo", "Viola", "Descrição"], [
        [f"`{c['id']}`", f"`{c['violates']}`", c["description"]]
        for c in _selection()["counterexamples"]
    ])


def render_gaps() -> str:
    return _table(["ID", "Lacuna"], [[g["id"], g["gap"]] for g in _selection()["gaps"]])


def render_policy() -> str:
    return "\n".join(f"- **`{k}`:** {v}" for k, v in _selection()["update_policy"].items())


def rendered_blocks() -> dict[str, str]:
    blocks = {
        "criteria": render_criteria(), "candidates": render_candidates(),
        "coverage": render_coverage(), "trading_company": render_trading_company(),
        "rationale": render_rationale(), "dispositions": render_dispositions(),
        "hybrids": _cases("hybrid_cases"), "uncovered": _cases("uncovered_cases"),
        "invariants": render_invariants(), "counterexamples": render_counterexamples(),
        "gaps": render_gaps(), "policy": render_policy(),
    }
    blocks.update({c["id"]: render_card(c) for c in _selection()["archetypes"]})
    return blocks


def test_every_generated_block_appears_verbatim_in_the_markdown() -> None:
    missing = [name for name, text in rendered_blocks().items() if text not in _markdown()]
    assert missing == []


def test_header_pins_and_traceability() -> None:
    text = _markdown()
    assert f"`{_selection()['selection_version']}`" in text
    for name, pin in _selection()["pins"].items():
        assert f"`{pin['path'].rsplit('/', 1)[1]}` `{pin['version']}`" in text, name
    assert "#790 → #782 → #779" in text


def test_card_headings_follow_the_json_order() -> None:
    headings = re.findall(r"^### 4\.\d+ `(\w+)`", _markdown(), re.MULTILINE)
    assert headings == [c["id"] for c in _selection()["archetypes"]]


def test_relative_links_resolve() -> None:
    for target in re.findall(r"\]\(([^)#:]+)\)", _markdown()):
        assert (SELECTION_MD.parent / target).exists(), target
