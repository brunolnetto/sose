"""Resolve message flows and message events against manifests and consumers (#923, PR 1).

A flow whose contract exists nowhere is ``UNRESOLVED_CONTRACT``. A contract that exists
but at another version, in the other direction or for another source domain is
``CONTRACT_MISMATCH``. A side that simply does not attest the contract is admission's
refusal and is left to the admission bridge (``NOT_ADMITTED``, #923 PR 2), except where
the flow's evidence class claims it: then it is ``INCOMPLETE_EVIDENCE``.

The three attestation conditions are the ones ``_require_boundary_attested`` applies; PR 2
adds the equivalence test that keeps them from drifting.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

from sose.examples.process_manifest import ProcessEvidence
from sose.modeling.bpmn.diagnostics import (
    CONTRACT_MISMATCH,
    EVIDENCE_RULES,
    FLOW_RULES,
    INCOMPLETE_EVIDENCE,
    UNRESOLVED_CONTRACT,
    WARNING,
    Diagnostic,
    finding,
)
from sose.modeling.bpmn.model import Collaboration, MessageFlow, Participant

UNCHECKED_EVIDENCE = frozenset({"hypothetical", "documented_not_implemented"})
EXECUTED_EVIDENCE = frozenset({"implemented_tested", "implemented_not_admitted"})
_SENDING_EVENTS = frozenset({"endEvent", "intermediateThrowEvent"})
_EVIDENCE_FLAG = {"egress": ProcessEvidence.EGRESS_CONTRACTS,
                  "ingress": ProcessEvidence.INGRESS_CONTRACTS}


def _attests(manifest: Any, direction: str, contract: str) -> bool:
    return (manifest is not None
            and _EVIDENCE_FLAG[direction] in manifest.evidence
            and contract in getattr(manifest, f"{direction}_contracts")
            and bool(manifest.contract_sources(direction, contract)))


def _versions(contracts: Iterator[str] | frozenset[str], name: str) -> set[int]:
    prefix = f"{name}.v"
    return {int(c[len(prefix):]) for c in contracts
            if c.startswith(prefix) and c[len(prefix):].isdigit()}


def _known(name: str, registries: Any, source: str, destination: str) -> bool:
    for manifest in registries.manifests.values():
        if _versions(manifest.egress_contracts | manifest.ingress_contracts, name):
            return True
    handlers = (registries.consumers.contracts_for(destination)
                | registries.consumers.contracts_for_source(
                    source_domain=source, destination_domain=destination))
    return any(n == name for n, _ in handlers)


def _side_mismatch(flow: MessageFlow, manifest: Any, direction: str, domain: str
                   ) -> list[Diagnostic]:
    binding = flow.binding
    contract = f"{binding.contract_name}.v{binding.contract_version}"
    if manifest is None or contract in getattr(manifest, f"{direction}_contracts"):
        return []
    other = "ingress" if direction == "egress" else "egress"
    found = []
    versions = _versions(getattr(manifest, f"{direction}_contracts"), binding.contract_name)
    if versions:
        found.append(finding(CONTRACT_MISMATCH, flow.element_id,
                             f"{domain} declares {direction} of {binding.contract_name} at "
                             f"{sorted(versions)}, not v{binding.contract_version}",
                             FLOW_RULES))
    if contract in getattr(manifest, f"{other}_contracts"):
        found.append(finding(CONTRACT_MISMATCH, flow.element_id,
                             f"{domain} declares {contract} as {other}, not {direction}",
                             FLOW_RULES))
    return found


def _handler_mismatch(flow: MessageFlow, producer: Any, consumer: Any, consumers: Any
                      ) -> list[Diagnostic]:
    binding = flow.binding
    key = (binding.contract_name, binding.contract_version)
    exact = consumers.contracts_for_source(source_domain=producer.domain,
                                           destination_domain=consumer.domain)
    if key in exact:
        return []
    found = []
    if key in consumers.contracts_for(consumer.domain):
        found.append(finding(CONTRACT_MISMATCH, flow.element_id,
                             f"{consumer.domain} handles {binding.contract_name}"
                             f".v{binding.contract_version} only for another or no source "
                             f"domain, not {producer.domain}", FLOW_RULES))
    versions = {v for n, v in exact if n == binding.contract_name}
    if versions:
        found.append(finding(CONTRACT_MISMATCH, flow.element_id,
                             f"the {producer.domain} -> {consumer.domain} handler accepts "
                             f"{binding.contract_name} at {sorted(versions)}, not "
                             f"v{binding.contract_version}", FLOW_RULES))
    return found


def _evidence(flow: MessageFlow, producer: Any, consumer: Any, registries: Any
              ) -> list[Diagnostic]:
    binding = flow.binding
    contract = f"{binding.contract_name}.v{binding.contract_version}"
    executable = (binding.contract_name, binding.contract_version) in (
        registries.consumers.contracts_for_source(source_domain=producer.domain,
                                                  destination_domain=consumer.domain))
    missing = [] if executable else ["a handler for the exact source and destination"]
    if binding.evidence == "implemented_tested":
        missing += [f"{direction} attestation by {component.domain}"
                    for direction, component in (("egress", producer), ("ingress", consumer))
                    if not _attests(registries.manifests.get(component.domain), direction,
                                    contract)]
    if not missing:
        return []
    return [finding(INCOMPLETE_EVIDENCE, flow.element_id,
                    f"evidence {binding.evidence!r} for {contract} lacks "
                    f"{'; '.join(missing)}", EVIDENCE_RULES)]


def _contract(flow: MessageFlow, producer: Any, consumer: Any, registries: Any
              ) -> list[Diagnostic]:
    binding = flow.binding
    if not _known(binding.contract_name, registries, producer.domain, consumer.domain):
        return [finding(UNRESOLVED_CONTRACT, flow.element_id,
                        f"no manifest or {consumer.domain} handler knows "
                        f"{binding.contract_name} at any version", FLOW_RULES)]
    return [
        *_side_mismatch(flow, registries.manifests.get(producer.domain), "egress",
                        producer.domain),
        *_side_mismatch(flow, registries.manifests.get(consumer.domain), "ingress",
                        consumer.domain),
        *_handler_mismatch(flow, producer, consumer, registries.consumers),
        *_evidence(flow, producer, consumer, registries),
    ]


def _component(participant: Participant | None, registries: Any) -> Any | None:
    if participant is None or participant.external or participant.component is None:
        return None
    return registries.components.get(participant.component.component_id)


def _flow(flow: MessageFlow, participants: dict[str, Participant], registries: Any
          ) -> list[Diagnostic]:
    source, target = participants.get(flow.source_ref), participants.get(flow.target_ref)
    internal = all(p is not None and not p.external for p in (source, target))
    if flow.binding is None:
        return [] if not internal else [finding(
            UNRESOLVED_CONTRACT, flow.element_id,
            "a message flow between internal participants names no sose:binding (M2)",
            FLOW_RULES)]
    if not internal:
        return [finding(CONTRACT_MISMATCH, flow.element_id,
                        "a boundary contract binds two internal participants; this flow "
                        "touches an external participant or an inner element (M1)",
                        FLOW_RULES)]
    producer, consumer = _component(source, registries), _component(target, registries)
    if producer is None or consumer is None:
        return []  # The participant diagnostic already explains it.
    if flow.binding.evidence in UNCHECKED_EVIDENCE:
        return [finding(INCOMPLETE_EVIDENCE, flow.element_id,
                        f"classified {flow.binding.evidence!r}: reported, not checked "
                        f"against the registries", EVIDENCE_RULES, WARNING)]
    if producer.component_id == consumer.component_id:
        return [finding(CONTRACT_MISMATCH, flow.element_id,
                        "producer and consumer are the same component (M4)", FLOW_RULES)]
    return _contract(flow, producer, consumer, registries)


def _duplicate_bindings(model: Collaboration, participants: dict[str, Participant]
                        ) -> list[Diagnostic]:
    def key(flow: MessageFlow) -> tuple:
        ends = [participants.get(r) for r in (flow.source_ref, flow.target_ref)]
        ids = tuple(p.component.component_id if p and p.component else None for p in ends)
        return (*ids, flow.binding.contract_name, flow.binding.contract_version)

    bound = [f for f in model.message_flows if f.binding is not None]
    counts = Counter(key(f) for f in bound)
    return [finding(CONTRACT_MISMATCH, f.element_id,
                    "the same producer, consumer and contract version is bound twice (M5)",
                    FLOW_RULES)
            for f in bound if counts[key(f)] > 1]


def _bound(model: Collaboration, participant_id: str | None, sending: bool
           ) -> set[tuple[str, int]]:
    """Contracts bound by the participant's outgoing (sending) or incoming flows."""
    return {(f.binding.contract_name, f.binding.contract_version)
            for f in model.message_flows
            if f.binding is not None
            and (f.source_ref if sending else f.target_ref) == participant_id}


def _event_diagnostics(model: Collaboration, participants: dict[str, Participant]
                       ) -> list[Diagnostic]:
    by_process = {p.process_ref: p.element_id for p in participants.values() if p.process_ref}
    found = []
    for event in model.message_events:
        if event.contract is None:
            continue
        sending = event.event_type in _SENDING_EVENTS
        cited = (event.contract.contract_name, event.contract.contract_version)
        if cited not in _bound(model, by_process.get(event.process_ref), sending):
            found.append(finding(CONTRACT_MISMATCH, event.element_id,
                                 f"{event.event_type} cites {cited[0]}.v{cited[1]}, which no "
                                 f"{'outgoing' if sending else 'incoming'} message flow of "
                                 f"its participant binds (M9)", FLOW_RULES))
    return found


def flow_diagnostics(model: Collaboration, registries: Any) -> list[Diagnostic]:
    participants = {p.element_id: p for p in model.participants}
    found = [d for flow in model.message_flows for d in _flow(flow, participants, registries)]
    found.extend(_duplicate_bindings(model, participants))
    found.extend(_event_diagnostics(model, participants))
    return found
