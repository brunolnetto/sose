"""``WorkloadSupport``: a domain's opt-in to workload mode (TRD-0007 §4.2)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.workload.spec import WorkloadSpec

# (context, *, key, index, arrived_at, attributes) -> the case in its pre-arrival state
CreateCase = Callable[..., Entity]
# (persistence, engine, backend, config, case_ids) -> None
ReconcileCases = Callable[..., None]


@dataclass(frozen=True, slots=True)
class WorkloadSupport:
    """How one domain creates and advances workload cases.

    In workload mode the job uses ``seed`` (or no seed) and ``reconcile_cases``
    instead of the domain's canonical ``seed`` and ``reconcile_tick``. The case
    entity type is registered only for workload jobs, so canonical jobs keep
    their chart registry and their bytes.
    """

    case_entity_type: EntityType
    arrival_command: str
    create_case: CreateCase
    reconcile_cases: ReconcileCases
    # Attribute name -> accepted distribution kinds.
    attributes: Mapping[str, frozenset[str]] = field(default_factory=dict)
    seed: Callable[..., object] | None = None

    def __post_init__(self) -> None:
        if not self.arrival_command:
            raise ValueError("arrival_command cannot be empty")

    def validate(self, spec: WorkloadSpec, *, domain: str) -> None:
        for name, attribute in spec.attributes.items():
            accepted = self.attributes.get(name)
            if accepted is None:
                raise ValueError(
                    f"domain {domain!r} does not accept workload attribute {name!r}; "
                    f"accepted: {sorted(self.attributes)}"
                )
            if attribute.kind not in accepted:
                raise ValueError(
                    f"workload attribute {name!r} of domain {domain!r} accepts "
                    f"{sorted(accepted)}, not {attribute.kind!r}"
                )

    def describe(self) -> dict[str, object]:
        return {
            "case_entity_type": self.case_entity_type.name,
            "arrival_command": self.arrival_command,
            "attributes": {name: sorted(kinds) for name, kinds in sorted(self.attributes.items())},
        }


def arrived_at_attribute(value: datetime) -> str:
    """The canonical text form of ``arrived_at`` stored on a case."""
    return value.isoformat()


def require_workload_support(definition, spec: WorkloadSpec) -> WorkloadSupport:
    """The domain's support, after checking the spec fits it (FR-5)."""
    support = definition.workload
    if support is None:
        raise ValueError(f"domain {definition.name!r} does not support workload mode")
    support.validate(spec, domain=definition.name)
    return support
