"""Build the model from a tree that produced no error diagnostic (#922)."""

from __future__ import annotations

from collections.abc import Iterator
from xml.etree import ElementTree

from sose.modeling.bpmn.extension import MESSAGE_EVENTS
from sose.modeling.bpmn.model import (
    Binding,
    Collaboration,
    ComponentRef,
    ContractRef,
    EntityRef,
    MessageEvent,
    MessageFlow,
    Participant,
    Process,
    Profile,
    Timer,
)
from sose.modeling.bpmn.namespaces import BPMN, SOSE, qualified, split

_EXTENSIONS = qualified(BPMN, "extensionElements")


def _extension(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    return element.find(f"{_EXTENSIONS}/{qualified(SOSE, name)}")


def _optional_int(value: str | None) -> int | None:
    return None if value is None else int(value)


def _ref(value: str | None) -> str | None:
    return None if value is None else value.rpartition(":")[2]


def _component(participant: ElementTree.Element) -> ComponentRef | None:
    element = _extension(participant, "component")
    if element is None:
        return None
    return ComponentRef(
        component_id=element.attrib["componentId"],
        domain=element.get("domain"),
        owner_id=element.get("ownerId"),
        process_version=_optional_int(element.get("processVersion")),
        statechart_types=tuple(
            s.attrib["statechartType"] for s in element.findall(qualified(SOSE, "statechart"))
        ),
    )


def _participant(element: ElementTree.Element) -> Participant:
    return Participant(
        element_id=element.attrib["id"],
        name=element.get("name"),
        process_ref=_ref(element.get("processRef")),
        component=_component(element),
        external=element.get(qualified(SOSE, "external")) == "true",
    )


def _message_flow(element: ElementTree.Element) -> MessageFlow:
    binding = _extension(element, "binding")
    return MessageFlow(
        element_id=element.attrib["id"],
        name=element.get("name"),
        source_ref=_ref(element.attrib["sourceRef"]),
        target_ref=_ref(element.attrib["targetRef"]),
        binding=None if binding is None else Binding(
            binding.attrib["contractName"], int(binding.attrib["contractVersion"]),
            binding.attrib["evidence"]),
    )


def _message_events(process: ElementTree.Element) -> Iterator[MessageEvent]:
    for element in process.iter():
        local = split(element.tag)[1]
        if local in MESSAGE_EVENTS and element.find(
                qualified(BPMN, "messageEventDefinition")) is not None:
            contract = _extension(element, "contract")
            yield MessageEvent(
                element.attrib["id"], local, process.attrib["id"],
                None if contract is None else ContractRef(
                    contract.attrib["contractName"], int(contract.attrib["contractVersion"])),
            )


def _timers(process: ElementTree.Element) -> Iterator[Timer]:
    for event in process.iter():
        for definition in event.findall(qualified(BPMN, "timerEventDefinition")):
            timer = _extension(definition, "timer")
            yield Timer(definition.get("id", event.attrib["id"]), event.attrib["id"],
                        process.attrib["id"], timer.attrib["clock"], timer.get("jobId"))


def _entities(process: ElementTree.Element) -> Iterator[EntityRef]:
    for element in process.iter(qualified(BPMN, "dataObjectReference")):
        entity = _extension(element, "entity")
        if entity is not None:
            yield EntityRef(element.attrib["id"], process.attrib["id"],
                            entity.attrib["entityType"])


def _sorted(items) -> tuple:
    return tuple(sorted(items, key=lambda item: item.element_id))


def build(root: ElementTree.Element) -> Collaboration:
    collaboration = root.find(qualified(BPMN, "collaboration"))
    profile = _extension(collaboration, "profile")
    processes = root.findall(qualified(BPMN, "process"))
    return Collaboration(
        definitions_id=root.attrib["id"],
        target_namespace=root.attrib["targetNamespace"],
        collaboration_id=collaboration.attrib["id"],
        profile=Profile(profile.attrib["extensionVersion"], profile.attrib["organizationId"],
                        int(profile.attrib["modelVersion"])),
        participants=_sorted(
            _participant(p) for p in collaboration.findall(qualified(BPMN, "participant"))),
        processes=_sorted(Process(p.attrib["id"], p.get("name")) for p in processes),
        message_flows=_sorted(
            _message_flow(f) for f in collaboration.findall(qualified(BPMN, "messageFlow"))),
        message_events=_sorted(e for p in processes for e in _message_events(p)),
        timers=_sorted(t for p in processes for t in _timers(p)),
        entities=_sorted(e for p in processes for e in _entities(p)),
    )
