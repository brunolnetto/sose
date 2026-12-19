"""Bridge from a collaboration to ``validate_organization_admission`` (#923, PR 2).

The candidate ``OrganizationDefinition`` is built in memory from the SOSE components the
participants reference (never from values written in the diagram) and one
``BoundaryBinding`` per bound flow that claims execution. It is never persisted or
returned. Admission is called unchanged, and its refusal is classified by *where* it
fails, not by parsing its message:

1. each component alone: a refusal is ``NOT_ADMITTED`` on its participant;
2. each boundary alone, with its two components: a refusal is ``NOT_ADMITTED`` on its flow;
3. the whole candidate: a refusal no part explains (a boundary cycle, a shared boundary
   domain) is ``NOT_ADMITTED`` on the collaboration.

Every message is admission's own. Participants and flows that already carry an error
stay out of the candidate. ``VALID`` requires no error anywhere, so the candidate is then
the whole diagram and admission has accepted it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sose.composition.organization import BoundaryBinding, OrganizationDefinition
from sose.composition.organization_admission import validate_organization_admission
from sose.modeling.bpmn.diagnostics import (
    ERROR,
    FLOW_RULES,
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
            and flow.source_ref in by_participant and flow.target_ref in by_participant)


def candidate(model: Collaboration, components: Mapping[str, Any],
              blocked: frozenset[str] = frozenset()) -> Candidate:
    """The admission input for ``model``, leaving out the element ids in ``blocked``."""
    by_participant = _participant_components(model, components, blocked)
    boundaries = {
        f.element_id: BoundaryBinding(
            producer_id=by_participant[f.source_ref].component_id,
            consumer_id=by_participant[f.target_ref].component_id,
            contract_name=f.binding.contract_name,
            contract_version=f.binding.contract_version,
        )
        for f in model.message_flows if _claims_execution(f, by_participant, blocked)
    }
    return Candidate(model.profile.organization_id, model.profile.model_version,
                     model.collaboration_id, by_participant, boundaries)


def definition(cand: Candidate, components: Iterable[Any],
               boundaries: Iterable[Any] = ()) -> OrganizationDefinition:
    return OrganizationDefinition(organization_id=cand.organization_id, version=cand.version,
                                  components=tuple(components), boundaries=tuple(boundaries))


def _refusal(build, registries: Mapping[str, Any]) -> str | None:
    try:
        validate_organization_admission(build(), **registries)
    except ValueError as refusal:
        return str(refusal)
    return None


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
    whole = _refusal(lambda: definition(cand, by_id.values(), cand.boundaries.values()),
                     registries)
    if whole and whole not in {d.message for d in found}:
        found.append(finding(NOT_ADMITTED, cand.collaboration_id, whole, TOPOLOGY_RULES))
    return found


def validate_collaboration(
    document: bytes,
    *,
    components: Iterable[Any],
    catalog: Any,
    manifests: Mapping[str, Any],
    consumers: Any,
) -> ValidationResult:
    """Parse, resolve and admit ``document``; read-only throughout."""
    parsed = parse_collaboration(document)
    if parsed.model is None:
        return ValidationResult(INVALID, parsed.diagnostics)
    declared = {c.component_id: c for c in components}
    resolved = resolve_collaboration(parsed.model, components=declared.values(),
                                     catalog=catalog, manifests=manifests, consumers=consumers)
    blocked = frozenset(d.element_id for d in resolved if d.severity == ERROR)
    registries = {"catalog": catalog, "manifests": manifests, "consumers": consumers}
    admitted = _admission(candidate(parsed.model, declared, blocked), registries)
    diagnostics = report([*parsed.diagnostics, *resolved, *admitted])
    return ValidationResult(INVALID if has_errors(diagnostics) else VALID, diagnostics)
