"""Resolution of a parsed collaboration against real SOSE registries (#923, PR 1).

The registries are the real ``builtin_catalog()`` and ``builtin_process_manifests()``
and a ``BoundaryConsumerRegistry``, as in
``tests/unit/sose/composition/test_organization_boundary_runtime.py``. The
warehouse_management ingress attestation added by ``_audited_manifests`` is a test
fixture, not a promotion (ADR-0008): no shipped manifest changes.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.organization import ProcessComponent
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import ProcessEvidence, builtin_process_manifests
from sose.modeling.bpmn import (
    CONTRACT_MISMATCH,
    ERROR,
    INCOMPLETE_EVIDENCE,
    NOT_ADMITTED,
    OWNERSHIP_VIOLATION,
    UNRESOLVED_COMPONENT,
    UNRESOLVED_CONTRACT,
    VALID,
    WARNING,
    parse_collaboration,
)
from sose.modeling.bpmn.resolution import resolve_collaboration

RESERVE = "warehouse.inventory_reservation_requested"
NS = (
    'xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
    'xmlns:sose="https://github.com/brunolnetto/sose/spec/bpmn-ext/v1"'
)
WF = ProcessComponent(component_id="fulfillment", domain="warehouse_fulfillment",
                      owner_id="owner:fulfillment", statechart_types=("FulfillmentOrderChart",))
WM = ProcessComponent(component_id="warehouse", domain="warehouse_management",
                      owner_id="owner:warehouse", statechart_types=("WarehouseSiteChart",))
COMPONENTS = (WF, WM)


def _participant(pid: str, component: str | None, process: str | None = None,
                 attributes: str = "", children: str = "") -> str:
    process_ref = f' processRef="{process or "Proc_" + pid}"'
    if component is None:
        return f'<bpmn:participant id="{pid}" sose:external="true" />'
    return (f'<bpmn:participant id="{pid}"{process_ref}><bpmn:extensionElements>'
            f'<sose:component componentId="{component}"{attributes}>{children}'
            f"</sose:component></bpmn:extensionElements></bpmn:participant>")


def _flow(fid: str, source: str, target: str, contract: str | None = RESERVE,
          version: int = 1, evidence: str = "implemented_tested") -> str:
    if contract is None:
        return f'<bpmn:messageFlow id="{fid}" sourceRef="{source}" targetRef="{target}" />'
    return (f'<bpmn:messageFlow id="{fid}" sourceRef="{source}" targetRef="{target}">'
            f'<bpmn:extensionElements><sose:binding contractName="{contract}" '
            f'contractVersion="{version}" evidence="{evidence}" />'
            f"</bpmn:extensionElements></bpmn:messageFlow>")


def _process(pid: str, body: str = "") -> str:
    return f'<bpmn:process id="Proc_{pid}" isExecutable="false">{body}</bpmn:process>'


def _document(participants: list[str], flows: list[str], processes: list[str]) -> bytes:
    return (
        f'<bpmn:definitions {NS} id="D" '
        f'targetNamespace="https://github.com/brunolnetto/sose/collaborations/org">'
        f'<bpmn:collaboration id="C"><bpmn:extensionElements>'
        f'<sose:profile extensionVersion="1.0" organizationId="org" modelVersion="1" />'
        f'</bpmn:extensionElements>{"".join(participants)}{"".join(flows)}'
        f'</bpmn:collaboration>{"".join(processes)}</bpmn:definitions>'
    ).encode()


def _model(participants=None, flows=None, processes=None):
    participants = participants or [_participant("P_WF", "fulfillment"),
                                    _participant("P_WM", "warehouse")]
    flows = [_flow("MF", "P_WF", "P_WM")] if flows is None else flows
    processes = processes or [_process("P_WF"), _process("P_WM")]
    result = parse_collaboration(_document(participants, flows, processes))
    assert result.ok, result.diagnostics
    return result.model


def _audited_manifests():
    manifests = builtin_process_manifests()
    original = manifests["warehouse_management"]
    paths = ("src/sose/composition/trading_company_customer.py",
             "tests/integration/sose/composition/test_pc6_two_real_customer_paths.py")
    provenance = dict(original.evidence_sources)
    provenance[ProcessEvidence.INGRESS_CONTRACTS] = paths
    manifests["warehouse_management"] = replace(
        original,
        evidence=original.evidence | {ProcessEvidence.INGRESS_CONTRACTS},
        ingress_contracts=frozenset({f"{RESERVE}.v1"}),
        evidence_sources=provenance,
        contract_provenance=(("ingress", f"{RESERVE}.v1", paths),),
    )
    return manifests


def _consumers(source: str | None = "warehouse_fulfillment", name: str = RESERVE,
               version: int = 1) -> BoundaryConsumerRegistry:
    consumers = BoundaryConsumerRegistry()
    consumers.register(source_domain=source, destination_domain="warehouse_management",
                       contract_name=name, contract_version=version,
                       handler=lambda _message, _uow: "placeholder")
    return consumers


def _resolve(model, *, components=COMPONENTS, catalog=None, manifests=None, consumers=None):
    return resolve_collaboration(
        model, components=components,
        catalog=builtin_catalog() if catalog is None else catalog,
        manifests=_audited_manifests() if manifests is None else manifests,
        consumers=_consumers() if consumers is None else consumers,
    )


def _found(diagnostics) -> set[tuple[str, str, str]]:
    return {(d.code, d.severity, d.element_id) for d in diagnostics}


# --------------------------------------------------------------------- the clean case


def test_attested_fixture_flow_resolves_without_diagnostics() -> None:
    model = _model(participants=[
        _participant("P_WF", "fulfillment",
                     attributes=' domain="warehouse_fulfillment" ownerId="owner:fulfillment"'
                                ' processVersion="1"',
                     children='<sose:statechart statechartType="FulfillmentOrderChart" />'),
        _participant("P_WM", "warehouse"),
    ])
    assert _resolve(model) == ()


def test_resolution_never_claims_validity_or_admission() -> None:
    codes = {d.code for d in _resolve(_model())}
    assert VALID not in codes and NOT_ADMITTED not in codes


# -------------------------------------------------------------- UNRESOLVED_COMPONENT


@pytest.mark.parametrize(("participant", "components"), [
    ('<bpmn:participant id="P_WM" processRef="Proc_P_WM" />', COMPONENTS),
    (_participant("P_WM", "unknown_component"), COMPONENTS),
    (_participant("P_WM", "warehouse"),
     (WF, replace(WM, domain="no_such_domain"))),
    (_participant("P_WM", "warehouse", attributes=' processVersion="2"'), COMPONENTS),
    (_participant("P_WM", "warehouse",
                  children='<sose:statechart statechartType="DockChart" />'), COMPONENTS),
    (_participant("P_WM", "warehouse",
                  children='<sose:statechart statechartType="NotAChart" />'),
     (WF, replace(WM, statechart_types=("NotAChart",)))),
], ids=["no-reference", "undeclared", "domain-not-in-catalog", "version-claim",
        "chart-not-of-component", "chart-not-registered"])
def test_unresolved_component(participant: str, components) -> None:
    model = _model(participants=[_participant("P_WF", "fulfillment"), participant])
    assert (UNRESOLVED_COMPONENT, ERROR, "P_WM") in _found(
        _resolve(model, components=components))


# -------------------------------------------------------------- OWNERSHIP_VIOLATION


@pytest.mark.parametrize("attributes", [' ownerId="owner:someone"', ' domain="p2p"'],
                         ids=["owner-claim", "domain-claim"])
def test_ownership_claim_that_disagrees_is_a_violation(attributes: str) -> None:
    model = _model(participants=[_participant("P_WF", "fulfillment"),
                                 _participant("P_WM", "warehouse", attributes=attributes)])
    assert _found(_resolve(model)) == {(OWNERSHIP_VIOLATION, ERROR, "P_WM")}


def test_two_participants_on_one_component_is_a_violation() -> None:
    model = _model(
        participants=[_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse"),
                      _participant("P_WM2", "warehouse")],
        processes=[_process("P_WF"), _process("P_WM"), _process("P_WM2")])
    found = _found(_resolve(model))
    assert {(OWNERSHIP_VIOLATION, ERROR, "P_WM"), (OWNERSHIP_VIOLATION, ERROR, "P_WM2")} <= found


def test_shared_durable_owner_is_a_violation() -> None:
    twin = replace(WM, component_id="warehouse_twin")
    model = _model(
        participants=[_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse"),
                      _participant("P_WM2", "warehouse_twin")],
        processes=[_process("P_WF"), _process("P_WM"), _process("P_WM2")])
    found = _found(_resolve(model, components=(*COMPONENTS, twin)))
    assert {(OWNERSHIP_VIOLATION, ERROR, "P_WM"), (OWNERSHIP_VIOLATION, ERROR, "P_WM2")} <= found


def test_external_participant_with_a_process_is_a_violation() -> None:
    model = _model(
        participants=[_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse"),
                      '<bpmn:participant id="P_X" processRef="Proc_P_X" sose:external="true" />'],
        processes=[_process("P_WF"), _process("P_WM"), _process("P_X")])
    assert (OWNERSHIP_VIOLATION, ERROR, "P_X") in _found(_resolve(model))


# ------------------------------------------------------------------ UNRESOLVED_CONTRACT


def test_internal_flow_without_a_binding_is_unresolved() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM", contract=None)])
    assert _found(_resolve(model)) == {(UNRESOLVED_CONTRACT, ERROR, "MF")}


def test_contract_known_nowhere_is_unresolved() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM", contract="payments.settlement_completed")])
    found = _found(_resolve(model))
    assert (UNRESOLVED_CONTRACT, ERROR, "MF") in found
    assert CONTRACT_MISMATCH not in {code for code, *_ in found}


def test_documentation_flow_to_an_external_party_is_not_a_boundary() -> None:
    model = _model(
        participants=[_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse"),
                      _participant("P_C", None)],
        flows=[_flow("MF", "P_WF", "P_WM"), _flow("MF_C", "P_C", "P_WF", contract=None)])
    assert _resolve(model) == ()


# -------------------------------------------------------------------- CONTRACT_MISMATCH


@pytest.mark.parametrize(("flow", "consumers", "message"), [
    (_flow("MF", "P_WF", "P_WM", version=2), None, "not v2"),
    (_flow("MF", "P_WM", "P_WF"), None, "as ingress, not egress"),
    (_flow("MF", "P_WF", "P_WM"), "destination-only", "another or no source"),
    (_flow("MF", "P_WF", "P_WM"), "v2-handler", "not v1"),
], ids=["version", "direction", "source-domain", "handler-version"])
def test_contract_mismatch(flow: str, consumers, message: str) -> None:
    registry = {
        None: None,
        "destination-only": _consumers(source=None),
        "v2-handler": _consumers(version=2),
    }[consumers]
    diagnostics = _resolve(_model(flows=[flow]), consumers=registry)
    mismatches = [d for d in diagnostics if d.code == CONTRACT_MISMATCH]
    assert any(message in d.message for d in mismatches), diagnostics


def test_self_boundary_is_a_mismatch() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WF")])
    assert (CONTRACT_MISMATCH, ERROR, "MF") in _found(_resolve(model))


def test_duplicate_binding_is_a_mismatch() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM"), _flow("MF2", "P_WF", "P_WM")])
    found = _found(_resolve(model))
    assert {(CONTRACT_MISMATCH, ERROR, "MF"), (CONTRACT_MISMATCH, ERROR, "MF2")} <= found


def test_binding_on_a_flow_touching_an_external_party_is_a_mismatch() -> None:
    model = _model(
        participants=[_participant("P_WF", "fulfillment"), _participant("P_WM", "warehouse"),
                      _participant("P_C", None)],
        flows=[_flow("MF", "P_WF", "P_WM"), _flow("MF_C", "P_C", "P_WF")])
    assert (CONTRACT_MISMATCH, ERROR, "MF_C") in _found(_resolve(model))


EVENT = ('<bpmn:{kind} id="EV"><bpmn:extensionElements>'
         '<sose:contract contractName="{name}" contractVersion="1" />'
         '</bpmn:extensionElements><bpmn:messageEventDefinition id="MED" /></bpmn:{kind}>')


@pytest.mark.parametrize(("process", "kind", "name", "mismatch"), [
    ("P_WF", "endEvent", RESERVE, False),
    ("P_WM", "startEvent", RESERVE, False),
    ("P_WF", "endEvent", "warehouse.dispatch_ready", True),
    ("P_WF", "startEvent", RESERVE, True),
], ids=["sending-agrees", "receiving-agrees", "other-contract", "wrong-direction"])
def test_message_event_must_cite_its_flow_contract(process, kind, name, mismatch) -> None:
    event = EVENT.format(kind=kind, name=name)
    others = {"P_WF": "P_WM", "P_WM": "P_WF"}
    model = _model(processes=[_process(process, event), _process(others[process])])
    assert ((CONTRACT_MISMATCH, ERROR, "EV") in _found(_resolve(model))) is mismatch


# ------------------------------------------------------------------- INCOMPLETE_EVIDENCE


def test_tested_claim_without_attestation_is_incomplete() -> None:
    diagnostics = _resolve(_model(), manifests=builtin_process_manifests())
    (incomplete,) = [d for d in diagnostics if d.code == INCOMPLETE_EVIDENCE]
    assert incomplete.element_id == "MF" and "ingress attestation" in incomplete.message


def test_executed_claim_without_a_handler_is_incomplete() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")])
    diagnostics = _resolve(model, consumers=BoundaryConsumerRegistry())
    assert (INCOMPLETE_EVIDENCE, ERROR, "MF") in _found(diagnostics)


def test_not_admitted_claim_needs_no_attestation() -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM", evidence="implemented_not_admitted")])
    assert _resolve(model, manifests=builtin_process_manifests()) == ()


@pytest.mark.parametrize("evidence", ["hypothetical", "documented_not_implemented"])
def test_unimplemented_flows_are_reported_not_failed(evidence: str) -> None:
    model = _model(flows=[_flow("MF", "P_WF", "P_WM", contract="payments.settlement_completed",
                                evidence=evidence)])
    assert _found(_resolve(model)) == {(INCOMPLETE_EVIDENCE, WARNING, "MF")}


# --------------------------------------------------------------------- no side effects


class _Guarded:
    """A domain definition whose runtime callables must never be touched."""

    FORBIDDEN = frozenset({"default_config", "build_runtime", "seed", "reconcile_tick"})

    def __init__(self, domain) -> None:
        self._domain = domain

    def __getattr__(self, name: str):
        if name in self.FORBIDDEN:
            raise AssertionError(f"resolution touched {name}")
        return getattr(self._domain, name)


class _GuardedCatalog:
    def __init__(self) -> None:
        self._catalog = builtin_catalog()
        self.asked: list[str] = []

    def get(self, name: str):
        self.asked.append(name)
        return _Guarded(self._catalog.get(name))


def test_resolution_reads_registries_without_side_effects() -> None:
    catalog = _GuardedCatalog()
    manifests = _audited_manifests()
    consumers = _consumers()
    before = (dict(manifests), consumers.contracts_for("warehouse_management"))

    assert _resolve(_model(), catalog=catalog, manifests=manifests, consumers=consumers) == ()

    assert sorted(catalog.asked) == ["warehouse_fulfillment", "warehouse_management"]
    assert (dict(manifests), consumers.contracts_for("warehouse_management")) == before


def test_message_event_without_a_contract_is_not_checked() -> None:
    event = '<bpmn:endEvent id="EV"><bpmn:messageEventDefinition id="MED" /></bpmn:endEvent>'
    model = _model(processes=[_process("P_WF", event), _process("P_WM")])
    assert _resolve(model) == ()
