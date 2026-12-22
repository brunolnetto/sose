"""Resolve a parsed collaboration against the SOSE registries it references (#923, PR 1).

Every registry is an argument: the same ``catalog``, ``manifests`` and ``consumers``
that ``validate_organization_admission`` receives, and the ``ProcessComponent`` objects
the organization declares. Nothing here builds, registers, seeds or runs anything; the
only calls are ``catalog.get``, mapping lookups on ``manifests`` and the read-only
``contracts_for`` / ``contracts_for_source`` of ``BoundaryConsumerRegistry``.

The diagram only *references* components (mapping contract P2): ``domain``, ``ownerId``
and ``processVersion`` written in the file are compared with the component and never
adopted. This module never reports ``VALID`` or ``NOT_ADMITTED``: both need the
admission bridge (#923 PR 2), so a clean result here is not admission.

The finer rules of the mapping contract (#917 §4) fold into the #914 codes:

- ``UNRESOLVED_COMPONENT``: P1 (no or unknown reference), a domain outside the catalog,
  a cited StateChart that is not the component's, a ``processVersion`` claim that
  disagrees.
- ``OWNERSHIP_VIOLATION``: P3, P4, P5, and ``domain`` or ``ownerId`` claims that disagree.
- ``UNRESOLVED_CONTRACT``: M2, and a contract no manifest or handler knows at any version.
- ``CONTRACT_MISMATCH``: M1, M4, M5, M9, a version, direction or source domain that
  diverges from what the manifests and handlers declare (M3, M6), and a handler registered
  under a declared wire alias of a catalog domain (E1, message prefix "wire domain alias").
- ``INCOMPLETE_EVIDENCE``: an executed ``sose:binding/@evidence`` claim with no
  source-qualified handler (extension §2.1); a warning for flows classified hypothetical
  or documented only.
- Left to admission (PR 2, ``NOT_ADMITTED`` with admission's own message): P6 (a missing or
  unaudited manifest, an unsupported process version, an unregistered StateChart), an
  unattested side (M3, M6), M7 and M8. Nothing here re-states those checks, so this module
  can never be stricter than admission about them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sose.modeling.bpmn.diagnostics import (
    OWNERSHIP_VIOLATION,
    PARTICIPANT_RULES,
    UNRESOLVED_COMPONENT,
    Diagnostic,
    finding,
    report,
)
from sose.modeling.bpmn.model import Collaboration, ComponentRef, Participant
from sose.modeling.bpmn.resolution_flows import flow_diagnostics


@dataclass(frozen=True, slots=True)
class Registries:
    """The SOSE objects a diagram is resolved against; all supplied by the caller."""

    components: Mapping[str, Any]
    catalog: Any
    manifests: Mapping[str, Any]
    consumers: Any
    wire_aliases: Mapping[str, str]


def _domain(catalog: Any, name: str) -> Any | None:
    try:
        return catalog.get(name)
    except KeyError:
        return None


def resolved_component(participant: Participant, components: Mapping[str, Any],
                       catalog: Any) -> Any | None:
    """The declared component ``participant`` references, if its domain is in the catalog.

    ``None`` for an external participant, a missing reference, an undeclared component or
    a domain outside the catalog: the cases where the participant has no SOSE component at
    all. Disagreeing diagram claims do not count here (#940); they are findings, not a
    reason to leave the component out of admission.
    """
    ref = participant.component
    if ref is None:
        return None
    component = components.get(ref.component_id)
    if component is None or _domain(catalog, component.domain) is None:
        return None
    return component


def _claims(participant_id: str, ref: ComponentRef, component: Any) -> list[Diagnostic]:
    found = []
    for claim, actual, label in (
        (ref.domain, component.domain, "domain"),
        (ref.owner_id, component.owner_id, "ownerId"),
    ):
        if claim is not None and claim != actual:
            found.append(finding(OWNERSHIP_VIOLATION, participant_id,
                                 f"{label} {claim!r} disagrees with component "
                                 f"{component.component_id!r} ({actual!r})", PARTICIPANT_RULES))
    if ref.process_version is not None and ref.process_version != component.process_version:
        found.append(finding(UNRESOLVED_COMPONENT, participant_id,
                             f"processVersion {ref.process_version} disagrees with component "
                             f"{component.component_id!r} (v{component.process_version})",
                             PARTICIPANT_RULES))
    return found


def _charts(participant_id: str, ref: ComponentRef, component: Any) -> list[Diagnostic]:
    # Only the diagram's claim is checked here (P2). Whether the component's charts are
    # registered is P6, admission's ``_validated_manifest``: the bridge reports its message.
    return [
        finding(UNRESOLVED_COMPONENT, participant_id,
                f"statechartType {chart!r} is not a StateChart of component "
                f"{component.component_id!r}", PARTICIPANT_RULES)
        for chart in ref.statechart_types
        if chart not in component.statechart_types
    ]


def _internal(participant: Participant, registries: Registries) -> list[Diagnostic]:
    ref = participant.component
    if ref is None:
        return [finding(UNRESOLVED_COMPONENT, participant.element_id,
                        "internal participant names no sose:component (P1)",
                        PARTICIPANT_RULES)]
    component = registries.components.get(ref.component_id)
    if component is None:
        return [finding(UNRESOLVED_COMPONENT, participant.element_id,
                        f"component {ref.component_id!r} is not declared by the "
                        f"organization", PARTICIPANT_RULES)]
    if _domain(registries.catalog, component.domain) is None:
        return [finding(UNRESOLVED_COMPONENT, participant.element_id,
                        f"domain {component.domain!r} is not in the catalog",
                        PARTICIPANT_RULES)]
    return [*_claims(participant.element_id, ref, component),
            *_charts(participant.element_id, ref, component)]


def _participant(participant: Participant, registries: Registries) -> list[Diagnostic]:
    if participant.external:
        if participant.process_ref is not None:
            return [finding(OWNERSHIP_VIOLATION, participant.element_id,
                            "an external participant owns no process, so it has no "
                            "processRef (P5)", PARTICIPANT_RULES)]
        return []
    return _internal(participant, registries)


def _shared_components(referenced: list[Participant]) -> list[Diagnostic]:
    counts = Counter(p.component.component_id for p in referenced)
    return [
        finding(OWNERSHIP_VIOLATION, p.element_id,
                f"component {p.component.component_id!r} is referenced by "
                f"{counts[p.component.component_id]} participants (P3)", PARTICIPANT_RULES)
        for p in referenced if counts[p.component.component_id] > 1
    ]


def _shared_owners(referenced: list[Participant], registries: Registries) -> list[Diagnostic]:
    owners: dict[tuple[str, str], set[str]] = {}
    for participant in referenced:
        component = registries.components.get(participant.component.component_id)
        if component is not None:
            owners.setdefault((component.domain, component.owner_id), set()).add(
                component.component_id)
    shared = {cid: key for key, ids in owners.items() if len(ids) > 1 for cid in ids}
    return [
        finding(OWNERSHIP_VIOLATION, p.element_id,
                f"components {sorted(owners[shared[p.component.component_id]])} share the "
                f"durable process owner {shared[p.component.component_id]!r} (P4)",
                PARTICIPANT_RULES)
        for p in referenced if p.component.component_id in shared
    ]


def _duplicates(model: Collaboration, registries: Registries) -> list[Diagnostic]:
    referenced = [p for p in model.participants if p.component is not None]
    return [*_shared_components(referenced), *_shared_owners(referenced, registries)]


def resolve_collaboration(
    model: Collaboration,
    *,
    components: Iterable[Any],
    catalog: Any,
    manifests: Mapping[str, Any],
    consumers: Any,
    wire_aliases: Mapping[str, str],
) -> tuple[Diagnostic, ...]:
    """Every registry finding about ``model``; an empty tuple is not admission.

    ``wire_aliases`` maps a wire domain used in consumer registrations to its catalog
    domain, as the matrix's ``boundary_domain_aliases`` (#784 D12). It only lets the
    divergence be seen and named; it never makes an aliased handler count. It is required:
    a caller with no aliases passes ``{}`` on purpose, so a forgotten alias map cannot
    silently turn E1 into "no handler registered" (#940).
    """
    registries = Registries({c.component_id: c for c in components}, catalog, manifests,
                            consumers, dict(wire_aliases))
    found = [d for p in model.participants for d in _participant(p, registries)]
    found.extend(_duplicates(model, registries))
    found.extend(flow_diagnostics(model, registries))
    return report(found)
