"""The closed list of the SOSE BPMN extension v1, as data, and its checks (#918, #922).

``ELEMENTS`` and ``GLOBAL_ATTRIBUTES`` mirror
``docs/architecture/bpmn-sose-extension-v1.md`` §2 and ``bpmn/sose-bpmn-ext-v1.xsd``; a
test keeps the three in step. An unknown entry is ``UNSUPPORTED_CONSTRUCT``, because the
list is closed; a known entry used wrongly (missing or malformed attribute, wrong host,
duplicate) is ``INVALID_BPMN``. Elements of any other namespace inside
``bpmn:extensionElements`` belong to other tools and are ignored with a warning.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from xml.etree import ElementTree

from sose.modeling.bpmn.diagnostics import (
    EXTENSION_RULES,
    VERSION_RULES,
    WARNING,
    Diagnostic,
    invalid,
    unsupported,
)
from sose.modeling.bpmn.namespaces import BPMN, SOSE, qualified, split

SUPPORTED_MINOR = 0
EVIDENCE = (
    "implemented_tested",
    "implemented_not_admitted",
    "documented_not_implemented",
    "hypothetical",
)
CLOCKS = ("logical", "wall")
MESSAGE_EVENTS = frozenset(
    {"startEvent", "intermediateCatchEvent", "intermediateThrowEvent", "endEvent"})

_PATTERNS = {
    "identifier": re.compile(r"\S+"),
    # At most nine digits (extension specification §4.2), so int() is always safe.
    "positive_integer": re.compile(r"[1-9][0-9]{0,8}"),
    "version": re.compile(r"1\.(0|[1-9][0-9]{0,8})"),
    "evidence": re.compile("|".join(EVIDENCE)),
    "clock": re.compile("|".join(CLOCKS)),
    "true": re.compile("true"),
}


@dataclass(frozen=True, slots=True)
class Attribute:
    kind: str
    required: bool


@dataclass(frozen=True, slots=True)
class ExtensionElement:
    hosts: frozenset[str]
    attributes: Mapping[str, Attribute]
    children: frozenset[str] = frozenset()


def _required(kind: str) -> Attribute:
    return Attribute(kind, True)


def _optional(kind: str) -> Attribute:
    return Attribute(kind, False)


_CONTRACT = {"contractName": _required("identifier"),
             "contractVersion": _required("positive_integer")}

ELEMENTS: Mapping[str, ExtensionElement] = {
    "profile": ExtensionElement(frozenset({"collaboration"}), {
        "extensionVersion": _required("version"),
        "organizationId": _required("identifier"),
        "modelVersion": _required("positive_integer"),
    }),
    "component": ExtensionElement(frozenset({"participant"}), {
        "componentId": _required("identifier"),
        "domain": _optional("identifier"),
        "ownerId": _optional("identifier"),
        "processVersion": _optional("positive_integer"),
    }, frozenset({"statechart"})),
    "statechart": ExtensionElement(frozenset({"sose:component"}), {
        "statechartType": _required("identifier"),
    }),
    "binding": ExtensionElement(frozenset({"messageFlow"}), {
        **_CONTRACT, "evidence": _required("evidence"),
    }),
    "contract": ExtensionElement(MESSAGE_EVENTS, dict(_CONTRACT)),
    "timer": ExtensionElement(frozenset({"timerEventDefinition"}), {
        "clock": _required("clock"),
        "jobId": _optional("identifier"),
    }),
    "entity": ExtensionElement(frozenset({"dataObjectReference"}), {
        "entityType": _required("identifier"),
    }),
}
GLOBAL_ATTRIBUTES: Mapping[str, ExtensionElement] = {
    "external": ExtensionElement(frozenset({"participant"}), {"external": _required("true")}),
}


def _host_accepts(spec: ExtensionElement, host: ElementTree.Element) -> bool:
    local = split(host.tag)[1]
    if local not in spec.hosts:
        return False
    if local in MESSAGE_EVENTS:
        return host.find(qualified(BPMN, "messageEventDefinition")) is not None
    return True


def _value_diagnostics(
    name: str, value: str, attribute: Attribute, owner: str, label: str
) -> list[Diagnostic]:
    if not _PATTERNS[attribute.kind].fullmatch(value):
        return [invalid(owner, f"{label} {name}={value!r} is not a valid {attribute.kind}",
                        EXTENSION_RULES)]
    if attribute.kind == "version" and int(value.split(".")[1]) > SUPPORTED_MINOR:
        return [unsupported(owner, f"extension version {value} is later than "
                                   f"1.{SUPPORTED_MINOR}, so it cannot be checked",
                            VERSION_RULES)]
    return []


def _attribute_diagnostics(
    element: ElementTree.Element, spec: ExtensionElement, owner: str, label: str
) -> list[Diagnostic]:
    found = []
    for name, value in element.attrib.items():
        attribute = spec.attributes.get(name)
        if attribute is None:
            found.append(unsupported(owner, f"{label} has no attribute {name} in v1",
                                     EXTENSION_RULES))
        else:
            found.extend(_value_diagnostics(name, value, attribute, owner, label))
    for name, attribute in spec.attributes.items():
        if attribute.required and name not in element.attrib:
            found.append(invalid(owner, f"{label} requires {name}", EXTENSION_RULES))
    return found


def _children_diagnostics(
    element: ElementTree.Element, spec: ExtensionElement, owner: str, label: str
) -> list[Diagnostic]:
    found = []
    for child in element:
        namespace, local = split(child.tag)
        if namespace != SOSE or local not in spec.children:
            found.append(invalid(owner, f"{label} may not contain {child.tag}",
                                 EXTENSION_RULES))
        else:
            found.extend(_attribute_diagnostics(
                child, ELEMENTS[local], owner, f"sose:{local}"))
    return found


def _element_diagnostics(
    element: ElementTree.Element, host: ElementTree.Element, owner: str
) -> list[Diagnostic]:
    local = split(element.tag)[1]
    label = f"sose:{local}"
    spec = ELEMENTS.get(local)
    if spec is None:
        return [unsupported(owner, f"{label} is not in the closed v1 list", EXTENSION_RULES)]
    if not _host_accepts(spec, host):
        return [invalid(owner, f"{label} may not extend bpmn:{split(host.tag)[1]}",
                        EXTENSION_RULES)]
    return [*_attribute_diagnostics(element, spec, owner, label),
            *_children_diagnostics(element, spec, owner, label)]


def _extensions_of(host: ElementTree.Element, holder: ElementTree.Element) -> list[Diagnostic]:
    owner = host.get("id", "")
    found = []
    names = Counter()
    for element in holder:
        namespace, local = split(element.tag)
        if namespace != SOSE:
            found.append(unsupported(owner, f"vendor extension {element.tag} is ignored",
                                     EXTENSION_RULES, WARNING))
            continue
        names[local] += 1
        found.extend(_element_diagnostics(element, host, owner))
    found.extend(
        invalid(owner, f"sose:{name} appears {count} times on one element", EXTENSION_RULES)
        for name, count in names.items() if count > 1
    )
    return found


def _global_attribute_diagnostics(element: ElementTree.Element) -> list[Diagnostic]:
    owner = element.get("id", "")
    found = []
    for name, value in element.attrib.items():
        namespace, local = split(name)
        if namespace != SOSE:
            continue
        spec = GLOBAL_ATTRIBUTES.get(local)
        if spec is None:
            found.append(unsupported(owner, f"sose:{local} is not in the closed v1 list",
                                     EXTENSION_RULES))
        elif not _host_accepts(spec, element):
            found.append(invalid(owner, f"sose:{local} may not mark bpmn:"
                                        f"{split(element.tag)[1]}", EXTENSION_RULES))
        else:
            found.extend(_value_diagnostics(
                local, value, spec.attributes[local], owner, f"sose:{local}"))
    return found


def _external_component(element: ElementTree.Element) -> list[Diagnostic]:
    component = element.find(
        f"{qualified(BPMN, 'extensionElements')}/{qualified(SOSE, 'component')}")
    if element.get(qualified(SOSE, "external")) is not None and component is not None:
        return [invalid(element.get("id", ""), "a participant is either sose:external "
                                               "or a sose:component, not both",
                        EXTENSION_RULES)]
    return []


def extension_diagnostics(root: ElementTree.Element) -> list[Diagnostic]:
    found: list[Diagnostic] = []
    holder_tag = qualified(BPMN, "extensionElements")
    for host in root.iter():
        if split(host.tag)[0] != BPMN:
            continue
        found.extend(_global_attribute_diagnostics(host))
        for holder in host.findall(holder_tag):
            found.extend(_extensions_of(host, holder))
    for participant in root.iter(qualified(BPMN, "participant")):
        found.extend(_external_component(participant))
    return found
