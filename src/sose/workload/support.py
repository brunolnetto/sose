"""``WorkloadSupport``: a domain's opt-in to workload mode (TRD-0007 §4.2)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.export.attributes import AttributeColumn
from sose.workload.decisions import (
    DecisionPoint,
    chart_policy,
    dispatch_decision,
    require_declared_weights,
    validate_overrides,
)
from sose.workload.forecast_target import ForecastTarget
from sose.workload.service import ServiceModelFactory
from sose.workload.spec import WorkloadSpec

# (context, *, key, index, arrived_at, attributes) -> the case in its pre-arrival state
CreateCase = Callable[..., Entity]
# (persistence, engine, backend, config, case_ids, run: WorkloadRun) -> None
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
    # Sampled decisions the reconciler may take (#698), by name.
    decision_points: Mapping[str, DecisionPoint] = field(default_factory=dict)
    # Declared first-round service per case, from the spec (offered-load claim).
    service_model: ServiceModelFactory | None = None
    # Demand series a ``forecast`` block may target (#755), by target name.
    forecast_targets: Mapping[str, ForecastTarget] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.arrival_command:
            raise ValueError("arrival_command cannot be empty")
        for name, target in self.forecast_targets.items():
            if name != target.name:
                raise ValueError(f"forecast target registered as {name!r} is named {target.name!r}")
        for name, point in self.decision_points.items():
            if name != point.name:
                raise ValueError(f"decision point registered as {name!r} is named {point.name!r}")
            require_declared_weights(self.case_entity_type.chart_factory, point)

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
        for name, overrides in spec.decisions.items():
            point = self.decision_points.get(name)
            if point is None:
                raise ValueError(
                    f"domain {domain!r} has no decision point {name!r}; "
                    f"declared: {sorted(self.decision_points)}"
                )
            validate_overrides(point, overrides)
        self._validate_forecast(spec, domain=domain)

    def _validate_forecast(self, spec: WorkloadSpec, *, domain: str) -> None:
        if spec.forecast is None:
            return
        for policy in spec.forecast.policies:
            if policy.target not in self.forecast_targets:
                raise ValueError(
                    f"domain {domain!r} has no forecast target {policy.target!r}; "
                    f"declared: {sorted(self.forecast_targets)}"
                )

    def describe(self) -> dict[str, object]:
        described = {
            "case_entity_type": self.case_entity_type.name,
            "arrival_command": self.arrival_command,
            "attributes": {name: sorted(kinds) for name, kinds in sorted(self.attributes.items())},
            "decision_points": {
                name: {
                    "candidates": sorted(point.candidates),
                    "weights": self._declared_weights(point),
                    "bounds": {event: list(bound) for event, bound in sorted(point.bounds.items())},
                }
                for name, point in sorted(self.decision_points.items())
            },
        }
        if self.forecast_targets:
            described["forecast_targets"] = {
                name: {"unit": target.unit, "history_source": target.history_source,
                       "poisson_counts": target.poisson_counts}
                for name, target in sorted(self.forecast_targets.items())
            }
        return described

    def _declared_weights(self, point: DecisionPoint) -> dict[str, object]:
        policy = chart_policy(self.case_entity_type.chart_factory)
        weights = {event: policy.declared_weight(event) for event in sorted(point.candidates)}
        return {event: w if isinstance(w, (int, float)) else "dynamic" for event, w in weights.items()}


def case_export_columns(case_type: str) -> tuple[AttributeColumn, ...]:
    """Export columns of the attributes the driver stores on every case (#751).

    ``workload_index`` and ``arrived_at`` are authoritative case attributes
    (TRD-0007); ``arrived_at`` is stored as ``datetime.isoformat()`` text.
    """
    return (AttributeColumn(case_type, "workload_index", "integer", value_kind="ordinal",
                            meaning="0-based position of the case in the workload's arrival "
                                    "sequence"),
            AttributeColumn(case_type, "arrived_at", "timestamp", value_kind="timestamp",
                            meaning="Logical arrival time of the case, stored when the "
                                    "workload driver creates it"))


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


@dataclass(frozen=True, slots=True)
class WorkloadRun:
    """What a workload reconciler needs to take sampled decisions (#698)."""

    spec: WorkloadSpec
    domain: str
    support: WorkloadSupport

    def decide(self, engine, case, point: str, *, visit: int = 0, event_kwargs=None, caused_by=None):
        """Choose and dispatch one of ``point``'s enabled candidate events for ``case``."""
        try:
            declared = self.support.decision_points[point]
        except KeyError:
            raise KeyError(f"domain {self.domain!r} has no decision point {point!r}") from None
        return dispatch_decision(
            engine, case, point=declared, spec=self.spec, domain=self.domain, visit=visit,
            event_kwargs=event_kwargs, caused_by=caused_by,
        )
