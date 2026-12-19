"""Document-level checks: one collaboration, its profile, identity and references (#922).

These need no SOSE registry. Identity follows the extension specification §3;
references are checked so that a broken diagram is never handed to #923.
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
from sose.modeling.bpmn.namespaces import (
    BPMN,
    BPMNDI,
    SOSE,
    TARGET_NAMESPACE_PREFIX,
    qualified,
    split,
)

REFERENCE_ATTRIBUTES = frozenset({
    "sourceRef", "targetRef", "processRef", "dataObjectRef", "dataStoreRef",
    "messageRef", "attachedToRef", "default", "bpmnElement",
})
REFERENCE_CHILDREN = frozenset({"incoming", "outgoing", "flowNodeRef", "sourceRef",
                                "targetRef"})


def _local_id(reference: str) -> str:
    """BPMN writes some references as QNames (``tns:Proc``); ids are NCNames."""
    return reference.rpartition(":")[2]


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
        for name in REFERENCE_ATTRIBUTES & element.attrib.keys():
            yield owner, name, _local_id(element.attrib[name])
        if namespace == BPMN and local in REFERENCE_CHILDREN:
            yield owner, local, _local_id((element.text or "").strip())
        stack.extend((child, child.get("id", owner)) for child in element)


def _dangling(root: ElementTree.Element) -> list[Diagnostic]:
    known = {e.get("id") for e in _identified(root)}
    return [invalid(owner, f"{what} names {target!r}, which no element has as its id",
                    PROFILE_RULES)
            for owner, what, target in _references(root) if target not in known]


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
    return [*found, *_duplicate_ids(root), *_dangling(root), *_collaboration(root)]
