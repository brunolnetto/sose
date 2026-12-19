"""The admission bridge, the equivalence test and the pilot's real state (#923, PR 2).

``validate_collaboration`` may report ``VALID`` only when ``validate_organization_admission``
accepts the candidate built from the same file (#914 §6). The equivalence test checks that
in both directions over a generated corpus. Manifest attestations added here are test
fixtures, not promotions (ADR-0008): no shipped manifest changes.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import replace
from pathlib import Path

import pytest

from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import ProcessComponent
from sose.composition.organization_admission import validate_organization_admission
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import ProcessEvidence, builtin_process_manifests
from sose.modeling.bpmn import (
    CONTRACT_MISMATCH,
    ERROR,
    INVALID,
    INVALID_BPMN,
    NOT_ADMITTED,
    UNRESOLVED_COMPONENT,
    VALID,
    WARNING,
    validate_collaboration,
)
from sose.modeling.bpmn.admission import candidate, definition
from sose.modeling.bpmn.parser import parse_collaboration
from tests.unit.sose.bpmn.test_registry_resolution import (
    COMPONENTS,
    RESERVE,
    WF,
    WM,
    _audited_manifests,
    _consumers,
    _document,
    _flow,
    _GuardedCatalog,
    _participant,
    _process,
)

ROOT = Path(__file__).resolve().parents[4]
MATRIX = ROOT / "docs/architecture/canonical-domain-organization-matrix.v1.json"
RESERVED = "warehouse.inventory_reserved"
PAIR = [_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse")]
PAIR_PROCESSES = [_process("P_WF"), _process("P_WM")]


def _cycle_manifests():
    """WF -> WM reservation and WM -> WF reserved, both attested on both sides."""
    manifests = _audited_manifests()
    original = manifests["warehouse_management"]
    paths = ("src/sose/composition/trading_company_customer.py",
             "tests/integration/sose/composition/test_pc6_two_real_customer_paths.py")
    provenance = dict(original.evidence_sources)
    provenance[ProcessEvidence.EGRESS_CONTRACTS] = paths
    manifests["warehouse_management"] = replace(
        original,
        evidence=original.evidence | {ProcessEvidence.EGRESS_CONTRACTS},
        egress_contracts=frozenset({f"{RESERVED}.v1"}),
        evidence_sources=provenance,
        contract_provenance=(*original.contract_provenance,
                             ("egress", f"{RESERVED}.v1", paths)),
    )
    return manifests


def _both_ways() -> BoundaryConsumerRegistry:
    consumers = _consumers()
    consumers.register(source_domain="warehouse_management",
                       destination_domain="warehouse_fulfillment", contract_name=RESERVED,
                       contract_version=1, handler=lambda _message, _uow: "placeholder")
    return consumers


def _validate(document: bytes, *, components=COMPONENTS, catalog=None, manifests=None,
              consumers=None):
    return validate_collaboration(
        document, components=components,
        catalog=builtin_catalog() if catalog is None else catalog,
        manifests=_audited_manifests() if manifests is None else manifests,
        consumers=_consumers() if consumers is None else consumers,
    )


def _doc(flows, participants=None, processes=None) -> bytes:
    return _document(participants or PAIR, flows, processes or PAIR_PROCESSES)


def _found(result) -> set[tuple[str, str, str]]:
    return {(d.code, d.severity, d.element_id) for d in result.diagnostics}


# ----------------------------------------------------------------------------- verdicts


def test_attested_fixture_is_valid() -> None:
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")]))
    assert result.verdict == VALID and result.valid and result.diagnostics == ()


def test_unparseable_file_is_invalid_without_admission() -> None:
    result = _validate(b"<broken")
    assert result.verdict == INVALID
    assert {d.code for d in result.diagnostics} == {INVALID_BPMN}


def test_unattested_flow_is_not_admitted_with_admission_message() -> None:
    flow = _flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")
    result = _validate(_doc([flow]), manifests=builtin_process_manifests())
    (refusal,) = result.diagnostics
    assert (refusal.code, refusal.element_id) == (NOT_ADMITTED, "MF")
    assert refusal.message == f"missing ingress manifest for warehouse_management: {RESERVE}.v1"
    assert result.verdict == INVALID


def test_component_refused_alone_is_not_admitted_on_its_participant() -> None:
    components = (WF, replace(WM, process_version=2))
    result = _validate(_doc([]), components=components)
    assert (NOT_ADMITTED, ERROR, "P_WM") in _found(result)
    assert any("process_version" in d.message for d in result.diagnostics)


def test_cycle_is_not_admitted_on_the_collaboration() -> None:
    flows = [_flow("MF", "P_WF", "P_WM"), _flow("MF_back", "P_WM", "P_WF", contract=RESERVED)]
    result = _validate(_doc(flows), manifests=_cycle_manifests(), consumers=_both_ways())
    assert _found(result) == {(NOT_ADMITTED, ERROR, "C")}
    assert result.diagnostics[0].message == (
        "cyclic organizational boundary requires liveness admission")


def test_each_half_of_the_cycle_is_admissible_alone() -> None:
    for flows in ([_flow("MF", "P_WF", "P_WM")],
                  [_flow("MF_back", "P_WM", "P_WF", contract=RESERVED)]):
        result = _validate(_doc(flows), manifests=_cycle_manifests(), consumers=_both_ways())
        assert result.valid, result.diagnostics


def test_no_internal_participant_is_not_admitted() -> None:
    result = _validate(_doc([], participants=[_participant("P_C", None)], processes=[]))
    assert _found(result) == {(NOT_ADMITTED, ERROR, "C")}
    assert "at least one process component" in result.diagnostics[0].message


def test_hypothetical_flow_is_reported_and_left_out_of_admission() -> None:
    flows = [_flow("MF", "P_WF", "P_WM"),
             _flow("MF_h", "P_WM", "P_WF", contract=RESERVED, evidence="hypothetical")]
    result = _validate(_doc(flows))
    assert result.valid
    assert _found(result) == {("INCOMPLETE_EVIDENCE", WARNING, "MF_h")}


def test_resolution_error_keeps_the_element_out_of_the_candidate() -> None:
    flows = [_flow("MF", "P_WF", "P_WM", version=2)]
    result = _validate(_doc(flows))
    assert CONTRACT_MISMATCH in {d.code for d in result.diagnostics}
    assert NOT_ADMITTED not in {d.code for d in result.diagnostics}
    assert result.verdict == INVALID


def test_undeclared_component_is_unresolved_not_admitted() -> None:
    participants = [_participant("P_WF", "fulfillment"), _participant("P_WM", "nobody")]
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")], participants=participants))
    codes = {d.code for d in result.diagnostics}
    assert UNRESOLVED_COMPONENT in codes and result.verdict == INVALID


def test_validation_has_no_side_effects() -> None:
    catalog = _GuardedCatalog()
    manifests = _audited_manifests()
    consumers = _consumers()
    before = (dict(manifests), consumers.contracts_for("warehouse_management"))
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")]), catalog=catalog,
                       manifests=manifests, consumers=consumers)
    assert result.valid
    assert set(catalog.asked) == {"warehouse_fulfillment", "warehouse_management"}
    assert (dict(manifests), consumers.contracts_for("warehouse_management")) == before


# ------------------------------------------------------------------------- equivalence


FLOW_CHOICES = {
    "none": [],
    "reserve": [_flow("MF", "P_WF", "P_WM")],
    "reserve-v2": [_flow("MF", "P_WF", "P_WM", version=2)],
    "reserve-not-admitted": [_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")],
    "back": [_flow("MF_back", "P_WM", "P_WF", contract=RESERVED,
                   evidence="implemented_not_admitted")],
    "cycle": [_flow("MF", "P_WF", "P_WM"),
              _flow("MF_back", "P_WM", "P_WF", contract=RESERVED)],
    "hypothetical": [_flow("MF", "P_WF", "P_WM", evidence="hypothetical")],
}
MANIFEST_CHOICES = {
    "builtin": builtin_process_manifests,
    "audited": _audited_manifests,
    "cycle": _cycle_manifests,
}
CONSUMER_CHOICES = {
    "none": BoundaryConsumerRegistry,
    "exact": _consumers,
    "destination-only": lambda: _consumers(source=None),
    "both-ways": _both_ways,
}
COMPONENT_CHOICES = {
    "declared": COMPONENTS,
    "wm-v2": (WF, replace(WM, process_version=2)),
    "wm-unregistered-chart": (WF, replace(WM, statechart_types=("NotAChart",))),
    "wm-same-domain": (WF, replace(WM, domain="warehouse_fulfillment")),
}
CORPUS = list(itertools.product(FLOW_CHOICES, MANIFEST_CHOICES, CONSUMER_CHOICES,
                                COMPONENT_CHOICES))


def _admission_accepts(document: bytes, components, manifests, consumers) -> bool:
    model = parse_collaboration(document).model
    declared = {c.component_id: c for c in components}
    cand = candidate(model, declared)
    try:
        validate_organization_admission(
            definition(cand, {c.component_id: c for c in cand.components.values()}.values(),
                       cand.boundaries.values()),
            catalog=builtin_catalog(), manifests=manifests, consumers=consumers)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize(("flows", "manifests", "consumers", "components"), CORPUS,
                         ids=["/".join(case) for case in CORPUS])
def test_valid_if_and_only_if_admission_accepts(flows, manifests, consumers, components) -> None:
    document = _doc(FLOW_CHOICES[flows])
    built_manifests = MANIFEST_CHOICES[manifests]()
    built_consumers = CONSUMER_CHOICES[consumers]()
    chosen = COMPONENT_CHOICES[components]
    result = _validate(document, components=chosen, manifests=built_manifests,
                       consumers=built_consumers)
    accepted = _admission_accepts(document, chosen, built_manifests, built_consumers)
    if result.valid:
        assert accepted
    if not accepted:
        assert not result.valid


def test_the_corpus_reaches_both_verdicts() -> None:
    verdicts = set()
    for flows, manifests, consumers, components in CORPUS:
        verdicts.add(_validate(_doc(FLOW_CHOICES[flows]),
                               components=COMPONENT_CHOICES[components],
                               manifests=MANIFEST_CHOICES[manifests](),
                               consumers=CONSUMER_CHOICES[consumers]()).verdict)
    assert verdicts == {VALID, INVALID}


# ------------------------------------------------------------------------ pilot state


class _FixtureStub:
    """Stands in for pilot fixtures: the registry is built, never dispatched."""

    def __getattr__(self, name: str) -> _FixtureStub:
        return self


def _chart(catalog, domain: str) -> str:
    """A registered chart of ``domain``; a placeholder where the domain registers none.

    Several Trading Company domains register no StateChart factory today, so admission
    refuses their components: that refusal is part of the real state this test pins.
    """
    entries = catalog.get(domain).registered_entity_types
    return entries[0].chart_factory.__name__ if entries else f"{domain}_unregistered_chart"


def _pilot():
    from sose.composition import trading_company_customer

    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    organization = next(o for o in matrix["organizations"] if o["id"] == "trading_company")
    flow = next(f for f in matrix["composed_flows"] if f["id"] == "trading_customer")
    # The matrix leaves owners unbound ("unbound_template") and names no StateChart. One
    # owner per component and the chart choice below are assumptions of this test, not
    # values read from an OrganizationDefinition.
    catalog = builtin_catalog()
    components = tuple(
        ProcessComponent(
            component_id=c["component_id"], domain=c["domain"],
            owner_id=f"owner:{c['component_id']}",
            statechart_types=(_chart(catalog, c["domain"]),),
        )
        for c in organization["process_components"]
    )
    used = {e[k] for e in flow["boundary_registrations"] for k in ("producer", "consumer")}
    participants = [_participant(f"P_{c.component_id}", c.component_id)
                    for c in components if c.component_id in used]
    flows = [
        _flow(f"MF_{i}", f"P_{e['producer']}", f"P_{e['consumer']}",
              contract=e["contract_name"], version=e["contract_version"],
              evidence="implemented_not_admitted")
        for i, e in enumerate(flow["boundary_registrations"])
    ]
    processes = [_process(f"P_{c.component_id}") for c in components if c.component_id in used]
    consumers = trading_company_customer._registry(_FixtureStub(), owner_id="owner:pilot")
    return _document(participants, flows, processes), components, consumers, flow


def test_customer_pilot_reproduces_the_real_state() -> None:
    document, components, consumers, flow = _pilot()
    result = _validate(document, components=components,
                       manifests=builtin_process_manifests(), consumers=consumers)
    by_element = {}
    for diagnostic in result.diagnostics:
        by_element.setdefault(diagnostic.element_id, set()).add(diagnostic.code)

    assert result.verdict == INVALID
    registrations = flow["boundary_registrations"]
    v2 = next(i for i, e in enumerate(registrations) if e["contract_version"] == 2)
    assert CONTRACT_MISMATCH in by_element[f"MF_{v2}"]
    for i, _ in enumerate(registrations):
        if i != v2:
            assert NOT_ADMITTED in by_element.get(f"MF_{i}", set()), i
    cycle = [d for d in result.diagnostics if d.element_id == "C"]
    assert [d.message for d in cycle] == [
        "cyclic organizational boundary requires liveness admission"]
    unregistered = [d for d in result.diagnostics
                    if d.code == NOT_ADMITTED and d.element_id == "P_order_to_cash"]
    assert [d.message for d in unregistered] == [
        "unregistered StateChart for order_to_cash: ['order_to_cash_unregistered_chart']"]
    for admissible in ("P_warehouse_fulfillment", "P_warehouse_management"):
        assert NOT_ADMITTED not in by_element.get(admissible, set()), admissible
