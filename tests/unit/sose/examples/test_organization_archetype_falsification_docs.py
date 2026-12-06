"""Keep the #795 falsification Markdown twin in sync with its JSON.

Every table of organization-archetype-falsification.md (scenarios, varied properties,
observations, expected observations per scenario, discrimination matrix, falsifiers,
verdicts, inconclusive criteria, cases, invariants, counterexamples, gaps and update policy)
is rendered here from organization-archetype-falsification.v1.json and must appear verbatim
in the Markdown, so an expectation, a matrix row or a verdict cannot drift between the two.
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DOCS = ROOT / "docs/architecture"
SCENARIOS_JSON = DOCS / "organization-archetype-falsification.v1.json"
SCENARIOS_MD = DOCS / "organization-archetype-falsification.md"


@cache
def _document() -> dict:
    return json.loads(SCENARIOS_JSON.read_text(encoding="utf-8"))


def _name(ref: str) -> str:
    return ref.rsplit(":", 1)[1]


def _code(items: list) -> str:
    return ", ".join(f"`{item}`" for item in items) or "—"


def _value(value: object) -> str:
    if isinstance(value, list):
        return _code(value)
    if isinstance(value, bool):
        return f"`{str(value).lower()}`"
    return "—" if value is None else f"`{value}`"


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def render_protocol() -> str:
    return "\n".join(f"- **{p['id']}.** {p['statement']}" for p in _document()["protocol"])


def render_scenarios() -> str:
    return _table(["Cenário", "Descrição", "Domínios SOSE (constantes)", "Unidades (constantes)",
                   "Escopo de processo (constante)"], [
        [f"`{s['id']}`", s["label"], _code([_name(d) for d in s["domain_collection"]]),
         _code(s["units"]), s["process_scope"]]
        for s in _document()["scenarios"]
    ])


def render_varied() -> str:
    return _table(["Propriedade que varia", "Registros", "Referências"], [
        [f"`{p['id']}`", "<br>".join(f"`{r}`" for r in p["records"]), _code(p["refs"])]
        for p in _document()["varied_properties"]
    ])


def render_observations() -> str:
    return _table(["Observação", "Grupo", "Derivação"], [
        [f"`{o['id']}`", f"`{o['group']}`", o["definition"]] for o in _document()["observations"]
    ])


def render_mechanisms() -> str:
    return _table(["Faceta de integração no polo alto", "Dependências que a sustentam"], [
        [f"`{facet}`", _code(kinds)]
        for facet, kinds in _document()["integration_mechanisms"].items()
    ])


def render_configurations(scenario: dict) -> str:
    return _table(["Configuração", "Arquétipo", "Âncora #790", "Avaliação principal",
                   "Organização"], [
        [f"`{c['id']}`", f"`{_name(c['archetype'])}`", f"`{_name(c['anchor'])}`",
         f"`{c['primary_assessment']}`", c["summary"]]
        for c in scenario["configurations"]
    ])


def render_expected(scenario: dict) -> str:
    configs = scenario["configurations"]
    rows = [[f"`{o['id']}`"] + [_value(c["expected"]["observations"][o["id"]]) for c in configs]
            for o in _document()["observations"]]
    rows.append(["veredito"] + [_value(c["expected"]["verdict"]) for c in configs])
    return _table(["Observação esperada"] + [f"`{_name(c['archetype'])}`" for c in configs], rows)


def render_matrix() -> str:
    return _table(["ID", "Par", "Polos que diferem", "Observações que diferem", "Leitura"], [
        [r["id"], " × ".join(f"`{_name(a)}`" for a in r["pair"]), f"`{r['poles_differ']}`",
         _code(r["differs_in"]), r["rationale"]]
        for r in _document()["discrimination_matrix"]
    ])


def render_falsifiers() -> str:
    counterexamples = _document()["counterexamples"]
    return _table(["ID", "Código", "Falsificador mínimo (#795)", "Verificação", "Contraexemplos"], [
        [f["id"], f"`{f['code']}`", f["statement"], f["check"],
         _code([c["id"] for c in counterexamples if c["violates"] == f["code"]])]
        for f in _document()["falsifiers"]
    ])


def render_claim_kinds() -> str:
    return _table(["Afirmação", "Base aceita", "Regra"], [
        [f"`{k['id']}`", _code(k["basis"]), k["rule"]] for k in _document()["claim_kinds"]
    ])


def render_verdicts() -> str:
    return _table(["Veredito", "Regra"], [[f"`{v['id']}`", v["rule"]]
                                          for v in _document()["verdicts"]])


def render_criteria() -> str:
    return _table(["Ordem", "Critério", "Veredito", "Quando", "Referências"], [
        [str(c["order"]), f"`{c['code']}`", f"`{c['verdict']}`", c["statement"], _code(c["refs"])]
        for c in sorted(_document()["criteria"], key=lambda c: c["order"])
    ])


def render_cases() -> str:
    return _table(["Caso", "Tipo", "Descrição", "Parece", "Veredito esperado", "Critério",
                   "Por quê", "Referências"], [
        [f"`{c['id']}`", f"`{c['kind']}`", c["label"],
         _value(_name(c["resembles"]) if c["resembles"] else None),
         _value(c["expected"]["verdict"]), _value(c["expected"]["criterion"]), c["statement"],
         _code(c["refs"])]
        for c in _document()["cases"]
    ])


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


def blocks() -> dict[str, str]:
    rendered = {
        "protocol": render_protocol(), "scenarios": render_scenarios(),
        "varied": render_varied(), "observations": render_observations(),
        "mechanisms": render_mechanisms(), "matrix": render_matrix(),
        "falsifiers": render_falsifiers(), "claim_kinds": render_claim_kinds(),
        "verdicts": render_verdicts(), "criteria": render_criteria(), "cases": render_cases(),
        "invariants": render_invariants(), "counterexamples": render_counterexamples(),
        "gaps": render_gaps(), "policy": render_policy(),
    }
    for scenario in _document()["scenarios"]:
        rendered[f"{scenario['id']}:configurations"] = render_configurations(scenario)
        rendered[f"{scenario['id']}:expected"] = render_expected(scenario)
    return rendered


# ----------------------------------------------------------------------------- tests


def test_blocks_appear_verbatim() -> None:
    text = SCENARIOS_MD.read_text(encoding="utf-8")
    assert [name for name, block in blocks().items() if block not in text] == []


def test_header_version_pins_and_traceability() -> None:
    text = SCENARIOS_MD.read_text(encoding="utf-8")
    assert f"`{_document()['scenarios_version']}`" in text
    for name, pin in _document()["pins"].items():
        assert f"`{pin['path'].rsplit('/', 1)[1]}` `{pin['version']}`" in text, name
    assert "#795 → #782 → #779" in text


def test_relative_links_resolve() -> None:
    for target in re.findall(r"\]\(([^)#:]+)\)", SCENARIOS_MD.read_text(encoding="utf-8")):
        assert (SCENARIOS_MD.parent / target).exists(), target
