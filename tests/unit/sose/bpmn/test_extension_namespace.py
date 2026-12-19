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
ROW = re.compile(r"^\| `(\w+)` \| (.+?) \| (`\w+`|—) \| (.+?) \| (yes|no|—) \| (.+) \|$")


# ------------------------------------------------------------ semantic fingerprint


def _local(tag: str) -> tuple[str, str]:
    namespace, _, name = tag[1:].partition("}") if tag.startswith("{") else ("", "", tag)
    return namespace, name


def _canonical(element: ElementTree.Element, root: bool) -> list | None:
    if _local(element.tag)[0] in LAYOUT_NAMESPACES:
        return None
    attributes = sorted(
        (name, value) for name, value in element.attrib.items()
        if not (root and name in TOOL_ATTRIBUTES)
    )
    children = [_canonical(child, False) for child in element]
    kept = sorted(
        (c for c in children if c is not None),
        key=lambda c: json.dumps(c, ensure_ascii=False, separators=(",", ":")),
    )
    return [element.tag, attributes, (element.text or "").strip(), kept]


def semantic_fingerprint(document: bytes) -> str:
    root = ElementTree.fromstring(document)
    encoded = json.dumps(_canonical(root, True), ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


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


def _variant(change) -> bytes:
    root = copy.deepcopy(_example())
    change(root)
    return ElementTree.tostring(root)


def _first(root, namespace: str, name: str):
    return next(root.iter(f"{{{namespace}}}{name}"))


def _reverse_children(element) -> None:
    children = list(element)
    for child in children:
        element.remove(child)
    element.extend(reversed(children))


LAYOUT_ONLY = {
    "shape moved": lambda r: _first(r, LAYOUT_NAMESPACES[1], "Bounds").set("x", "999"),
    "waypoint added": lambda r: ElementTree.SubElement(
        _first(r, LAYOUT_NAMESPACES[0], "BPMNEdge"), f"{{{LAYOUT_NAMESPACES[2]}}}waypoint",
        {"x": "1", "y": "2"}),
    "exporter stamped": lambda r: r.set("exporter", "Some Modeler"),
    "elements reordered": lambda r: _reverse_children(_first(r, BPMN, "process")),
}
SEMANTIC = {
    "task renamed": lambda r: _first(r, BPMN, "task").set("name", "Accept order quickly"),
    "contract version bumped": lambda r: _first(r, SOSE, "binding").set("contractVersion", "2"),
    "evidence reclassified": lambda r: _first(r, SOSE, "binding").set("evidence", "hypothetical"),
    "component reference changed": lambda r: _first(r, SOSE, "component").set(
        "componentId", "other_o2c"),
}


@pytest.mark.parametrize("change", LAYOUT_ONLY.values(), ids=LAYOUT_ONLY.keys())
def test_layout_only_changes_keep_the_fingerprint(change) -> None:
    assert semantic_fingerprint(_variant(change)) == semantic_fingerprint(EXAMPLE.read_bytes())


@pytest.mark.parametrize("change", SEMANTIC.values(), ids=SEMANTIC.keys())
def test_semantic_changes_change_the_fingerprint(change) -> None:
    assert semantic_fingerprint(_variant(change)) != semantic_fingerprint(EXAMPLE.read_bytes())


def test_formatting_and_prefixes_do_not_count() -> None:
    original = EXAMPLE.read_text(encoding="utf-8")
    reformatted = re.sub(r">\s+<", "><", original).replace("sose:", "ext:").replace(
        'xmlns:sose="', 'xmlns:ext="')
    assert reformatted != original
    assert semantic_fingerprint(reformatted.encode()) == semantic_fingerprint(original.encode())


def test_every_documented_layout_and_semantic_example_is_tested() -> None:
    examples = _section("## 4.")
    for label in (*LAYOUT_ONLY, *SEMANTIC):
        assert label in examples, label
