"""The construct table of the BPMN-SOSE modelling profile v1, as data (#916, #922).

``SUPPORTED`` holds the BPMN elements the profile admits as documentation, static mapping
or conditional mapping (categories D, S and C), together with the structural children
those need. ``UNSUPPORTED`` holds category X. The profile is closed: a BPMN element in
neither set is also unsupported, so admitting one takes a profile revision.

The walk below never descends into ``bpmn:extensionElements`` (``extension`` checks
those) or into diagram interchange, which is layout only. An element without an id is
reported on its nearest identified owner with its path, so two of them stay two findings.
"""

from __future__ import annotations

from collections.abc import Iterator
from xml.etree import ElementTree

from sose.modeling.bpmn.diagnostics import (
    EXTENSION_RULES,
    PROFILE_RULES,
    WARNING,
    Diagnostic,
    invalid,
    unsupported,
)
from sose.modeling.bpmn.locations import located, where
from sose.modeling.bpmn.namespaces import (
    BPMN,
    LAYOUT,
    NEUTRAL_ATTRIBUTES,
    SOSE,
    qualified,
    split,
)

PROFILE_REVIEW = "docs/architecture/bpmn-sose-modeling-profile-v1.md §5.1"

SUPPORTED = frozenset({
    # Collaboration and participants (S, D).
    "definitions", "collaboration", "participant", "messageFlow", "message",
    # Processes, lanes and activities (S, D, C).
    "process", "laneSet", "lane", "childLaneSet", "flowNodeRef",
    "task", "userTask", "manualTask", "serviceTask", "subProcess", "sequenceFlow",
    "conditionExpression",
    # Gateways (D).
    "exclusiveGateway", "parallelGateway", "inclusiveGateway",
    # Events (D, S, C).
    "startEvent", "intermediateCatchEvent", "intermediateThrowEvent", "endEvent",
    "messageEventDefinition", "timerEventDefinition", "timeDate", "timeCycle",
    "timeDuration",
    # Data (D).
    "dataObject", "dataObjectReference", "dataStoreReference", "dataStore",
    "dataInputAssociation", "dataOutputAssociation",
    # Structure shared by the above.
    "extensionElements", "documentation", "incoming", "outgoing", "sourceRef",
    "targetRef",
})

UNSUPPORTED = frozenset({
    "callActivity", "eventBasedGateway", "complexGateway",
    "error", "errorEventDefinition", "escalation", "escalationEventDefinition",
    "compensateEventDefinition", "transaction", "adHocSubProcess",
    "choreography", "choreographyTask", "subChoreography", "callChoreography",
    "conversation", "subConversation", "callConversation", "conversationLink",
    "signal", "signalEventDefinition", "conditionalEventDefinition",
    "multiInstanceLoopCharacteristics",
})


def _is_layout(element: ElementTree.Element) -> bool:
    return split(element.tag)[0] in LAYOUT


def _opaque(element: ElementTree.Element) -> bool:
    namespace, local = split(element.tag)
    return namespace != BPMN or local == "extensionElements"


def _walk(root: ElementTree.Element) -> Iterator[tuple[ElementTree.Element, str, str]]:
    """Every element outside extensions and DI, with its owner's id and its path."""
    return located(root, skip=_is_layout, prune=_opaque)


def _element_diagnostics(
    element: ElementTree.Element, owner: str, at: str
) -> list[Diagnostic]:
    namespace, local = split(element.tag)
    if namespace == SOSE:
        return [invalid(owner, f"sose:{local}{at} must sit inside bpmn:extensionElements",
                        EXTENSION_RULES)]
    if namespace != BPMN:
        return [invalid(owner, f"foreign element {element.tag}{at} outside "
                               "bpmn:extensionElements", PROFILE_RULES)]
    if local in UNSUPPORTED:
        return [unsupported(owner, f"bpmn:{local}{at} is unsupported in profile v1 "
                                   "(category X)", PROFILE_RULES)]
    if local not in SUPPORTED:
        return [unsupported(owner, f"bpmn:{local}{at} is not part of profile v1",
                            PROFILE_RULES)]
    return _conditions(element, local, owner)


def _conditions(element: ElementTree.Element, local: str, owner: str) -> list[Diagnostic]:
    if local == "process" and element.get("isExecutable") != "false":
        return [unsupported(owner, 'every process must declare isExecutable="false"',
                            PROFILE_REVIEW)]
    if local == "timerEventDefinition" and element.find(
        f"{qualified(BPMN, 'extensionElements')}/{qualified(SOSE, 'timer')}"
    ) is None:
        return [unsupported(owner, "a timer is mapped only with an explicit sose:timer clock",
                            PROFILE_RULES)]
    return []


def _foreign_attributes(
    element: ElementTree.Element, owner: str, at: str
) -> list[Diagnostic]:
    found = []
    for name in element.attrib:
        namespace = split(name)[0]
        if namespace and namespace not in NEUTRAL_ATTRIBUTES and namespace != SOSE:
            found.append(unsupported(owner, f"foreign attribute {name}{at} is ignored",
                                     PROFILE_RULES, WARNING))
    return found


def construct_diagnostics(root: ElementTree.Element) -> list[Diagnostic]:
    found: list[Diagnostic] = []
    for element, owner, path in _walk(root):
        at = where(element, path)
        found.extend(_element_diagnostics(element, owner, at))
        found.extend(_foreign_attributes(element, owner, at))
    return found
