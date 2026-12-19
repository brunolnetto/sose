"""The BPMN-SOSE profile parser and its diagnostics (#922).

Each test feeds a variant of the #918 example to ``parse_collaboration`` and pins the
diagnostics it must produce. None of these checks consults a SOSE registry: those are
#923's. No `.bpmn` is executed or converted into a SOSE construct.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree

import pytest

from sose.modeling.bpmn import (
    CODES,
    ERROR,
    INVALID_BPMN,
    SEVERITIES,
    UNSUPPORTED_CONSTRUCT,
    WARNING,
    Diagnostic,
    parse_collaboration,
)
from sose.modeling.bpmn.extension import ELEMENTS, GLOBAL_ATTRIBUTES
from sose.modeling.bpmn.namespaces import BPMN, DC, SOSE

ROOT = Path(__file__).resolve().parents[4]
EXAMPLE = ROOT / "docs/architecture/bpmn/examples/minimal-collaboration.bpmn"
SPEC = ROOT / "docs/architecture/bpmn-sose-extension-v1.md"
XSD = ROOT / "docs/architecture/bpmn/sose-bpmn-ext-v1.xsd"
FIXTURES = ROOT / "tests/fixtures/bpmn"
XS = "http://www.w3.org/2001/XMLSchema"


def _text() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def _edit(old: str, new: str) -> bytes:
    text = _text()
    assert text.count(old) == 1, old
    return text.replace(old, new).encode("utf-8")


def _tree(change: Callable[[ElementTree.Element], None]) -> bytes:
    root = ElementTree.fromstring(EXAMPLE.read_bytes())
    change(root)
    return ElementTree.tostring(root)


def _by_id(root: ElementTree.Element, element_id: str) -> ElementTree.Element:
    return next(e for e in root.iter() if e.get("id") == element_id)


def _codes(document: bytes) -> set[tuple[str, str, str]]:
    return {(d.code, d.severity, d.element_id) for d in parse_collaboration(document).diagnostics}


# ------------------------------------------------------------------- the valid example


def test_example_parses_into_a_typed_model_without_diagnostics() -> None:
    result = parse_collaboration(EXAMPLE.read_bytes())

    assert result.diagnostics == ()
    assert result.ok
    model = result.model
    assert model is not None
    assert (model.definitions_id, model.collaboration_id) == (
        "Definitions_minimal_example", "Collab_minimal")
    assert model.profile.organization_id == "example_organization"
    assert (model.profile.extension_version, model.profile.model_version) == ("1.0", 1)

    participants = {p.element_id: p for p in model.participants}
    assert participants["P_Customer"].external
    assert participants["P_Customer"].component is None
    o2c = participants["P_O2C"].component
    assert (o2c.component_id, o2c.domain, o2c.owner_id, o2c.process_version) == (
        "example_o2c", "order_to_cash", "owner:example_o2c", 1)
    assert o2c.statechart_types == ("SalesOrderChart",)
    wf = participants["P_WF"].component
    assert (wf.component_id, wf.owner_id, wf.process_version) == ("example_wf", None, None)

    flows = {f.element_id: f for f in model.message_flows}
    assert flows["MF_order"].binding is None
    binding = flows["MF_fulfillment"].binding
    assert (binding.contract_name, binding.contract_version, binding.evidence) == (
        "o2c.fulfillment_requested", 1, "implemented_not_admitted")
    assert (flows["MF_fulfillment"].source_ref, flows["MF_fulfillment"].target_ref) == (
        "P_O2C", "P_WF")

    (event,) = model.message_events
    assert (event.element_id, event.event_type, event.process_ref) == (
        "E_requested", "endEvent", "Proc_O2C")
    assert (event.contract.contract_name, event.contract.contract_version) == (
        "o2c.fulfillment_requested", 1)
    (timer,) = model.timers
    assert (timer.event_id, timer.clock, timer.job_id, timer.process_ref) == (
        "E_wait", "logical", None, "Proc_O2C")
    (entity,) = model.entities
    assert (entity.element_id, entity.entity_type) == ("DOR_order", "sales_order")
    assert [p.element_id for p in model.processes] == ["Proc_O2C", "Proc_WF"]


def test_fingerprint_is_the_one_recorded_by_the_extension_spec() -> None:
    recorded = re.search(r"`(sha256:[0-9a-f]{64})`", SPEC.read_text(encoding="utf-8"))
    assert parse_collaboration(EXAMPLE.read_bytes()).fingerprint == recorded.group(1)


# ------------------------------------------------------------------ INVALID_BPMN: input


@pytest.mark.parametrize("document", [
    b"",
    b"<bpmn:definitions",
    b"not xml at all",
    b"<?xml version='1.0'?><a><b></a>",
], ids=["empty", "truncated", "text", "mismatched-tags"])
def test_malformed_xml_is_a_diagnostic_not_an_exception(document: bytes) -> None:
    result = parse_collaboration(document)
    assert [(d.code, d.severity, d.element_id) for d in result.diagnostics] == [
        (INVALID_BPMN, ERROR, "")]
    assert result.model is None and result.fingerprint is None and not result.ok


def test_external_entity_attack_is_refused() -> None:
    result = parse_collaboration((FIXTURES / "external_entity_attack.bpmn").read_bytes())
    (diagnostic,) = result.diagnostics
    assert diagnostic.code == INVALID_BPMN
    assert "DOCTYPE" in diagnostic.message
    assert result.model is None


def test_internal_entity_expansion_is_refused() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        b'<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL">&b;</definitions>'
    )
    (diagnostic,) = parse_collaboration(bomb).diagnostics
    assert diagnostic.code == INVALID_BPMN


@pytest.mark.parametrize("namespace", [
    "http://www.omg.org/bpmn20",
    "http://example.com/not-bpmn",
], ids=["bpmn-2.0-beta", "unrelated"])
def test_wrong_bpmn_namespace_is_invalid(namespace: str) -> None:
    document = _text().replace(BPMN, namespace).encode()
    (diagnostic,) = parse_collaboration(document).diagnostics
    assert (diagnostic.code, diagnostic.element_id) == (INVALID_BPMN, "")
    assert namespace in diagnostic.message


def test_root_that_is_not_definitions_is_invalid() -> None:
    document = f'<bpmn:process xmlns:bpmn="{BPMN}" id="P" isExecutable="false"/>'.encode()
    assert _codes(document) == {(INVALID_BPMN, ERROR, "")}


# ----------------------------------------------------------- INVALID_BPMN: structure


def test_missing_collaboration_is_invalid() -> None:
    document = _tree(lambda r: r.remove(r.find(f"{{{BPMN}}}collaboration")))
    codes = _codes(document)
    assert (INVALID_BPMN, ERROR, "Definitions_minimal_example") in codes


def test_second_collaboration_is_unsupported() -> None:
    def add(root):
        root.append(ElementTree.Element(f"{{{BPMN}}}collaboration", {"id": "Collab_2"}))
    assert (UNSUPPORTED_CONSTRUCT, ERROR, "Collab_2") in _codes(_tree(add))


def test_missing_profile_is_invalid() -> None:
    document = _edit(
        '<sose:profile extensionVersion="1.0" organizationId="example_organization" '
        'modelVersion="1" />', "")
    assert (INVALID_BPMN, ERROR, "Collab_minimal") in _codes(document)


def test_target_namespace_must_follow_the_organization() -> None:
    document = _edit('collaborations/example_organization"', 'collaborations/other"')
    assert _codes(document) == {(INVALID_BPMN, ERROR, "Definitions_minimal_example")}


def test_missing_definitions_id_is_invalid() -> None:
    document = _edit(' id="Definitions_minimal_example"', "")
    assert (INVALID_BPMN, ERROR, "") in _codes(document)


def test_duplicate_ids_are_invalid() -> None:
    document = _edit('<bpmn:task id="T_pick"', '<bpmn:task id="T_accept"')
    assert (INVALID_BPMN, ERROR, "T_accept") in _codes(document)


@pytest.mark.parametrize(("old", "new", "element_id"), [
    ('targetRef="P_WF"', 'targetRef="P_missing"', "MF_fulfillment"),
    ('processRef="Proc_WF"', 'processRef="Proc_missing"', "P_WF"),
    ('<bpmn:sequenceFlow id="SF_1" sourceRef="S_order"',
     '<bpmn:sequenceFlow id="SF_1" sourceRef="S_gone"', "SF_1"),
    ('bpmnElement="T_pick"', 'bpmnElement="T_gone"', "Shape_T_pick"),
], ids=["message-flow-target", "process-ref", "sequence-flow-source", "di-element"])
def test_dangling_references_are_invalid(old: str, new: str, element_id: str) -> None:
    assert (INVALID_BPMN, ERROR, element_id) in _codes(_edit(old, new))


def test_child_element_references_are_checked() -> None:
    def add(root):
        lane_set = ElementTree.SubElement(
            _by_id(root, "Proc_WF"), f"{{{BPMN}}}laneSet", {"id": "LS"})
        lane = ElementTree.SubElement(lane_set, f"{{{BPMN}}}lane", {"id": "L"})
        ElementTree.SubElement(lane, f"{{{BPMN}}}flowNodeRef").text = "T_gone"
    assert _codes(_tree(add)) == {(INVALID_BPMN, ERROR, "L")}


def test_prefixed_references_resolve() -> None:
    document = _edit('processRef="Proc_WF"', 'processRef="bpmn:Proc_WF"')
    assert parse_collaboration(document).ok


def test_sose_element_outside_extension_elements_is_invalid() -> None:
    def add(root):
        ElementTree.SubElement(
            _by_id(root, "Proc_WF"), f"{{{SOSE}}}entity", {"entityType": "x"})
    assert (INVALID_BPMN, ERROR, "Proc_WF") in _codes(_tree(add))


def test_foreign_element_outside_extension_elements_is_invalid() -> None:
    def add(root):
        ElementTree.SubElement(_by_id(root, "Proc_WF"), "{urn:vendor}hint")
    assert _codes(_tree(add)) == {(INVALID_BPMN, ERROR, "Proc_WF")}


# --------------------------------------------------------------- UNSUPPORTED_CONSTRUCT


def _inside(parent_id: str, tag: str, element_id: str = "X1"):
    def change(root):
        ElementTree.SubElement(_by_id(root, parent_id), f"{{{BPMN}}}{tag}", {"id": element_id})
    return change


def _in_new_event(definition: str):
    def change(root):
        event = ElementTree.SubElement(
            _by_id(root, "Proc_WF"), f"{{{BPMN}}}intermediateCatchEvent", {"id": "EV"})
        ElementTree.SubElement(event, f"{{{BPMN}}}{definition}", {"id": "X1"})
    return change


UNSUPPORTED = {
    "callActivity": _inside("Proc_WF", "callActivity"),
    "eventBasedGateway": _inside("Proc_WF", "eventBasedGateway"),
    "complexGateway": _inside("Proc_WF", "complexGateway"),
    "transaction": _inside("Proc_WF", "transaction"),
    "adHocSubProcess": _inside("Proc_WF", "adHocSubProcess"),
    "errorEventDefinition": _in_new_event("errorEventDefinition"),
    "escalationEventDefinition": _in_new_event("escalationEventDefinition"),
    "compensateEventDefinition": _in_new_event("compensateEventDefinition"),
    "signalEventDefinition": _in_new_event("signalEventDefinition"),
    "conditionalEventDefinition": _in_new_event("conditionalEventDefinition"),
    "multiInstanceLoopCharacteristics": _inside("T_pick", "multiInstanceLoopCharacteristics"),
    "choreography": _inside("Definitions_minimal_example", "choreography"),
    "conversation": _inside("Collab_minimal", "conversation"),
    "signal": _inside("Definitions_minimal_example", "signal"),
    "error": _inside("Definitions_minimal_example", "error"),
    "escalation": _inside("Definitions_minimal_example", "escalation"),
    "scriptTask (not in the profile)": _inside("Proc_WF", "scriptTask"),
    "textAnnotation (not in the profile)": _inside("Proc_WF", "textAnnotation"),
    "boundaryEvent (not in the profile)": _inside("Proc_WF", "boundaryEvent"),
}


@pytest.mark.parametrize("change", UNSUPPORTED.values(), ids=UNSUPPORTED.keys())
def test_each_unsupported_construct_is_reported(change) -> None:
    result = parse_collaboration(_tree(change))
    assert (UNSUPPORTED_CONSTRUCT, ERROR, "X1") in {
        (d.code, d.severity, d.element_id) for d in result.diagnostics}
    assert result.model is None


def test_unsupported_element_without_id_is_reported_on_its_owner() -> None:
    def add(root):
        ElementTree.SubElement(_by_id(root, "T_pick"), f"{{{BPMN}}}standardLoopCharacteristics")
    assert _codes(_tree(add)) == {(UNSUPPORTED_CONSTRUCT, ERROR, "T_pick")}


@pytest.mark.parametrize(("old", "new"), [
    ('<bpmn:process id="Proc_WF" isExecutable="false">',
     '<bpmn:process id="Proc_WF" isExecutable="true">'),
    ('<bpmn:process id="Proc_WF" isExecutable="false">', '<bpmn:process id="Proc_WF">'),
], ids=["true", "missing"])
def test_process_must_be_declared_not_executable(old: str, new: str) -> None:
    assert _codes(_edit(old, new)) == {(UNSUPPORTED_CONSTRUCT, ERROR, "Proc_WF")}


def test_timer_without_an_explicit_clock_is_unsupported() -> None:
    document = _edit(
        """        <bpmn:extensionElements>
          <sose:timer clock="logical" />
        </bpmn:extensionElements>
""", "")
    assert _codes(document) == {(UNSUPPORTED_CONSTRUCT, ERROR, "TED_wait")}


# ----------------------------------------------------------------------- the extension


EXTENSION_CASES = {
    "unknown element": (
        '<sose:entity entityType="sales_order" />',
        '<sose:entity entityType="sales_order" /><sose:handler name="x" />',
        UNSUPPORTED_CONSTRUCT, "DOR_order"),
    "unknown attribute": (
        'evidence="implemented_not_admitted"',
        'evidence="implemented_not_admitted" configEpoch="abc"',
        UNSUPPORTED_CONSTRUCT, "MF_fulfillment"),
    "later minor version": (
        'extensionVersion="1.0"', 'extensionVersion="1.1"',
        UNSUPPORTED_CONSTRUCT, "Collab_minimal"),
    "malformed version": (
        'extensionVersion="1.0"', 'extensionVersion="2.0"', INVALID_BPMN, "Collab_minimal"),
    "missing required attribute": (
        'contractName="o2c.fulfillment_requested" contractVersion="1" evidence',
        'contractVersion="1" evidence', INVALID_BPMN, "MF_fulfillment"),
    "invalid enumeration": (
        'evidence="implemented_not_admitted"', 'evidence="probably"',
        INVALID_BPMN, "MF_fulfillment"),
    "invalid positive integer": (
        'modelVersion="1"', 'modelVersion="0"', INVALID_BPMN, "Collab_minimal"),
    "invalid identifier": (
        'entityType="sales_order"', 'entityType="sales order"', INVALID_BPMN, "DOR_order"),
    "wrong host": (
        '<sose:entity entityType="sales_order" />',
        '<sose:binding contractName="a" contractVersion="1" evidence="hypothetical" />',
        INVALID_BPMN, "DOR_order"),
    "statechart outside a component": (
        '<sose:entity entityType="sales_order" />',
        '<sose:entity entityType="sales_order" /><sose:statechart statechartType="X" />',
        INVALID_BPMN, "DOR_order"),
    "unexpected child of an extension element": (
        '<sose:timer clock="logical" />',
        '<sose:timer clock="logical"><sose:statechart statechartType="X" /></sose:timer>',
        INVALID_BPMN, "TED_wait"),
    "statechart without its type": (
        '<sose:statechart statechartType="SalesOrderChart" />', "<sose:statechart />",
        INVALID_BPMN, "P_O2C"),
    "duplicate element on one host": (
        '<sose:entity entityType="sales_order" />',
        '<sose:entity entityType="sales_order" /><sose:entity entityType="other" />',
        INVALID_BPMN, "DOR_order"),
    "contract on an event without a message definition": (
        '<bpmn:startEvent id="S_order" name="Order received" />',
        ('<bpmn:startEvent id="S_order" name="Order received"><bpmn:extensionElements>'
         '<sose:contract contractName="a" contractVersion="1" /></bpmn:extensionElements>'
         "</bpmn:startEvent>"),
        INVALID_BPMN, "S_order"),
    "external marker that is not true": (
        'sose:external="true"', 'sose:external="false"', INVALID_BPMN, "P_Customer"),
    "external marker on the wrong host": (
        '<bpmn:task id="T_pick" name="Pick and pack" />',
        '<bpmn:task id="T_pick" name="Pick and pack" sose:external="true" />',
        INVALID_BPMN, "T_pick"),
    "unknown global attribute": (
        'sose:external="true"', 'sose:external="true" sose:owner="o2c"',
        UNSUPPORTED_CONSTRUCT, "P_Customer"),
    "external participant that is also a component": (
        '<bpmn:participant id="P_WF" name="Warehouse Fulfillment" processRef="Proc_WF">',
        ('<bpmn:participant id="P_WF" name="Warehouse Fulfillment" processRef="Proc_WF" '
         'sose:external="true">'),
        INVALID_BPMN, "P_WF"),
}


@pytest.mark.parametrize(("old", "new", "code", "element_id"), EXTENSION_CASES.values(),
                         ids=EXTENSION_CASES.keys())
def test_extension_violations(old: str, new: str, code: str, element_id: str) -> None:
    result = parse_collaboration(_edit(old, new))
    assert (code, ERROR, element_id) in {
        (d.code, d.severity, d.element_id) for d in result.diagnostics}
    assert result.model is None


def test_foreign_vendor_extensions_are_ignored_with_a_warning() -> None:
    document = _edit(
        '<sose:entity entityType="sales_order" />',
        '<sose:entity entityType="sales_order" /><vendor:hint xmlns:vendor="urn:vendor" />',
    ).replace(b' id="Definitions_minimal_example"',
              b' id="Definitions_minimal_example" xmlns:modeler="urn:modeler"'
              b' modeler:executionPlatform="Camunda"')
    result = parse_collaboration(document)
    assert {(d.code, d.severity, d.element_id) for d in result.diagnostics} == {
        (UNSUPPORTED_CONSTRUCT, WARNING, "DOR_order"),
        (UNSUPPORTED_CONSTRUCT, WARNING, "Definitions_minimal_example"),
    }
    assert result.ok and result.model is not None


def test_provisional_915_vocabulary_is_not_a_v1_file() -> None:
    result = parse_collaboration((FIXTURES / "profile_roundtrip_sample.bpmn").read_bytes())
    assert not result.ok
    assert (INVALID_BPMN, ERROR, "Collab_A") in {
        (d.code, d.severity, d.element_id) for d in result.diagnostics}


def test_code_table_matches_the_xsd() -> None:
    schema = ElementTree.parse(XSD).getroot()
    for element in schema.findall(f"{{{XS}}}element"):
        declared = {
            a.get("name"): a.get("use", "optional") == "required"
            for a in element.iter(f"{{{XS}}}attribute")
        }
        spec = ELEMENTS[element.get("name")]
        assert {n: a.required for n, a in spec.attributes.items()} == declared
    assert set(ELEMENTS) == {e.get("name") for e in schema.findall(f"{{{XS}}}element")}
    assert set(GLOBAL_ATTRIBUTES) == {a.get("name") for a in schema.findall(f"{{{XS}}}attribute")}


# ----------------------------------------------------------------- report and fingerprint


def test_report_aggregates_and_orders_every_finding() -> None:
    document = _edit('modelVersion="1"', 'modelVersion="x"').replace(
        b'<bpmn:task id="T_pick"', b'<bpmn:scriptTask id="T_pick"').replace(
        b'name="Pick and pack" />', b'name="Pick and pack" ></bpmn:scriptTask>')
    first = parse_collaboration(document).diagnostics
    assert [(d.element_id, d.code) for d in first] == [
        ("Collab_minimal", INVALID_BPMN), ("T_pick", UNSUPPORTED_CONSTRUCT)]
    assert parse_collaboration(document).diagnostics == first


def test_every_diagnostic_is_well_formed() -> None:
    documents = [_tree(c) for c in UNSUPPORTED.values()]
    documents += [_edit(o, n) for o, n, *_ in EXTENSION_CASES.values()]
    for document in documents:
        for diagnostic in parse_collaboration(document).diagnostics:
            assert diagnostic.code in CODES and diagnostic.severity in SEVERITIES
            assert diagnostic.message and diagnostic.evidence_ref.startswith("docs/")
            assert str(diagnostic).startswith(f"{diagnostic.severity} {diagnostic.code}")


@pytest.mark.parametrize(("code", "severity"), [("VALID", ERROR), (INVALID_BPMN, "fatal")])
def test_diagnostic_refuses_unknown_codes_and_severities(code: str, severity: str) -> None:
    with pytest.raises(ValueError):
        Diagnostic(code, severity, "x", "message", "docs/x.md")


def _fingerprint(document: bytes) -> str:
    return parse_collaboration(document).fingerprint


def test_layout_and_order_changes_keep_the_fingerprint() -> None:
    base = _fingerprint(EXAMPLE.read_bytes())

    def move(root):
        next(root.iter(f"{{{DC}}}Bounds")).set("x", "999")

    def reorder(root):
        process = _by_id(root, "Proc_O2C")
        children = list(process)
        for child in children:
            process.remove(child)
        process.extend(reversed(children))

    assert _fingerprint(_tree(move)) == base
    assert _fingerprint(_tree(reorder)) == base


def test_contract_change_changes_the_fingerprint() -> None:
    document = _edit('contractName="o2c.fulfillment_requested" contractVersion="1" evidence',
                     'contractName="o2c.fulfillment_requested" contractVersion="2" evidence')
    assert _fingerprint(document) != _fingerprint(EXAMPLE.read_bytes())


def test_data_reference_without_an_entity_is_not_an_entity() -> None:
    document = _edit("""      <bpmn:extensionElements>
        <sose:entity entityType="sales_order" />
      </bpmn:extensionElements>
""", "")
    result = parse_collaboration(document)
    assert result.ok and result.model.entities == ()
