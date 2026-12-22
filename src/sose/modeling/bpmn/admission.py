"""Bridge from a collaboration to ``validate_organization_admission`` (#923, PR 2).

The candidate ``OrganizationDefinition`` is built in memory from the SOSE components the
participants reference (never from values written in the diagram) and one
``BoundaryBinding`` per bound flow that claims execution. It is never persisted or
returned. Admission is called unchanged, and its refusal is classified by *where* it
fails, not by parsing its message:

1. each component alone: a refusal is ``NOT_ADMITTED`` on its participant;
2. each boundary alone, with its two components: a refusal is ``NOT_ADMITTED`` on its flow;
3. a boundary cycle, found by admission's own ``_reject_unadmitted_cycles``: ``NOT_ADMITTED``
   on each flow of the cycle, naming the cycle (mapping contract M8, E4);
4. the whole candidate: a refusal no part explains (a shared boundary domain, M7) is
   ``NOT_ADMITTED`` on the collaboration.

Every message is admission's own; the cycle diagnostic appends the cycle's name to it.
Participants that carry a resolution error stay out of the candidate, and so do their
flows, self-boundaries and repeated bindings, which cannot form an
``OrganizationDefinition``. Any other flow with a resolution error still goes to
admission, so its refusal is never hidden behind a pre-check. A flow classified
``implemented_tested`` that admission refuses also gets ``INCOMPLETE_EVIDENCE``: that class
claims an admissible binding (extension §2.1).

**What VALID covers.** ``VALID`` requires no error anywhere, so the candidate is then the
whole *diagram-derived* candidate and admission has accepted it. It is not the admission of
a full organization: the candidate never carries ``physical_pools``,
``operational_configs``, ``jobs`` or a ``config_epoch``, because no construct of the
profile maps to them (extension §2.2). The #923 refusal "unadmitted configs/pools ->
``NOT_ADMITTED``" therefore cannot arise from a diagram; an ``OrganizationDefinition``
that adds them must be admitted on its own.
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sose.composition.organization import BoundaryBinding, OrganizationDefinition
from sose.composition.organization_admission import (
    _reject_unadmitted_cycles,
    validate_organization_admission,
)
from sose.modeling.bpmn.diagnostics import (
    ERROR,
    EVIDENCE_RULES,
    FLOW_RULES,
    INCOMPLETE_EVIDENCE,
    NOT_ADMITTED,
    PARTICIPANT_RULES,
    TOPOLOGY_RULES,
    VALID,
    Diagnostic,
    finding,
    has_errors,
    report,
)
from sose.modeling.bpmn.model import Collaboration, MessageFlow
from sose.modeling.bpmn.parser import parse_collaboration
from sose.modeling.bpmn.resolution import resolve_collaboration
from sose.modeling.bpmn.resolution_flows import EXECUTED_EVIDENCE

INVALID = "INVALID"


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """``VALID`` only when no stage, admission included, reports an error."""

    verdict: str
    diagnostics: tuple[Diagnostic, ...]

    @property
    def valid(self) -> bool:
        return self.verdict == VALID


@dataclass(frozen=True, slots=True)
class Candidate:
    """The in-memory admission input, keyed by the diagram elements it came from."""

    organization_id: str
    version: int
    collaboration_id: str
    components: Mapping[str, Any]  # participant id -> ProcessComponent
    boundaries: Mapping[str, Any]  # flow id -> BoundaryBinding


def _participant_components(model: Collaboration, components: Mapping[str, Any],
                           blocked: frozenset[str]) -> dict[str, Any]:
    return {
        p.element_id: components[p.component.component_id]
        for p in model.participants
        if p.element_id not in blocked and p.component is not None
        and p.component.component_id in components
    }


def _claims_execution(flow: MessageFlow, by_participant: Mapping[str, Any],
                      blocked: frozenset[str]) -> bool:
    return (flow.element_id not in blocked and flow.binding is not None
            and flow.binding.evidence in EXECUTED_EVIDENCE
            and flow.source_ref in by_participant and flow.target_ref in by_participant
            and by_participant[flow.source_ref] is not by_participant[flow.target_ref])


def _key(flow: MessageFlow, by_participant: Mapping[str, Any]) -> tuple:
    return (by_participant[flow.source_ref].component_id,
            by_participant[flow.target_ref].component_id,
            flow.binding.contract_name, flow.binding.contract_version)


def candidate(model: Collaboration, components: Mapping[str, Any],
              blocked: frozenset[str] = frozenset()) -> Candidate:
    """The admission input for ``model``, leaving out the element ids in ``blocked``.

    Self-boundaries (M4) and bindings drawn more than once (M5) are left out too: neither
    can form an ``OrganizationDefinition``, and resolution already reports both.
    """
    by_participant = _participant_components(model, components, blocked)
    executed = [f for f in model.message_flows
                if _claims_execution(f, by_participant, blocked)]
    repeated = Counter(_key(f, by_participant) for f in executed)
    boundaries = {
        f.element_id: BoundaryBinding(*_key(f, by_participant))
        for f in executed if repeated[_key(f, by_participant)] == 1
    }
    return Candidate(model.profile.organization_id, model.profile.model_version,
                     model.collaboration_id, by_participant, boundaries)


def definition(cand: Candidate, components: Iterable[Any],
               boundaries: Iterable[Any] = ()) -> OrganizationDefinition:
    return OrganizationDefinition(organization_id=cand.organization_id, version=cand.version,
                                  components=tuple(components), boundaries=tuple(boundaries))


def _raised(action) -> str | None:
    try:
        action()
    except ValueError as refusal:
        return str(refusal)
    return None


def _refusal(build, registries: Mapping[str, Any]) -> str | None:
    return _raised(lambda: validate_organization_admission(build(), **registries))


def _path(edges: Mapping[str, set[str]], start: str, goal: str) -> list[str]:
    """The shortest component path ``start`` ... ``goal``, or ``[]``; deterministic."""
    previous: dict[str, str | None] = {start: None}
    frontier = [start]
    while frontier and goal not in previous:
        nxt = []
        for node in frontier:
            for destination in sorted(edges.get(node, ())):
                if destination not in previous:
                    previous[destination] = node
                    nxt.append(destination)
        frontier = nxt
    if goal not in previous:
        return []
    path, node = [], goal
    while node is not None:
        path.append(node)
        node = previous[node]
    return path[::-1]


def _cycles(cand: Candidate) -> tuple[str | None, list[Diagnostic]]:
    """``NOT_ADMITTED`` on each flow of a boundary cycle, naming the cycle (M8, E4).

    Whether there is a cycle is admission's answer (``_reject_unadmitted_cycles``, its
    message); this only names, for each flow, the shortest cycle that flow closes.
    """
    message = _raised(lambda: _reject_unadmitted_cycles(tuple(cand.boundaries.values())))
    if message is None:
        return None, []
    edges: dict[str, set[str]] = {}
    for boundary in cand.boundaries.values():
        edges.setdefault(boundary.producer_id, set()).add(boundary.consumer_id)
    found = []
    for flow_id, boundary in sorted(cand.boundaries.items()):
        back = _path(edges, boundary.consumer_id, boundary.producer_id)
        if back:
            cycle = [boundary.producer_id, *back]
            pairs = set(itertools.pairwise(cycle))
            flows = sorted(f for f, b in cand.boundaries.items()
                           if (b.producer_id, b.consumer_id) in pairs)
            found.append(finding(NOT_ADMITTED, flow_id,
                                 f"{message}: cycle {' -> '.join(cycle)} "
                                 f"(flows {', '.join(flows)})", TOPOLOGY_RULES))
    return message, found


def _admission(cand: Candidate, registries: Mapping[str, Any]) -> list[Diagnostic]:
    found = []
    for participant_id, component in sorted(cand.components.items()):
        refusal = _refusal(lambda c=component: definition(cand, (c,)), registries)
        if refusal:
            found.append(finding(NOT_ADMITTED, participant_id, refusal, PARTICIPANT_RULES))
    by_id = {c.component_id: c for c in cand.components.values()}
    for flow_id, boundary in sorted(cand.boundaries.items()):
        ends = {boundary.producer_id: by_id[boundary.producer_id],
                boundary.consumer_id: by_id[boundary.consumer_id]}
        refusal = _refusal(lambda b=boundary, e=ends: definition(cand, e.values(), (b,)),
                           registries)
        if refusal:
            found.append(finding(NOT_ADMITTED, flow_id, refusal, FLOW_RULES))
    cycle, cycles = _cycles(cand)
    found.extend(cycles)
    explained = {d.message for d in found} | ({cycle} if cycles else set())
    whole = _refusal(lambda: definition(cand, by_id.values(), cand.boundaries.values()),
                     registries)
    if whole and whole not in explained:
        found.append(finding(NOT_ADMITTED, cand.collaboration_id, whole, TOPOLOGY_RULES))
    return found


def _unmet_tested_claims(model: Collaboration, admitted: list[Diagnostic]
                         ) -> list[Diagnostic]:
    refused = {d.element_id for d in admitted}
    return [finding(INCOMPLETE_EVIDENCE, f.element_id,
                    f"evidence 'implemented_tested' claims an admissible binding of "
                    f"{f.binding.contract_name}.v{f.binding.contract_version}; admission "
                    f"refuses it", EVIDENCE_RULES)
            for f in model.message_flows
            if f.binding is not None and f.binding.evidence == "implemented_tested"
            and f.element_id in refused]


def validate_collaboration(
    document: bytes,
    *,
    components: Iterable[Any],
    catalog: Any,
    manifests: Mapping[str, Any],
    consumers: Any,
    wire_aliases: Mapping[str, str] | None = None,
) -> ValidationResult:
    """Parse, resolve and admit ``document``; read-only throughout.

    ``VALID`` covers the diagram-derived candidate only (see the module docstring), and
    ``wire_aliases`` is passed to the resolution, where it only names a divergence.
    """
    parsed = parse_collaboration(document)
    if parsed.model is None:
        return ValidationResult(INVALID, parsed.diagnostics)
    declared = {c.component_id: c for c in components}
    resolved = resolve_collaboration(parsed.model, components=declared.values(),
                                     catalog=catalog, manifests=manifests, consumers=consumers,
                                     wire_aliases=wire_aliases)
    participants = {p.element_id for p in parsed.model.participants}
    blocked = frozenset(d.element_id for d in resolved
                        if d.severity == ERROR and d.element_id in participants)
    registries = {"catalog": catalog, "manifests": manifests, "consumers": consumers}
    admitted = _admission(candidate(parsed.model, declared, blocked), registries)
    diagnostics = report([*parsed.diagnostics, *resolved, *admitted,
                          *_unmet_tested_claims(parsed.model, admitted)])
    return ValidationResult(INVALID if has_errors(diagnostics) else VALID, diagnostics)
