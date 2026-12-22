"""Resolve message flows and message events against manifests and consumers (#923, PR 1).

A flow whose contract exists nowhere is ``UNRESOLVED_CONTRACT``. A contract that exists
but at another version, in the other direction or for another source domain is
``CONTRACT_MISMATCH``. A side that simply does not attest the contract is admission's
refusal and is left to the admission bridge (``NOT_ADMITTED``, #923 PR 2) with admission's
own message: nothing here re-states ``_require_boundary_attested``.

A handler registered under a *wire* domain that differs from the participant's catalog
domain (mapping contract E1, ``procure_to_pay`` x ``p2p``, #784 D12) is reported as
``CONTRACT_MISMATCH`` naming both domains, its message prefixed "wire domain alias (E1,
WIRE_DOMAIN_ALIAS)"; there is no separate code (#940). ``BoundaryConsumerRegistry`` is looked up by domain only, so a wire
domain is visible only when the caller declares it in ``wire_aliases`` (wire -> catalog
domain, as the matrix's ``boundary_domain_aliases``). The alias is never accepted: the
mapping renames neither side, and admission still looks the handler up under the catalog
domains.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any

from sose.modeling.bpmn.diagnostics import (
    ALIAS_RULES,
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


def _versions(contracts: Iterator[str] | frozenset[str], name: str) -> set[int]:
    prefix = f"{name}.v"
    return {int(c[len(prefix):]) for c in contracts
            if c.startswith(prefix) and c[len(prefix):].isdigit()}


def _wire_domains(domain: str, aliases: Mapping[str, str]) -> list[str]:
    """``domain`` first, then the declared wire domains that alias it."""
    return [domain, *sorted(w for w, catalog in aliases.items() if catalog == domain)]


def _known(name: str, registries: Any, source: str, destination: str) -> bool:
    for manifest in registries.manifests.values():
        if _versions(manifest.egress_contracts | manifest.ingress_contracts, name):
            return True
    consumers, aliases = registries.consumers, registries.wire_aliases
    handlers = {h for d in _wire_domains(destination, aliases)
                for h in consumers.contracts_for(d)}
    handlers.update(h for s in _wire_domains(source, aliases)
                    for d in _wire_domains(destination, aliases)
                    for h in consumers.contracts_for_source(source_domain=s,
                                                            destination_domain=d))
    return any(n == name for n, _ in handlers)


def _aliased(flow: MessageFlow, producer: Any, consumer: Any, registries: Any
             ) -> list[tuple[str, str]]:
    """The (source, destination) wire registrations of the exact contract that use an alias."""
    key = (flow.binding.contract_name, flow.binding.contract_version)
    aliases = registries.wire_aliases
    return [(s, d) for s in _wire_domains(producer.domain, aliases)
            for d in _wire_domains(consumer.domain, aliases)
            if (s, d) != (producer.domain, consumer.domain)
            and key in registries.consumers.contracts_for_source(source_domain=s,
                                                                 destination_domain=d)]


def _alias_diagnostics(flow: MessageFlow, producer: Any, consumer: Any,
                       hits: list[tuple[str, str]]) -> list[Diagnostic]:
    binding = flow.binding
    return [finding(CONTRACT_MISMATCH, flow.element_id,
                    f"wire domain alias (E1, WIRE_DOMAIN_ALIAS): the handler for "
                    f"{binding.contract_name}.v{binding.contract_version} is registered for "
                    f"{source} -> {destination}, but the participants' catalog domains are "
                    f"{producer.domain} -> {consumer.domain}; the mapping renames neither "
                    f"side, and admission looks the handler up under the catalog domains",
                    ALIAS_RULES)
            for source, destination in hits]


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


def _handler_mismatch(flow: MessageFlow, producer: Any, consumer: Any, consumers: Any,
                      aliased: bool) -> list[Diagnostic]:
    binding = flow.binding
    key = (binding.contract_name, binding.contract_version)
    exact = consumers.contracts_for_source(source_domain=producer.domain,
                                           destination_domain=consumer.domain)
    if key in exact:
        return []
    found = []
    if key in consumers.contracts_for(consumer.domain) and not aliased:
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


def _evidence(flow: MessageFlow, producer: Any, consumer: Any, registries: Any,
              aliased: bool) -> list[Diagnostic]:
    """An executed claim needs an executable path: a source-qualified handler.

    Under a declared wire alias the aliased handler is that path (the pilot executes it).
    Whether the binding is *admissible*, which ``implemented_tested`` also claims, is
    admission's answer, so the bridge (#923 PR 2) reports it, not this module.
    """
    binding = flow.binding
    executable = aliased or (binding.contract_name, binding.contract_version) in (
        registries.consumers.contracts_for_source(source_domain=producer.domain,
                                                  destination_domain=consumer.domain))
    if executable:
        return []
    return [finding(INCOMPLETE_EVIDENCE, flow.element_id,
                    f"evidence {binding.evidence!r} for {binding.contract_name}"
                    f".v{binding.contract_version} lacks a handler for the exact source "
                    f"and destination", EVIDENCE_RULES)]


def _contract(flow: MessageFlow, producer: Any, consumer: Any, registries: Any
              ) -> list[Diagnostic]:
    binding = flow.binding
    if not _known(binding.contract_name, registries, producer.domain, consumer.domain):
        wire = _wire_domains(consumer.domain, registries.wire_aliases)
        return [finding(UNRESOLVED_CONTRACT, flow.element_id,
                        f"no manifest, and no handler registered under {' or '.join(wire)} "
                        f"(the declared wire domains), knows {binding.contract_name} at any "
                        f"version", FLOW_RULES)]
    hits = _aliased(flow, producer, consumer, registries)
    return [
        *_alias_diagnostics(flow, producer, consumer, hits),
        *_side_mismatch(flow, registries.manifests.get(producer.domain), "egress",
                        producer.domain),
        *_side_mismatch(flow, registries.manifests.get(consumer.domain), "ingress",
                        consumer.domain),
        *_handler_mismatch(flow, producer, consumer, registries.consumers, bool(hits)),
        *_evidence(flow, producer, consumer, registries, bool(hits)),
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
