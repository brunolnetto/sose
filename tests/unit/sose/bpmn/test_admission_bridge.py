"""The admission bridge, the equivalence test and the pilot's real state (#923, PR 2).

``validate_collaboration`` may report ``VALID`` only when ``validate_organization_admission``
accepts the candidate built from the same file (#914 §6). The equivalence test checks that
in both directions over a generated corpus. Manifest attestations added here are test
fixtures, not promotions (ADR-0008): no shipped manifest changes.
"""
from __future__ import annotations

import itertools
from dataclasses import replace
from types import MappingProxyType

import pytest

from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import (
    BoundaryBinding,
    OrganizationDefinition,
    ProcessComponent,
)
from sose.composition.organization_admission import validate_organization_admission
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import ProcessEvidence, builtin_process_manifests
from sose.modeling.bpmn import (
    CONTRACT_MISMATCH,
    ERROR,
    INCOMPLETE_EVIDENCE,
    INVALID,
    INVALID_BPMN,
    NOT_ADMITTED,
    UNRESOLVED_COMPONENT,
    VALID,
    WARNING,
    validate_collaboration,
)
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
    matrix_pilot,
    replenishment_pilot,
)

NO_ALIASES = MappingProxyType({})
CYCLE = "cyclic organizational boundary requires liveness admission"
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
              consumers=None, wire_aliases=NO_ALIASES):
    return validate_collaboration(
        document, components=components,
        catalog=builtin_catalog() if catalog is None else catalog,
        manifests=_audited_manifests() if manifests is None else manifests,
        consumers=_consumers() if consumers is None else consumers,
        wire_aliases=wire_aliases,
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


def test_cycle_is_not_admitted_on_each_flow_naming_the_cycle() -> None:
    flows = [_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted"),
             _flow("MF_back", "P_WM", "P_WF", contract=RESERVED,
                   evidence="implemented_not_admitted")]
    result = _validate(_doc(flows), manifests=_cycle_manifests(), consumers=_both_ways())
    assert {(d.code, d.element_id, d.message) for d in result.diagnostics} == {
        (NOT_ADMITTED, "MF",
         f"{CYCLE}: cycle fulfillment -> warehouse -> fulfillment (flows MF, MF_back)"),
        (NOT_ADMITTED, "MF_back",
         f"{CYCLE}: cycle warehouse -> fulfillment -> warehouse (flows MF, MF_back)"),
    }
    assert result.verdict == INVALID


def test_only_the_flows_of_a_cycle_carry_it() -> None:
    # fulfillment -> warehouse -> logistics -> fulfillment, plus an acyclic flow to p2p.
    extra = (ProcessComponent(component_id="logistics", domain="logistics",
                              owner_id="owner:logistics", statechart_types=("ShipmentChart",)),
             ProcessComponent(component_id="p2p", domain="p2p", owner_id="owner:p2p",
                              statechart_types=("PurchaseOrderChart",)))
    participants = [*PAIR, _participant("P_L", "logistics"), _participant("P_P", "p2p")]
    processes = [*PAIR_PROCESSES, _process("P_L"), _process("P_P")]
    flows = [_flow("F1", "P_WF", "P_WM"), _flow("F2", "P_WM", "P_L", contract=RESERVED),
             _flow("F3", "P_L", "P_WF", contract="logistics.delivery_completed"),
             _flow("F4", "P_WM", "P_P", contract="warehouse.replenishment_requested")]
    result = _validate(_doc(flows, participants, processes), components=(*COMPONENTS, *extra))
    cycle = {d.element_id: d.message for d in result.diagnostics
             if d.code == NOT_ADMITTED and d.message.startswith(CYCLE)}
    assert cycle == {
        "F1": f"{CYCLE}: cycle fulfillment -> warehouse -> logistics -> fulfillment "
              f"(flows F1, F2, F3)",
        "F2": f"{CYCLE}: cycle warehouse -> logistics -> fulfillment -> warehouse "
              f"(flows F1, F2, F3)",
        "F3": f"{CYCLE}: cycle logistics -> fulfillment -> warehouse -> logistics "
              f"(flows F1, F2, F3)",
    }
    assert "C" not in {d.element_id for d in result.diagnostics}


def test_shared_boundary_domain_is_not_admitted_on_the_collaboration() -> None:
    twin = ProcessComponent(component_id="warehouse_b", domain="warehouse_management",
                            owner_id="owner:warehouse_b", statechart_types=("WarehouseSiteChart",))
    participants = [*PAIR, _participant("P_WM2", "warehouse_b")]
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")], participants,
                            [*PAIR_PROCESSES, _process("P_WM2")]),
                       components=(*COMPONENTS, twin))
    assert [(d.code, d.element_id, d.message) for d in result.diagnostics] == [
        (NOT_ADMITTED, "C", ("owner-qualified boundary registration required for multiple "
                            "warehouse_management components"))]


def test_unregistered_chart_is_not_admitted_with_admission_message() -> None:
    # P6: resolution leaves it to admission, so the refusal is admission's own (#917 §4).
    result = _validate(_doc([]), components=(WF, replace(WM, statechart_types=("NotAChart",))))
    assert [(d.code, d.element_id, d.message) for d in result.diagnostics] == [
        (NOT_ADMITTED, "P_WM", "unregistered StateChart for warehouse_management: ['NotAChart']")]


def test_tested_claim_admission_refuses_is_incomplete_evidence() -> None:
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")]), manifests=builtin_process_manifests())
    assert {(d.code, d.element_id, d.message) for d in result.diagnostics} == {
        (NOT_ADMITTED, "MF", f"missing ingress manifest for warehouse_management: {RESERVE}.v1"),
        (INCOMPLETE_EVIDENCE, "MF", (f"evidence 'implemented_tested' claims an admissible "
                                    f"binding of {RESERVE}.v1; admission refuses it")),
    }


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


def test_flow_resolution_error_does_not_hide_admission_refusal() -> None:
    flows = [_flow("MF", "P_WF", "P_WM", version=2, evidence="implemented_not_admitted")]
    result = _validate(_doc(flows))
    assert {(d.code, d.element_id) for d in result.diagnostics} >= {
        (CONTRACT_MISMATCH, "MF"), (NOT_ADMITTED, "MF")}
    assert f"missing egress manifest for warehouse_fulfillment: {RESERVE}.v2" in {
        d.message for d in result.diagnostics}
    assert result.verdict == INVALID


def test_participant_claim_error_keeps_it_in_the_candidate() -> None:
    # #940: a disagreeing claim on a resolved component hides none of admission's findings.
    participants = [_participant("P_WF", "fulfillment"),
                    _participant("P_WM", "warehouse", attributes=' ownerId="owner:someone"')]
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")], participants=participants),
                       components=(WF, replace(WM, process_version=2)))
    assert {(d.code, d.element_id) for d in result.diagnostics} == {
        ("OWNERSHIP_VIOLATION", "P_WM"), (NOT_ADMITTED, "P_WM"), (NOT_ADMITTED, "MF"),
        (INCOMPLETE_EVIDENCE, "MF")}


def test_claim_error_does_not_hide_the_cycle() -> None:
    # #940: the WF <-> WM cycle fixture plus ownerId="nope" reports both findings.
    participants = [_participant("P_WF", "fulfillment"),
                    _participant("P_WM", "warehouse", attributes=' ownerId="nope"')]
    flows = [_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted"),
             _flow("MF_back", "P_WM", "P_WF", contract=RESERVED,
                   evidence="implemented_not_admitted")]
    result = _validate(_doc(flows, participants), manifests=_cycle_manifests(),
                       consumers=_both_ways())
    assert {(d.code, d.element_id) for d in result.diagnostics} == {
        ("OWNERSHIP_VIOLATION", "P_WM"), (NOT_ADMITTED, "MF"), (NOT_ADMITTED, "MF_back")}
    assert {d.message for d in result.diagnostics if d.code == NOT_ADMITTED} == {
        f"{CYCLE}: cycle fulfillment -> warehouse -> fulfillment (flows MF, MF_back)",
        f"{CYCLE}: cycle warehouse -> fulfillment -> warehouse (flows MF, MF_back)"}
    assert result.verdict == INVALID


def test_shared_process_owner_is_reported_by_both_layers() -> None:
    # #940 review: P4 (the diagram's ownership rule) and admission's own refusal of the
    # same candidate are both reported, one per layer.
    twin = replace(WM, component_id="warehouse_twin")
    participants = [*PAIR, _participant("P_WM2", "warehouse_twin")]
    result = _validate(_doc([], participants, [*PAIR_PROCESSES, _process("P_WM2")]),
                       components=(*COMPONENTS, twin))
    assert {(d.code, d.element_id) for d in result.diagnostics} == {
        ("OWNERSHIP_VIOLATION", "P_WM"), ("OWNERSHIP_VIOLATION", "P_WM2"),
        (NOT_ADMITTED, "C")}
    assert [d.message for d in result.diagnostics if d.code == NOT_ADMITTED] == [
        "duplicate durable process owner"]


def test_unresolved_participant_stays_out_of_the_candidate() -> None:
    # Its component cannot be admitted at all, so neither it nor its flows reach admission.
    participants = [_participant("P_WF", "fulfillment"), _participant("P_WM", "nobody")]
    flows = [_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")]
    result = _validate(_doc(flows, participants), manifests=builtin_process_manifests())
    assert NOT_ADMITTED not in {d.code for d in result.diagnostics}


def test_stale_not_admitted_label_is_a_warning() -> None:
    # #940: admission accepts the binding, so 'implemented_not_admitted' is out of date.
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")]))
    assert result.valid
    assert [(d.code, d.severity, d.element_id, d.message) for d in result.diagnostics] == [
        (INCOMPLETE_EVIDENCE, WARNING, "MF",
         (f"evidence 'implemented_not_admitted' is stale: admission accepts the binding "
          f"of {RESERVE}.v1"))]


def test_not_admitted_label_admission_refuses_is_not_stale() -> None:
    flows = [_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted"),
             _flow("MF_back", "P_WM", "P_WF", contract=RESERVED,
                   evidence="implemented_not_admitted")]
    result = _validate(_doc(flows), manifests=_cycle_manifests(), consumers=_both_ways())
    assert WARNING not in {d.severity for d in result.diagnostics}


def test_self_and_repeated_bindings_stay_out_of_the_candidate() -> None:
    flows = [_flow("MF_self", "P_WF", "P_WF"), _flow("MF", "P_WF", "P_WM"),
             _flow("MF2", "P_WF", "P_WM")]
    result = _validate(_doc(flows))
    assert {d.code for d in result.diagnostics} == {CONTRACT_MISMATCH}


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


EXPECTED_BOUNDARIES = {
    "none": (),
    "reserve": (("fulfillment", "warehouse", RESERVE, 1),),
    "reserve-v2": (("fulfillment", "warehouse", RESERVE, 2),),
    "reserve-not-admitted": (("fulfillment", "warehouse", RESERVE, 1),),
    "back": (("warehouse", "fulfillment", RESERVED, 1),),
    "cycle": (("fulfillment", "warehouse", RESERVE, 1),
              ("warehouse", "fulfillment", RESERVED, 1)),
    "hypothetical": (),
}


def _admission_accepts(flows: str, components, manifests, consumers) -> bool:
    """The oracle: admission of a definition written here by hand, not by ``candidate()``.

    It reads the case keys, never the document, so it is independent of the bridge: both
    participants map to the chosen components, and every flow that claims execution is a
    binding.
    """
    expected = OrganizationDefinition(
        organization_id="org", version=1, components=tuple(components),
        boundaries=tuple(BoundaryBinding(*b) for b in EXPECTED_BOUNDARIES[flows]))
    try:
        validate_organization_admission(expected, catalog=builtin_catalog(),
                                        manifests=manifests, consumers=consumers)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize(("flows", "manifests", "consumers", "components"), CORPUS,
                         ids=["/".join(case) for case in CORPUS])
def test_valid_if_and_only_if_admission_accepts(flows, manifests, consumers, components) -> None:
    """``VALID`` exactly when admission accepts the hand-written definition.

    Both directions hold over this corpus: no diagnostic outside admission fires on a
    case admission accepts (resolution checks only what admission cannot see, such as
    diagram claims, and the corpus makes none that disagree).
    """
    built_manifests = MANIFEST_CHOICES[manifests]()
    built_consumers = CONSUMER_CHOICES[consumers]()
    chosen = COMPONENT_CHOICES[components]
    result = _validate(_doc(FLOW_CHOICES[flows]), components=chosen,
                       manifests=built_manifests, consumers=built_consumers)
    assert result.valid == _admission_accepts(flows, chosen, built_manifests, built_consumers)


def test_a_diagram_claim_can_fail_what_admission_accepts() -> None:
    # The reverse direction is not universal: a claim outside admission's view fails the
    # file although the same definition is admissible.
    participants = [_participant("P_WF", "fulfillment"),
                    _participant("P_WM", "warehouse", attributes=' processVersion="2"')]
    result = _validate(_doc([_flow("MF", "P_WF", "P_WM")], participants=participants))
    assert _admission_accepts("reserve", COMPONENTS, _audited_manifests(), _consumers())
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


def _pilot():
    from sose.composition import trading_company_customer
    from tests.unit.sose.bpmn.test_registry_resolution import _FixtureStub

    document, components, flow = matrix_pilot("trading_customer")
    consumers = trading_company_customer._registry(_FixtureStub(), owner_id="owner:pilot")
    return document, components, consumers, flow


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
    assert "C" not in by_element
    cycles = {d.element_id for d in result.diagnostics if d.message.startswith(CYCLE)}
    # Mapping contract §5: the seven WF/WM/O2C/Logistics flows lie on cycles; the
    # payment and journal flows do not.
    assert cycles == {f"MF_{i}" for i in range(7)}
    unregistered = [d for d in result.diagnostics
                    if d.code == NOT_ADMITTED and d.element_id == "P_order_to_cash"]
    assert [d.message for d in unregistered] == [
        "unregistered StateChart for order_to_cash: ['order_to_cash_unregistered_chart']"]
    for admissible in ("P_warehouse_fulfillment", "P_warehouse_management"):
        assert NOT_ADMITTED not in by_element.get(admissible, set()), admissible


def test_replenishment_pilot_reproduces_the_real_state() -> None:
    """Scenario B: the real ``trading_company_replenishment._registry`` (E1, #784 D12).

    Every flow names the ``procure_to_pay`` wire alias; admission refuses p2p (no
    registered StateChart) and every flow touching it; WM <-> p2p is a cycle, reported on
    both of its flows; record_to_report is refused alone like p2p.
    """
    document, components, consumers, aliases = replenishment_pilot()
    result = _validate(document, components=components,
                       manifests=builtin_process_manifests(), consumers=consumers,
                       wire_aliases=aliases)
    found = {(d.code, d.element_id, d.message) for d in result.diagnostics}
    assert result.verdict == INVALID
    for flow_id in ("MF_out", "MF_in", "MF_journal"):
        alias = [m for c, e, m in found if e == flow_id and c == CONTRACT_MISMATCH]
        assert len(alias) == 1 and "procure_to_pay" in alias[0] and "p2p" in alias[0]
        assert NOT_ADMITTED in {c for c, e, _ in found if e == flow_id}, flow_id
    assert {e: m for c, e, m in found if m.startswith(CYCLE)} == {
        "MF_in": f"{CYCLE}: cycle p2p -> warehouse_management -> p2p (flows MF_in, MF_out)",
        "MF_out": f"{CYCLE}: cycle warehouse_management -> p2p -> warehouse_management "
                  f"(flows MF_in, MF_out)",
    }
    assert (NOT_ADMITTED, "P_p2p",
            "unregistered StateChart for p2p: ['p2p_unregistered_chart']") in found
    assert NOT_ADMITTED not in {c for c, e, _ in found if e == "P_warehouse_management"}
    assert not {c for c, *_ in found} & {"UNRESOLVED_CONTRACT", INCOMPLETE_EVIDENCE}
