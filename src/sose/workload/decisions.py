"""Sampled StateChart transitions at declared decision points (#698, ADR-0012 §4).

A decision point names the events a domain lets chance choose between at one
place in its process. At run time the choice is made only among those of the
candidates the bound StateChart has enabled, with the chart's declared weights or
the workload's overrides, normalized after that filtering (the rule of
``ProbabilisticTransitionGraph.distribution``). The draw is keyed by the
workload's fixed seed, the case index, the decision point and a visit index, so a
restart, a worker change or a ``tick_step`` change replays the same choice. The
chosen event is dispatched through ``Engine.dispatch`` as an ordinary transition.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from sose.core.identity import deterministic_id
from sose.probability.graph import NoProbabilisticTransition
from sose.probability.model import StateConfiguration, TransitionDecision
from sose.probability.policy import TransitionPolicy
from sose.probability.runtime import _configuration_values, _enabled_events
from sose.workload.arrivals import draw
from sose.workload.spec import WorkloadSpec


@dataclass(frozen=True, slots=True)
class DecisionPoint:
    """Events eligible for a sampled choice at one point of a domain's process.

    ``bounds`` limits configuration overrides per event (inclusive); an event
    without bounds accepts any finite weight >= 0. A weight of 0 disables an
    event, so 0/1 weights force a configured path. ``always_enabled`` declares
    that every candidate is enabled whenever the point is reached; only then is
    the branch frequency derivable from the weights alone (#699).
    """

    name: str
    candidates: frozenset[str]
    bounds: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    always_enabled: bool = False

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("decision point name cannot be empty")
        if len(self.candidates) < 2:
            raise ValueError(f"decision point {self.name!r} needs at least two candidate events")
        unknown = set(self.bounds) - set(self.candidates)
        if unknown:
            raise ValueError(f"decision point {self.name!r} bounds non-candidate events: {sorted(unknown)}")
        for event, (low, high) in self.bounds.items():
            if not (0 <= low <= high < math.inf):
                raise ValueError(f"decision point {self.name!r} has invalid bounds for {event!r}")


def chart_policy(chart_cls) -> TransitionPolicy:
    policy = getattr(chart_cls, "sose_transition_policy", None)
    return policy if isinstance(policy, TransitionPolicy) else TransitionPolicy()


def require_declared_weights(chart_cls, point: DecisionPoint) -> None:
    """Refuse a decision point whose candidates the chart does not weight.

    Every candidate must carry an explicit weight and must not be excluded from
    sampling: a default weight is not a modelling decision (#698 guardrails).
    """
    policy = chart_policy(chart_cls)
    excluded = sorted(e for e in point.candidates if not policy.is_probabilistically_eligible(e))
    if excluded:
        raise ValueError(
            f"{chart_cls.__name__} excludes decision events from sampling at "
            f"{point.name!r}: {excluded}"
        )
    missing = sorted(e for e in point.candidates if not policy.has_explicit_weight(e))
    if missing:
        raise ValueError(
            f"{chart_cls.__name__} declares no weight for decision events at "
            f"{point.name!r}: {missing}"
        )


def validate_overrides(point: DecisionPoint, overrides: Mapping[str, float]) -> None:
    unknown = sorted(set(overrides) - point.candidates)
    if unknown:
        raise ValueError(f"decision point {point.name!r} has no candidate events {unknown}")
    for event, weight in overrides.items():
        low, high = point.bounds.get(event, (0.0, math.inf))
        if not (math.isfinite(weight) and low <= weight <= high):
            raise ValueError(
                f"weight {weight!r} for {event!r} at {point.name!r} is outside [{low}, {high}]"
            )


class _DecisionPolicy(TransitionPolicy):
    """The chart's weights restricted to one point's candidates, with overrides."""

    def __init__(self, base: TransitionPolicy, point: DecisionPoint, overrides: Mapping[str, float]):
        super().__init__(strict=True)
        self._base, self._point, self._overrides = base, point, overrides

    def is_probabilistically_eligible(self, event: str) -> bool:
        return event in self._point.candidates

    def weight_for(self, evaluation) -> float:
        if evaluation.event in self._overrides:
            return float(self._overrides[evaluation.event])
        return self._base.weight_for(evaluation)


def decide(
    engine,
    case,
    *,
    point: DecisionPoint,
    spec: WorkloadSpec,
    domain: str,
    visit: int = 0,
    event_kwargs: Mapping[str, object] | None = None,
) -> TransitionDecision:
    """Choose one enabled candidate event of ``point`` for ``case``, without executing it."""
    if visit < 0:
        raise ValueError("decision visit must be >= 0")
    factory = engine.context.statecharts
    chart = factory.bind(case)
    policy = _DecisionPolicy(chart_policy(type(chart)), point, spec.decisions.get(point.name, {}))
    configuration = StateConfiguration.from_values(_configuration_values(chart))
    graph = factory.graph(chart)
    try:
        distribution = graph.distribution(
            configuration=configuration,
            policy=policy,
            entity=case,
            context=engine.context,
            enabled_events=_enabled_events(chart, event_kwargs or {}),
        )
    except NoProbabilisticTransition as exc:
        raise NoProbabilisticTransition(
            f"no enabled candidate with positive weight at decision {point.name!r} "
            f"for {case.entity_type}/{case.id} in {configuration.states}"
        ) from exc
    index = case.attributes["workload_index"]
    u = draw(spec, domain=domain, index=index, mechanism=f"decision:{point.name}:{visit}")
    return graph.sample_draw(distribution, draw=u, configuration=configuration)


def dispatch_decision(
    engine,
    case,
    *,
    point: DecisionPoint,
    spec: WorkloadSpec,
    domain: str,
    visit: int = 0,
    event_kwargs: Mapping[str, object] | None = None,
    caused_by=None,
) -> TransitionDecision:
    """Choose and execute one decision as an ordinary, durable transition."""
    decision = decide(engine, case, point=point, spec=spec, domain=domain, visit=visit,
                      event_kwargs=event_kwargs)
    command = engine.context.commands.create(
        decision.event,
        target=case,
        caused_by=caused_by,
        correlation_id=case.id,
        payload=dict(event_kwargs or {}),
        key=("sose.workload.decision", case.id, point.name, visit),
    )
    engine.dispatch(command)
    return decision


def decision_command_id(owner_id: str, case_id: str, point: str, visit: int) -> str:
    """The deterministic ID of the command that dispatched one decision."""
    return deterministic_id("command", owner_id, "sose.workload.decision", case_id, point, visit)
