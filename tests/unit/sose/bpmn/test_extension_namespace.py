"""Keep the #918 SOSE BPMN extension, its XSD and its example in agreement.

docs/architecture/bpmn-sose-extension-v1.md is the normative list of `sose:` elements and
attributes. docs/architecture/bpmn/sose-bpmn-ext-v1.xsd declares the same list, and
docs/architecture/bpmn/examples/minimal-collaboration.bpmn uses it. Everything here is
standard library only (#915 D1): the XSD is read as XML, not used as a validator.

The semantic fingerprint is the reference implementation of the rule in section 4 of the
specification; #922 moves it into the profile parser. Its examples are the tests below.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import re
from functools import cache
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = ROOT / "docs/architecture/bpmn-sose-extension-v1.md"
XSD = ROOT / "docs/architecture/bpmn/sose-bpmn-ext-v1.xsd"
EXAMPLE = ROOT / "docs/architecture/bpmn/examples/minimal-collaboration.bpmn"

SOSE = "https://github.com/brunolnetto/sose/spec/bpmn-ext/v1"
BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
XS = "http://www.w3.org/2001/XMLSchema"
LAYOUT_NAMESPACES = (
    "http://www.omg.org/spec/BPMN/20100524/DI",
    "http://www.omg.org/spec/DD/20100524/DC",
    "http://www.omg.org/spec/DD/20100524/DI",
)
TOOL_ATTRIBUTES = frozenset({"exporter", "exporterVersion"})
MODEL_NAMESPACES = frozenset({BPMN, SOSE})
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
REFERENCE_ATTRIBUTES = frozenset({
    "sourceRef", "targetRef", "processRef", "dataObjectRef", "dataStoreRef", "messageRef",
    "attachedToRef", "default", "calledElement",
})
REFERENCE_ELEMENTS = frozenset({"incoming", "outgoing", "flowNodeRef", "sourceRef", "targetRef"})
ROW = re.compile(r"^\| `(\w+)` \| (.+?) \| (`\w+`|—) \| (.+?) \| (yes|no|—) \| (.+) \|$")


# ------------------------------------------------------------ semantic fingerprint


def _local(tag: str) -> tuple[str, str]:
    namespace, _, name = tag[1:].partition("}") if tag.startswith("{") else ("", "", tag)
    return namespace, name


def _parse(document: bytes) -> tuple[ElementTree.Element, dict]:
    """The tree and, per element, the namespace declarations in scope on it."""
    scopes: dict = {}
    stack: list[dict[str, str]] = [{}]
    pending: dict[str, str] = {}
    root = None
    events = ("start-ns", "start", "end")
    for event, item in ElementTree.iterparse(io.BytesIO(document), events=events):
        if event == "start-ns":
            pending[item[0]] = item[1]
        elif event == "start":
            stack.append({**stack[-1], **pending})
            pending = {}
            scopes[item] = stack[-1]
        else:
            stack.pop()
            root = item
    return root, scopes


def _resolve(value: str, scope: dict, target: str, *, schema_qname: bool) -> str:
    prefix, colon, local = value.partition(":")
    if not colon:
        default = scope.get("") if schema_qname else None
        return f"{{{default}}}{value}" if default else value
    uri = scope.get(prefix)
    if uri is None:
        return value
    own = uri in (target, BPMN) and not schema_qname
    return local if own else f"{{{uri}}}{local}"


def _is_reference(name: str) -> bool:
    return name in REFERENCE_ATTRIBUTES or name.endswith("Ref")


def _attributes(element, scope, target, root) -> list:
    kept = []
    for name, value in element.attrib.items():
        namespace = _local(name)[0]
        if name == XSI_TYPE:
            value = _resolve(value, scope, target, schema_qname=True)
        elif namespace == SOSE or (not namespace and not (root and name in TOOL_ATTRIBUTES)):
            if not namespace and _is_reference(name):
                value = _resolve(value, scope, target, schema_qname=False)
        else:
            continue
        kept.append((name, value))
    return sorted(kept)


def _canonical(element, scopes, target, root: bool) -> list:
    namespace, local = _local(element.tag)
    text = ((element.text or "") + "".join(c.tail or "" for c in element)).strip()
    if namespace == BPMN and local in REFERENCE_ELEMENTS:
        text = _resolve(text, scopes[element], target, schema_qname=False)
    children = sorted(
        (_canonical(c, scopes, target, False) for c in element
         if _local(c.tag)[0] in MODEL_NAMESPACES),
        key=_encode,
    )
    return [element.tag, _attributes(element, scopes[element], target, root), text, children]


def _encode(form: list) -> str:
    return json.dumps(form, ensure_ascii=False, separators=(",", ":"))


def semantic_fingerprint(document: bytes) -> str:
    root, scopes = _parse(document)
    form = _canonical(root, scopes, root.get("targetNamespace", ""), True)
    return "sha256:" + hashlib.sha256(_encode(form).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ the three sources


@cache
def _spec() -> str:
    return SPEC.read_text(encoding="utf-8")


def _section(heading: str) -> str:
    text = _spec()
    start = text.index(heading)
    following = text.find("\n## ", start + len(heading))
    return text[start:] if following == -1 else text[start:following]


def _spec_rows() -> list[tuple[str, str, str, str, str]]:
    rows = []
    for line in _section("## 2.").splitlines():
        match = ROW.match(line)
        if match:
            element, hosts, attribute, kind, required, _ = match.groups()
            rows.append((element, hosts, attribute.strip("`"), kind, required))
    return rows


def _xsd_declarations() -> dict[str, dict[str, tuple[str, str]]]:
    schema = ElementTree.parse(XSD).getroot()
    assert schema.get("targetNamespace") == SOSE
    declared = {}
    for element in schema.findall(f"{{{XS}}}element"):
        attributes = {
            a.get("name"): (a.get("type"), a.get("use", "optional"))
            for a in element.iter(f"{{{XS}}}attribute")
        }
        declared[element.get("name")] = attributes
    return declared


def _xsd_global_attributes() -> set[str]:
    schema = ElementTree.parse(XSD).getroot()
    return {a.get("name") for a in schema.findall(f"{{{XS}}}attribute")}


def _enumerations() -> dict[str, set[str]]:
    schema = ElementTree.parse(XSD).getroot()
    return {
        simple.get("name"): {e.get("value") for e in simple.iter(f"{{{XS}}}enumeration")}
        for simple in schema.findall(f"{{{XS}}}simpleType")
        if simple.find(f".//{{{XS}}}enumeration") is not None
    }


def _example() -> ElementTree.Element:
    return ElementTree.parse(EXAMPLE).getroot()


def _hosts(rows) -> dict[str, set[str]]:
    hosts: dict[str, set[str]] = {}
    for element, cell, *_ in rows:
        hosts[element] = set(re.findall(r"`(?:bpmn|sose):(\w+)`", cell))
    return hosts


def _sose_elements(root: ElementTree.Element):
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in root.iter():
        namespace, name = _local(element.tag)
        if namespace == SOSE:
            holder = parents[element]
            host = parents[holder] if _local(holder.tag) == (BPMN, "extensionElements") else holder
            yield name, element, _local(host.tag)[1]


# ---------------------------------------------------------------------------- tests


def test_spec_table_and_xsd_declare_the_same_closed_list() -> None:
    rows = _spec_rows()
    declared = _xsd_declarations()
    assert {r[0] for r in rows} == set(declared) | _xsd_global_attributes()
    for element, attributes in declared.items():
        documented = {r[2]: r[4] for r in rows if r[0] == element and r[2] != "—"}
        assert set(documented) == set(attributes), element
        for name, (_, use) in attributes.items():
            assert documented[name] == ("yes" if use == "required" else "no"), (element, name)


def test_example_uses_only_declared_elements_on_their_hosts() -> None:
    declared = _xsd_declarations()
    hosts = _hosts(_spec_rows())
    enums = _enumerations()
    used = set()
    for name, element, host in _sose_elements(_example()):
        used.add(name)
        assert name in declared, name
        assert host in hosts[name], (name, host)
        attributes = declared[name]
        assert set(element.attrib) <= set(attributes), name
        for attribute, (kind, use) in attributes.items():
            if use == "required":
                assert attribute in element.attrib, (name, attribute)
            enum = enums.get((kind or "").removeprefix("sose:"))
            if enum and attribute in element.attrib:
                assert element.attrib[attribute] in enum, (name, attribute)
    for element in _example().iter():
        for name, value in element.attrib.items():
            if _local(name)[0] == SOSE:
                used.add(_local(name)[1])
                assert _local(name)[1] in _xsd_global_attributes(), name
                assert _local(element.tag)[1] in hosts[_local(name)[1]], name
                assert value == "true", name
    assert used == set(declared) | _xsd_global_attributes(), "the example uses every entry"


def test_example_identity_follows_the_rules() -> None:
    root = _example()
    profile = root.find(f".//{{{SOSE}}}profile")
    organization = profile.get("organizationId")
    assert root.get("targetNamespace") == (
        f"https://github.com/brunolnetto/sose/collaborations/{organization}")
    assert all(p.get("isExecutable") == "false" for p in root.iter(f"{{{BPMN}}}process"))


def test_recorded_example_fingerprint_matches() -> None:
    recorded = re.search(r"`(sha256:[0-9a-f]{64})`", _section("## 4.")).group(1)
    assert recorded == semantic_fingerprint(EXAMPLE.read_bytes())


def _original() -> str:
    return EXAMPLE.read_text(encoding="utf-8")


def _tree(change):
    """A variant made on the parsed tree; ElementTree rewrites every prefix as ``nsN``."""
    def variant(_text: str) -> str:
        root = copy.deepcopy(_example())
        change(root)
        return ElementTree.tostring(root, encoding="unicode")
    return variant


def _first(root, namespace: str, name: str):
    return next(root.iter(f"{{{namespace}}}{name}"))


def _reverse_children(element) -> None:
    children = list(element)
    for child in children:
        element.remove(child)
    element.extend(reversed(children))


def _rename_prefix(text: str, old: str, new: str) -> str:
    return text.replace(f"{old}:", f"{new}:").replace(f'xmlns:{old}="', f'xmlns:{new}="')


CAMUNDA_MODELER = "http://camunda.org/schema/modeler/1.0"
CONDITION = (
    '<bpmn:sequenceFlow id="SF_1" sourceRef="S_order" targetRef="T_accept">'
    '<bpmn:conditionExpression xsi:type="bpmn:tFormalExpression">ok</bpmn:conditionExpression>'
    "</bpmn:sequenceFlow>"
)


def _with_condition(text: str) -> str:
    """The example with an ``xsi:type`` written as bpmn-js writes it."""
    text = text.replace(
        '<bpmn:sequenceFlow id="SF_1" sourceRef="S_order" targetRef="T_accept" />', CONDITION)
    return text.replace(
        "<bpmn:definitions ",
        '<bpmn:definitions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" ', 1)


def _stamp_platform(text: str) -> str:
    return text.replace(
        "<bpmn:definitions ",
        f'<bpmn:definitions xmlns:modeler="{CAMUNDA_MODELER}" '
        'modeler:executionPlatform="Camunda Cloud" modeler:executionPlatformVersion="8.5.0" ', 1)


def _add_vendor_extension(text: str) -> str:
    return text.replace(
        '<sose:entity entityType="sales_order" />',
        '<sose:entity entityType="sales_order" />'
        '<camunda:properties xmlns:camunda="http://camunda.org/schema/1.0/bpmn">'
        '<camunda:property name="colour" value="blue" /></camunda:properties>', 1)


def _rename_id(text: str) -> str:
    return text.replace('"T_accept"', '"Activity_1"')


LAYOUT_ONLY = {
    "shape moved": _tree(lambda r: _first(r, LAYOUT_NAMESPACES[1], "Bounds").set("x", "999")),
    "waypoint added": _tree(lambda r: ElementTree.SubElement(
        _first(r, LAYOUT_NAMESPACES[0], "BPMNEdge"), f"{{{LAYOUT_NAMESPACES[2]}}}waypoint",
        {"x": "1", "y": "2"})),
    "exporter stamped": _tree(lambda r: r.set("exporter", "Some Modeler")),
    "execution platform stamped": _stamp_platform,
    "vendor extension element added": _add_vendor_extension,
    "elements reordered": _tree(lambda r: _reverse_children(_first(r, BPMN, "process"))),
}
SEMANTIC = {
    "task renamed": _tree(lambda r: _first(r, BPMN, "task").set("name", "Accept order quickly")),
    "element id renamed": _rename_id,
    "contract version bumped": _tree(
        lambda r: _first(r, SOSE, "binding").set("contractVersion", "2")),
    "evidence reclassified": _tree(
        lambda r: _first(r, SOSE, "binding").set("evidence", "hypothetical")),
    "component reference changed": _tree(lambda r: _first(r, SOSE, "component").set(
        "componentId", "other_o2c")),
}


def _fingerprint(text: str) -> str:
    return semantic_fingerprint(text.encode("utf-8"))


@pytest.mark.parametrize("change", LAYOUT_ONLY.values(), ids=LAYOUT_ONLY.keys())
def test_layout_only_changes_keep_the_fingerprint(change) -> None:
    changed = change(_original())
    assert changed != _original()
    assert _fingerprint(changed) == _fingerprint(_original())


@pytest.mark.parametrize("change", SEMANTIC.values(), ids=SEMANTIC.keys())
def test_semantic_changes_change_the_fingerprint(change) -> None:
    assert _fingerprint(change(_original())) != _fingerprint(_original())


def test_formatting_and_prefixes_do_not_count() -> None:
    original = _original()
    reformatted = _rename_prefix(re.sub(r">\s+<", "><", original), "sose", "ext")
    assert reformatted != original
    assert _fingerprint(reformatted) == _fingerprint(original)


def test_an_xsi_type_prefix_rename_does_not_count_but_its_type_does() -> None:
    with_type = _with_condition(_original())
    assert _fingerprint(with_type) != _fingerprint(_original())
    assert _fingerprint(_rename_prefix(with_type, "bpmn", "model")) == _fingerprint(with_type)
    default_namespace = with_type.replace(
        'xsi:type="bpmn:tFormalExpression"', 'xsi:type="tFormalExpression" xmlns="' + BPMN + '"')
    assert _fingerprint(default_namespace) == _fingerprint(with_type)
    other_type = with_type.replace("bpmn:tFormalExpression", "bpmn:tExpression")
    assert _fingerprint(other_type) != _fingerprint(with_type)


def test_a_reference_prefixed_with_the_target_namespace_is_its_id() -> None:
    original = _original()
    prefixed = original.replace(
        "<bpmn:definitions ",
        '<bpmn:definitions xmlns:tns="https://github.com/brunolnetto/sose/collaborations/'
        'example_organization" ', 1).replace('processRef="Proc_O2C"', 'processRef="tns:Proc_O2C"')
    assert prefixed != original
    assert _fingerprint(prefixed) == _fingerprint(original)
    bpmn_prefixed = original.replace('processRef="Proc_O2C"', 'processRef="bpmn:Proc_O2C"')
    assert _fingerprint(bpmn_prefixed) == _fingerprint(original)


def test_every_documented_layout_and_semantic_example_is_tested() -> None:
    examples = _section("## 4.")
    for label in (*LAYOUT_ONLY, *SEMANTIC, "`xsi:type` prefix renamed",
                  "`xsi:type` changed to another type", "the `sose` prefix renamed"):
        assert label in examples, label


# ------------------------------------------------------------------- lexical types


def _xsd_patterns() -> dict[str, re.Pattern]:
    schema = ElementTree.parse(XSD).getroot()
    return {
        simple.get("name"): re.compile(simple.find(f".//{{{XS}}}pattern").get("value"))
        for simple in schema.findall(f"{{{XS}}}simpleType")
        if simple.find(f".//{{{XS}}}pattern") is not None
    }


def _lexically_valid(kind: str, value: str) -> bool:
    name = kind.removeprefix("sose:")
    if name in _enumerations():
        return value in _enumerations()[name]
    return _xsd_patterns()[name].fullmatch(value) is not None


LEXICAL = {
    "tPositiveInteger": (["1", "7", "999999999"],
                         ["0", "-1", "01", "+1", "1.0", "", " 1", "1000000000", "1" * 5000]),
    "tIdentifier": (["a", "o2c.fulfillment_requested", "owner:example_o2c"],
                    ["", "two words", " a", "a\n"]),
    "tExtensionVersion": (["1.0", "1.1", "1.12", "1.999999999"],
                          ["1", "1.", "1.01", "2.0", "0.1", "v1.0", "1.0.0",
                           "1." + "1" * 5000]),
}


@pytest.mark.parametrize("kind", LEXICAL)
def test_lexical_types_accept_and_refuse_as_specified(kind) -> None:
    accepted, refused = LEXICAL[kind]
    assert [v for v in accepted if not _lexically_valid(kind, v)] == []
    assert [v for v in refused if _lexically_valid(kind, v)] == []


def _value_errors(root: ElementTree.Element) -> list[tuple[str, str, str]]:
    declared = _xsd_declarations()
    return [
        (name, attribute, element.attrib[attribute])
        for name, element, _ in _sose_elements(root)
        for attribute, (kind, _) in declared[name].items()
        if attribute in element.attrib and not _lexically_valid(kind, element.attrib[attribute])
    ]


def test_example_values_have_their_lexical_types() -> None:
    assert _value_errors(_example()) == []


@pytest.mark.parametrize(("element", "attribute", "value"), [
    ("binding", "contractVersion", "0"),
    ("contract", "contractVersion", "01"),
    ("profile", "modelVersion", "1" * 10),
    ("profile", "extensionVersion", "1.01"),
    ("profile", "organizationId", "two words"),
    ("component", "processVersion", "-1"),
])
def test_a_malformed_value_is_refused(element, attribute, value) -> None:
    root = copy.deepcopy(_example())
    _first(root, SOSE, element).set(attribute, value)
    assert _value_errors(root) == [(element, attribute, value)]


# ------------------------------------------------------ internal and external parties


def _participant_errors(root: ElementTree.Element) -> list[str]:
    """Internal: ``processRef`` and a component; external: neither, and ``sose:external``."""
    errors = []
    for participant in root.iter(f"{{{BPMN}}}participant"):
        external = participant.get(f"{{{SOSE}}}external") == "true"
        component = participant.find(f"{{{BPMN}}}extensionElements/{{{SOSE}}}component")
        has_process = participant.get("processRef") is not None
        black_box = component is None and not has_process
        internal = component is not None and has_process
        if not (black_box if external else internal):
            errors.append(participant.get("id"))
    return errors


def test_example_participants_are_internal_or_external_never_both() -> None:
    root = _example()
    assert _participant_errors(root) == []
    kinds = {p.get("id"): p.get(f"{{{SOSE}}}external") is not None
             for p in root.iter(f"{{{BPMN}}}participant")}
    assert sorted(kinds.values()) == [False, False, True], "both kinds are exercised"


def _give_customer_a_process(root) -> None:
    next(p for p in root.iter(f"{{{BPMN}}}participant")
         if p.get("id") == "P_Customer").set("processRef", "Proc_O2C")


def _drop_component(root) -> None:
    participant = next(p for p in root.iter(f"{{{BPMN}}}participant")
                       if p.get("id") == "P_WF")
    participant.remove(participant.find(f"{{{BPMN}}}extensionElements"))


@pytest.mark.parametrize(("change", "culprit"), [
    (lambda r: next(p for p in r.iter(f"{{{BPMN}}}participant") if p.get("id") == "P_O2C")
     .set(f"{{{SOSE}}}external", "true"), "P_O2C"),
    (_give_customer_a_process, "P_Customer"),
    (_drop_component, "P_WF"),
], ids=["external with a component", "external with a process", "internal without component"])
def test_a_participant_of_neither_or_both_kinds_is_refused(change, culprit) -> None:
    root = copy.deepcopy(_example())
    change(root)
    assert _participant_errors(root) == [culprit]
