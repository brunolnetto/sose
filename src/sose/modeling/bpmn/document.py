"""Document-level checks: one collaboration, its profile, identity and references (#922).

These need no SOSE registry. Identity follows the extension specification §3;
references are checked so that a broken diagram is never handed to #923. Reference values
arrive resolved by the reader (``qnames``), so a prefix bound to the file's own namespace
is already gone. Every element the model is built from needs an id, and a message flow
both ends, so that ``builder`` never meets a missing value.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from xml.etree import ElementTree

from sose.modeling.bpmn.constructs import PROFILE_REVIEW
from sose.modeling.bpmn.diagnostics import (
    IDENTITY_RULES,
    PROFILE_RULES,
    Diagnostic,
    invalid,
    unsupported,
)
from sose.modeling.bpmn.locations import located, where
from sose.modeling.bpmn.namespaces import (
    BPMN,
    BPMNDI,
    SOSE,
    TARGET_NAMESPACE_PREFIX,
    qualified,
    split,
)
from sose.modeling.bpmn.qnames import (
    DI_REFERENCE_ATTRIBUTES,
    REFERENCE_ATTRIBUTES,
    REFERENCE_ELEMENTS,
)

# Elements the model is built from; each needs an id (``builder``).
MAPPED = frozenset({
    "collaboration", "participant", "messageFlow", "process", "startEvent",
    "intermediateCatchEvent", "intermediateThrowEvent", "endEvent", "dataObjectReference",
})
REQUIRED_ATTRIBUTES = {"messageFlow": ("sourceRef", "targetRef")}
# The only elements a bpmn:timerEventDefinition may sit in; both are MAPPED, so they
# carry the id the timer falls back to (``builder``).
TIMER_HOSTS = frozenset({"startEvent", "intermediateCatchEvent"})
CHECKED_REFERENCES = REFERENCE_ATTRIBUTES | DI_REFERENCE_ATTRIBUTES


def _identified(root: ElementTree.Element) -> Iterator[ElementTree.Element]:
    return (e for e in root.iter() if e.get("id") is not None)


def _duplicate_ids(root: ElementTree.Element) -> list[Diagnostic]:
    counts = Counter(e.get("id") for e in _identified(root))
    return [invalid(element_id, f"id {element_id!r} is used {count} times", PROFILE_RULES)
            for element_id, count in counts.items() if count > 1]


def _references(root: ElementTree.Element) -> Iterator[tuple[str, str, str]]:
    """``(owner id, what, referenced id)`` for every reference in the model and DI."""
    stack = [(root, root.get("id", ""))]
    while stack:
        element, owner = stack.pop()
        namespace, local = split(element.tag)
        if namespace not in (BPMN, BPMNDI):
            continue
        for name in CHECKED_REFERENCES & element.attrib.keys():
            yield owner, name, element.attrib[name]
        if namespace == BPMN and local in REFERENCE_ELEMENTS:
            yield owner, local, (element.text or "").strip()
        stack.extend((child, child.get("id", owner)) for child in element)


def _dangling(root: ElementTree.Element) -> list[Diagnostic]:
    """A prefixed value left after resolution was already reported by the reader."""
    known = {e.get("id") for e in _identified(root)}
    return [invalid(owner, f"{what} names {target!r}, which no element has as its id",
                    PROFILE_RULES)
            for owner, what, target in _references(root)
            if target not in known and ":" not in target]


def _outside_model(element: ElementTree.Element) -> bool:
    return split(element.tag)[0] != BPMN


def _is_extension(element: ElementTree.Element) -> bool:
    return element.tag == qualified(BPMN, "extensionElements")


def model_elements(
    root: ElementTree.Element,
) -> Iterator[tuple[ElementTree.Element, str, str]]:
    """The BPMN elements the model is built from: never inside extensions or DI."""
    return located(root, skip=_outside_model, prune=_is_extension)


def _missing_attributes(root: ElementTree.Element) -> list[Diagnostic]:
    found = []
    for element, owner, path in model_elements(root):
        local = split(element.tag)[1]
        if local in MAPPED and not element.get("id"):
            found.append(invalid(owner, f"bpmn:{local} at {path} needs an id", PROFILE_RULES))
        found.extend(
            invalid(owner, f"bpmn:{local}{where(element, path)} requires {name}",
                    PROFILE_RULES)
            for name in REQUIRED_ATTRIBUTES.get(local, ()) if not element.get(name))
    return found


def _profile_identity(
    root: ElementTree.Element, collaboration: ElementTree.Element
) -> list[Diagnostic]:
    profile = collaboration.find(
        f"{qualified(BPMN, 'extensionElements')}/{qualified(SOSE, 'profile')}")
    collaboration_id = collaboration.get("id", "")
    if profile is None:
        return [invalid(collaboration_id, "the collaboration has no sose:profile, so it is "
                                          "not a profile v1 file", IDENTITY_RULES)]
    organization = profile.get("organizationId")
    expected = f"{TARGET_NAMESPACE_PREFIX}{organization}"
    if organization and root.get("targetNamespace") != expected:
        return [invalid(root.get("id", ""), f"targetNamespace must be {expected!r}",
                        IDENTITY_RULES)]
    return []


def _collaboration(root: ElementTree.Element) -> list[Diagnostic]:
    collaborations = root.findall(qualified(BPMN, "collaboration"))
    if not collaborations:
        return [invalid(root.get("id", ""), "the file has no bpmn:collaboration",
                        IDENTITY_RULES)]
    found = [unsupported(extra.get("id", ""), "profile v1 admits one collaboration per "
                                              "file: one organization", PROFILE_REVIEW)
             for extra in collaborations[1:]]
    return [*found, *_profile_identity(root, collaborations[0])]


def document_diagnostics(root: ElementTree.Element) -> list[Diagnostic]:
    found = []
    if not root.get("id"):
        found.append(invalid("", "bpmn:definitions needs a stable id", IDENTITY_RULES))
    return [*found, *_duplicate_ids(root), *_dangling(root), *_missing_attributes(root),
            *_misplaced_timers(root), *_collaboration(root)]


def _misplaced_timers(root: ElementTree.Element) -> list[Diagnostic]:
    """A timer definition belongs in a start or intermediate catch event, nowhere else."""
    timer = qualified(BPMN, "timerEventDefinition")
    return [
        unsupported(owner, f"bpmn:timerEventDefinition{where(child, path)} is mapped only "
                    "inside a bpmn:startEvent or bpmn:intermediateCatchEvent", PROFILE_RULES)
        for element, owner, path in model_elements(root)
        # Content of bpmn:extensionElements is not the model; a timer there is ignored.
        if split(element.tag)[1] not in TIMER_HOSTS | {"extensionElements"}
        for child in element if child.tag == timer
    ]
