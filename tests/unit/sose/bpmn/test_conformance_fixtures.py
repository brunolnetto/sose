"""Reproducible BPMN conformance fixtures and diagram/doc/code consistency (#924).

``tests/fixtures/bpmn/conformance/expected.json`` pins what ``validate_collaboration``
reports for every committed fixture and for the two Trading Company pilots: the verdict,
and each finding by code, severity, element and a fragment of its message (never the full
text, so a rewording keeps the pin). One small fixture covers each diagnostic code.

The pilots are checked against the real registries, as the #923 tests do: the builtin
catalog and manifests and the real ``_registry`` of each scenario module, with components
from the canonical matrix. The scenario documents must agree with their diagrams, the
diagrams with the registries and the matrix, and each document records its diagram's
semantic fingerprint.

Nothing here writes a file: every check reads the committed documents, and
``test_fixtures_never_touch_the_committed_documents`` proves it.
"""
from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
from collections import Counter
from functools import cache
from pathlib import Path
from xml.etree import ElementTree

import pytest

from sose.composition import trading_company_customer, trading_company_replenishment
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import builtin_process_manifests
from sose.modeling.bpmn import (
    CODES,
    CONTRACT_MISMATCH,
    NOT_ADMITTED,
    VALID,
    WARNING,
    parse_collaboration,
    validate_collaboration,
)
from tests.unit.sose.bpmn.test_registry_resolution import (
    COMPONENTS,
    MATRIX,
    _audited_manifests,
    _consumers,
    _FixtureStub,
    matrix_pilot,
)

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = ROOT / "tests/fixtures/bpmn/conformance"
EXPECTED = FIXTURES / "expected.json"
SCENARIOS = ROOT / "docs/organizational/bpmn"
BPMN_NS = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
IMPLEMENTED = frozenset({"implemented_tested", "implemented_not_admitted"})
CYCLE = "cyclic organizational boundary requires liveness admission"

# scenario document stem -> (matrix composed flow, scenario module)
PILOTS = {
    "trading-company-customer-demand": ("trading_customer", trading_company_customer),
    "trading-company-replenishment": ("trading_replenishment", trading_company_replenishment),
}


# ----------------------------------------------------------------------- registries


def _fixture_registries(manifests) -> dict:
    return {"components": COMPONENTS, "catalog": builtin_catalog(), "manifests": manifests,
            "consumers": _consumers(), "wire_aliases": {}}


def _pilot_registries(flow_id: str) -> dict:
    module = next(m for f, m in PILOTS.values() if f == flow_id)
    _document, components, flow = matrix_pilot(flow_id)
    return {"components": components, "catalog": builtin_catalog(),
            "manifests": builtin_process_manifests(),
            "consumers": module._registry(_FixtureStub(), owner_id="owner:pilot"),
            "wire_aliases": flow["boundary_domain_aliases"]}


REGISTRIES = {
    # WF -> WM with the test-fixture attestation of warehouse_management ingress
    # (ADR-0008: a fixture, not a promotion) and one exact handler.
    "attested": lambda: _fixture_registries(_audited_manifests()),
    # The same, with the shipped manifests: the reservation is not attested.
    "shipped": lambda: _fixture_registries(builtin_process_manifests()),
    "trading_customer": lambda: _pilot_registries("trading_customer"),
    "trading_replenishment": lambda: _pilot_registries("trading_replenishment"),
}


@cache
def _cases() -> tuple[dict, ...]:
    return tuple(json.loads(EXPECTED.read_text(encoding="utf-8"))["cases"])


def _case(path: str) -> dict:
    return next(c for c in _cases() if c["file"] == path)


def _validate(case: dict):
    return validate_collaboration((ROOT / case["file"]).read_bytes(),
                                  **REGISTRIES[case["registries"]]())


def _scenario(stem: str) -> dict:
    return _case(f"docs/organizational/bpmn/{stem}.bpmn")


# --------------------------------------------------------------------- pinned results


def _unmatched(expected: list[dict], diagnostics) -> list[dict]:
    """Expected findings no distinct actual diagnostic matches (code, element, fragment)."""
    pool = list(diagnostics)
    missing = []
    for want in expected:
        match = next((d for d in pool if (d.code, d.severity, d.element_id)
                      == (want["code"], want["severity"], want["element"])
                      and want["message"] in d.message), None)
        if match is None:
            missing.append(want)
        else:
            pool.remove(match)
    return missing


@pytest.mark.parametrize("path", [c["file"] for c in _cases()])
def test_each_file_reproduces_its_pinned_result(path: str) -> None:
    case = _case(path)
    result = _validate(case)
    hint = (f"{path} no longer reproduces {EXPECTED.relative_to(ROOT)}; if the change is "
            f"legitimate, update the pin (and the scenario document) in the same PR")
    assert result.verdict == case["verdict"], hint
    found = Counter((d.code, d.severity, d.element_id) for d in result.diagnostics)
    pinned = Counter((w["code"], w["severity"], w["element"]) for w in case["diagnostics"])
    assert found == pinned, f"{hint}: {sorted(result.diagnostics, key=str)}"
    assert _unmatched(case["diagnostics"], result.diagnostics) == [], hint


def test_every_diagnostic_code_has_a_fixture() -> None:
    fixtures = [c for c in _cases() if c["file"].startswith("tests/fixtures/")]
    covered = {d["code"] for c in fixtures for d in c["diagnostics"]}
    assert covered == set(CODES)
    assert {c["verdict"] for c in fixtures} == {VALID, "INVALID"}
    for case in fixtures:  # each fixture is named after the code it is about
        stem = Path(case["file"]).stem
        if stem != "valid":
            assert any(stem.startswith(d["code"].lower()) for d in case["diagnostics"]), stem


def test_every_committed_fixture_is_pinned() -> None:
    pinned = {c["file"] for c in _cases()}
    committed = {p.relative_to(ROOT).as_posix() for p in FIXTURES.glob("*.bpmn")}
    scenarios = {p.relative_to(ROOT).as_posix() for p in SCENARIOS.glob("*.bpmn")}
    assert pinned == committed | scenarios
    assert {c["registries"] for c in _cases()} <= set(REGISTRIES)


def test_pilots_pin_the_causes_of_not_admitted() -> None:
    customer = _validate(_scenario("trading-company-customer-demand"))
    refused = {(d.code, d.element_id, d.message) for d in customer.diagnostics}
    cycles = {e for c, e, m in refused if c == NOT_ADMITTED and CYCLE in m}
    assert cycles == {"A2", "A3", "A4", "A5", "A6", "A7", "A8"}  # O2C->WF->Logistics, WF<->WM
    assert any(c == CONTRACT_MISMATCH and e == "A3" and "not v2" in m for c, e, m in refused)
    # #964: Order to Cash registers its charts; its flows are refused for the missing
    # egress manifest instead, and its participant is admissible.
    assert not any(e == "P_order_to_cash" for _, e, _ in refused)
    assert {e for c, e, m in refused if c == NOT_ADMITTED
            and "missing egress manifest for order_to_cash" in m} == {"A2", "A3"}

    replenishment = _validate(_scenario("trading-company-replenishment"))
    alias = {d.element_id: d.message for d in replenishment.diagnostics
             if d.code == CONTRACT_MISMATCH and "wire domain alias" in d.message}
    assert set(alias) == {"B1", "B5", "B6"}
    assert all("procure_to_pay" in m and "p2p" in m for m in alias.values())
    assert {d.element_id for d in replenishment.diagnostics if CYCLE in d.message} == {
        "B1", "B5"}
    assert customer.verdict == replenishment.verdict == "INVALID"


@pytest.mark.parametrize("path", [c["file"] for c in _cases()])
def test_validation_is_deterministic(path: str) -> None:
    case = _case(path)
    first, second = _validate(case), _validate(case)
    assert first == second
    document = (ROOT / path).read_bytes()
    assert parse_collaboration(document).fingerprint == parse_collaboration(document).fingerprint


# --------------------------------------------------- scenario documents and diagrams


def _markdown(stem: str) -> str:
    return (SCENARIOS / f"{stem}.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start:end if end != -1 else None]


def _rows(section: str) -> list[list[str]]:
    lines = [line for line in section.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def _ticked(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def _model(stem: str):
    result = parse_collaboration((SCENARIOS / f"{stem}.bpmn").read_bytes())
    assert result.ok, result.diagnostics
    return result.model


def _documentation(stem: str) -> dict[str, str]:
    """Element id -> its ``bpmn:documentation`` text, read from the committed file."""
    root = ElementTree.fromstring((SCENARIOS / f"{stem}.bpmn").read_bytes())
    return {element.get("id"): doc.text or "" for element in root.iter()
            for doc in element.findall(f"{BPMN_NS}documentation")}


def _row_id(documentation: str) -> str:
    match = re.match(r"([AB]\d+)[.:]", documentation)
    assert match, documentation
    return match.group(1)


@pytest.mark.parametrize("stem", sorted(PILOTS))
def test_classification_table_agrees_with_the_diagram(stem: str) -> None:
    rows = {row[0]: row for row in _rows(_section(_markdown(stem), "Classification"))}
    docs = _documentation(stem)
    flows = _model(stem).message_flows
    drawn = set()
    for flow in flows:
        row_id = _row_id(docs[flow.element_id])
        assert row_id in rows, f"{flow.element_id}: no row {row_id} in {stem}.md"
        drawn.add(row_id)
        _, _, contract, klass, *_ = rows[row_id]
        if flow.binding is not None:
            binding = flow.binding
            assert f"{binding.contract_name}.v{binding.contract_version}" in _ticked(contract)
            assert binding.evidence in _ticked(klass), (row_id, klass)
        else:
            assert contract == "—", row_id
            stated = re.search(r"Classification: (\w+)", docs[flow.element_id]).group(1)
            assert klass.startswith(stated), (row_id, klass, stated)
    documented = {_row_id(text) for text in docs.values() if re.match(r"[AB]\d+[.:]", text)}
    for row_id, row in rows.items():
        assert row_id in documented, f"row {row_id} names nothing in {stem}.bpmn"
        if row_id not in drawn:  # a task or a timer, not a boundary message
            assert not any(re.search(r"\.v\d+$", t) for t in _ticked(row[2])), row_id


def _handlers(consumers, aliases) -> set[tuple[str, str, str, int]]:
    """The registry's handlers in catalog domains (``_handlers`` has no public reader)."""
    def catalog(domain):
        return aliases.get(domain, domain)
    return {(catalog(src), catalog(dst), name, version)
            for src, dst, name, version in consumers._handlers}


def _bound(stem: str) -> dict[str, tuple[str, str, str, int, str]]:
    """Flow id -> (producer domain, consumer domain, contract, version, evidence)."""
    model = _model(stem)
    domain = {p.element_id: p.component.domain for p in model.participants
              if p.component is not None}
    return {f.element_id: (domain[f.source_ref], domain[f.target_ref],
                           f.binding.contract_name, f.binding.contract_version,
                           f.binding.evidence)
            for f in model.message_flows if f.binding is not None}


def _manifest_contracts() -> set[str]:
    return {c for m in builtin_process_manifests().values()
            for c in (*m.ingress_contracts, *m.egress_contracts)}


@pytest.mark.parametrize("stem", sorted(PILOTS))
def test_diagram_contracts_match_the_registries_and_the_matrix(stem: str) -> None:
    flow_id, _module = PILOTS[stem]
    registries = _pilot_registries(flow_id)
    handlers = _handlers(registries["consumers"], registries["wire_aliases"])
    bound = _bound(stem)
    implemented = {b[:4] for b in bound.values() if b[4] in IMPLEMENTED}
    # Every contract cited as implemented is registered at that version, between those
    # domains; and every registered handler is drawn (drift in either direction fails).
    assert implemented == handlers, (
        f"{stem}.bpmn and the {flow_id} registry diverge: "
        f"drawn only {sorted(implemented - handlers)}, registered only "
        f"{sorted(handlers - implemented)}")
    # A contract classified documented or hypothetical is known to no registry or manifest:
    # once one is implemented, its classification must change.
    for flow, (src, dst, name, version, evidence) in bound.items():
        if evidence not in IMPLEMENTED:
            assert not any(h[2:] == (name, version) for h in handlers), flow
            assert f"{name}.v{version}" not in _manifest_contracts(), flow
    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    composed = next(f for f in matrix["composed_flows"] if f["id"] == flow_id)
    components = {c.component_id: c.domain for c in registries["components"]}
    registered = {(components[e["producer"]], components[e["consumer"]], e["contract_name"],
                   e["contract_version"]) for e in composed["boundary_registrations"]}
    assert implemented == registered


@pytest.mark.parametrize("stem", sorted(PILOTS))
def test_expected_result_table_agrees_with_the_pin(stem: str) -> None:
    documented = set()
    for row in _rows(_section(_markdown(stem), "Expected validation result")):
        severity = WARNING if "(warning)" in row[1] else "error"
        documented |= {(e, _ticked(row[1])[0], severity) for e in _ticked(row[0])}
    pinned = {(d["element"], d["code"], d["severity"])
              for d in _scenario(stem)["diagnostics"]}
    assert documented == pinned, (
        f"{stem}.md 'Expected validation result' disagrees with {EXPECTED.relative_to(ROOT)}")


# ------------------------------------------------------------------------ fingerprint


def _recorded_fingerprint(stem: str) -> str:
    match = re.search(r"\*\*Semantic fingerprint:\*\* `(sha256:[0-9a-f]{64})`", _markdown(stem))
    assert match, f"{stem}.md records no semantic fingerprint"
    return match.group(1)


@pytest.mark.parametrize("stem", sorted(PILOTS))
def test_document_records_the_diagram_fingerprint(stem: str) -> None:
    actual = parse_collaboration((SCENARIOS / f"{stem}.bpmn").read_bytes()).fingerprint
    assert actual == _recorded_fingerprint(stem), (
        f"the semantic fingerprint of {stem}.bpmn is {actual}. A layout-only edit keeps it, "
        f"so this edit changed the model: update the value recorded in {stem}.md and check "
        f"its classification and expected-result tables against the diagram")


def test_layout_edits_keep_the_fingerprint_and_semantic_edits_change_it() -> None:
    text = (SCENARIOS / "trading-company-replenishment.bpmn").read_text(encoding="utf-8")
    recorded = _recorded_fingerprint("trading-company-replenishment")
    bounds = re.search(r'<dc:Bounds x="(\d+)"', text)
    moved = text.replace(bounds.group(0), f'<dc:Bounds x="{int(bounds.group(1)) + 40}"', 1)
    reindented = moved.replace("\n    ", "\n      ")
    assert parse_collaboration(reindented.encode()).fingerprint == recorded
    renamed = text.replace('name="Replenishment requested"', 'name="Replenishment asked"', 1)
    assert renamed != text
    assert parse_collaboration(renamed.encode()).fingerprint != recorded


# ----------------------------------------------------------------- read-only proof


def _committed() -> list[Path]:
    return sorted([*FIXTURES.iterdir(), *SCENARIOS.iterdir()])


def _git_status() -> str | None:
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        return None
    return subprocess.run(
        [git, "status", "--porcelain", "--untracked-files=all", "--",
         str(FIXTURES.relative_to(ROOT)), str(SCENARIOS.relative_to(ROOT))],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout


def test_fixtures_never_touch_the_committed_documents() -> None:
    before = ({p: p.read_bytes() for p in _committed()}, _git_status())
    for case in _cases():
        _validate(case)
    checks = [test_layout_edits_keep_the_fingerprint_and_semantic_edits_change_it]
    for stem in PILOTS:
        checks += [lambda s=stem, check=check: check(s) for check in (
            test_classification_table_agrees_with_the_diagram,
            test_diagram_contracts_match_the_registries_and_the_matrix,
            test_expected_result_table_agrees_with_the_pin,
            test_document_records_the_diagram_fingerprint)]
    for check in checks:  # their verdicts are their own tests'; only writes matter here
        with contextlib.suppress(AssertionError):
            check()
    assert ({p: p.read_bytes() for p in _committed()}, _git_status()) == before
