"""Ground truth for workload runs (#699, ADR-0003, ADR-0012 §5).

Two kinds of claims are made about a workload job:

- INVARIANT claims hold for every case and for the aggregate of one run: index
  continuity, arrival conservation, arrival replay from the configuration,
  legal transition chains, and the horizon.
- MECHANISTIC claims are expectations derived only from the configuration: the
  arrival count of the process and, at a decision point whose candidates are
  always enabled, each event's normalized weight, and the offered load when the
  domain declares a service model (``WorkloadSupport.service_model``). Each states its unit, its
  tolerance rule and its minimum sample. The tolerance is ``z`` standard
  deviations of the configured model at the observed sample size; ``z`` and the
  minimum are fixed in a ``StatisticalRule`` before the run and never fitted to
  its output.

A metric without a derivable expectation gets an ineligible claim. It is neither
a failure nor ground truth. Results of different claims are never combined into
one score; ``pool_results`` only counts outcomes per claim across runs.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import timedelta

from sose.organizational.domain_reference_ground_truth import (
    GroundTruthClaim,
    GroundTruthComparisonKind,
    GroundTruthComparisonRule,
    GroundTruthKind,
    GroundTruthTargetKind,
)
from sose.workload import invariants
from sose.workload.arrivals import arrival_offset_us
from sose.workload.observation import WorkloadObservation, observe_job
from sose.workload.service import ServiceModel
from sose.workload.spec import PoissonArrivals

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)
_US_ONE = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class StatisticalRule:
    """Comparison rule of every statistical claim, declared before the run."""

    z: float = 4.0
    min_expected: float = 10.0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.z) and self.z > 0):
            raise ValueError("z must be finite and > 0")
        if not (math.isfinite(self.min_expected) and self.min_expected > 0):
            raise ValueError("min_expected must be finite and > 0")


@dataclass(frozen=True, slots=True)
class PopulationClaim:
    claim: GroundTruthClaim
    unit: str
    sample_size: int | None = None
    min_sample: float | None = None


@dataclass(frozen=True, slots=True)
class ClaimResult:
    claim: PopulationClaim
    observed: object = None
    passed: bool | None = None
    detail: str | None = None

    @property
    def eligible(self) -> bool:
        return self.claim.claim.eligible


@dataclass(frozen=True, slots=True)
class PooledClaim:
    claim_id: str
    kind: GroundTruthKind
    unit: str
    passed: int = 0
    failed: int = 0
    ineligible: int = 0


def _provenance(observation: WorkloadObservation) -> tuple[str, ...]:
    spec = observation.spec
    return (
        f"workload spec v{spec.version} stream {spec.stream!r}",
        f"workload seed {spec.seed}",
        f"domain {observation.domain!r} owner {observation.owner_id!r}",
    )


def _claim(observation, *, claim_id, kind, target_kind, target, expected, rule, assumptions,
           eligibility, reason=None) -> GroundTruthClaim:
    return GroundTruthClaim(
        claim_id=claim_id, kind=kind, target_kind=target_kind, target_name=target,
        expected=expected, comparison_rule=rule, assumptions=assumptions,
        eligibility_rule=eligibility, eligible=reason is None, ineligibility_reason=reason,
        provenance=_provenance(observation),
    )


def _compare(rule: GroundTruthComparisonRule, expected, observed) -> bool:
    # Workload claims use only these two rules.
    if rule.kind is GroundTruthComparisonKind.EXACT:
        return observed == expected
    return abs(observed - expected) <= rule.tolerance


def _result(claim: PopulationClaim, observed, detail=None) -> ClaimResult:
    if not claim.claim.eligible:
        return ClaimResult(claim, observed=observed, passed=None, detail=claim.claim.ineligibility_reason)
    passed = _compare(claim.claim.comparison_rule, claim.claim.expected, observed)
    return ClaimResult(claim, observed=observed, passed=passed, detail=None if passed else detail)


def _invariant_results(observation: WorkloadObservation) -> list[ClaimResult]:
    results = []
    for check in invariants.CHECKS:
        ok, detail = check.evaluate(observation)
        claim = PopulationClaim(_claim(
            observation, claim_id=f"workload.invariant.{check.name}", kind=GroundTruthKind.INVARIANT,
            target_kind=GroundTruthTargetKind.INVARIANT, target=check.name, expected=True, rule=_EXACT,
            assumptions=check.assumptions, eligibility="always",
        ), unit="boolean", sample_size=observation.created)
        results.append(_result(claim, ok, detail))
    return results


def _deterministic_count(observation: WorkloadObservation) -> int:
    window_us = observation.window // _US_ONE
    count, previous = 0, 0
    while (offset := arrival_offset_us(observation.spec, domain=observation.domain, index=count,
                                       previous_us=previous)) is not None and offset <= window_us:
        count, previous = count + 1, offset
    return count


def _arrival_count_result(observation: WorkloadObservation, rule: StatisticalRule) -> ClaimResult:
    spec = observation.spec
    common = {"target_kind": GroundTruthTargetKind.METRIC, "target": "arrival_count",
              "claim_id": "workload.mechanistic.arrival_count", "kind": GroundTruthKind.MECHANISTIC}
    if not isinstance(spec.arrival, PoissonArrivals):
        claim = _claim(observation, **common, expected=_deterministic_count(observation), rule=_EXACT,
                       assumptions=("arrival offsets are fixed by the configuration",),
                       eligibility="always")
        return _result(PopulationClaim(claim, unit="cases"), observation.created)
    mean, reason = _poisson_mean(observation, rule)
    claim = _claim(
        observation, **common, expected=mean if reason is None else 0.0,
        rule=GroundTruthComparisonRule(kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE,
                                       tolerance=rule.z * math.sqrt(mean) if reason is None else 1.0),
        assumptions=("Poisson arrivals with the configured rate",
                     f"tolerance is {rule.z} standard deviations of the Poisson count"),
        eligibility=f"expected count >= {rule.min_expected} and max_cases does not bind",
        reason=reason,
    )
    return _result(PopulationClaim(claim, unit="cases", min_sample=rule.min_expected), observation.created)


def _poisson_mean(observation: WorkloadObservation, rule: StatisticalRule) -> tuple[float, str | None]:
    spec, arrival = observation.spec, observation.spec.arrival
    window = observation.window
    if spec.horizon is not None and spec.horizon.until is not None:
        window = min(window, spec.horizon.until)
    mean = arrival.rate * (window / arrival.per)
    if mean < rule.min_expected:
        return mean, f"expected count {mean:.3g} is below the minimum {rule.min_expected}"
    cap = None if spec.horizon is None else spec.horizon.max_cases
    if cap is not None and mean + rule.z * math.sqrt(mean) >= cap:
        return mean, f"max_cases {cap} can bind within the tolerance of the expected count"
    return mean, None


def _normalized_weights(observation: WorkloadObservation, point) -> dict[str, float] | None:
    chart = observation.support.case_entity_type.chart_factory
    policy = chart.sose_transition_policy
    overrides = observation.spec.decisions.get(point.name, {})
    weights = {}
    for event in sorted(point.candidates):
        weight = overrides.get(event, policy.declared_weight(event))
        if not isinstance(weight, (int, float)):
            return None
        weights[event] = float(weight)
    total = sum(weights.values())
    return None if total <= 0 else {event: w / total for event, w in weights.items()}


def _decision_results(observation: WorkloadObservation, rule: StatisticalRule) -> list[ClaimResult]:
    results = []
    for name, point in sorted(observation.support.decision_points.items()):
        chosen = observation.decisions.get(name, {})
        n = sum(chosen.values())
        probabilities = _normalized_weights(observation, point)
        for event in sorted(point.candidates):
            p = None if probabilities is None else probabilities[event]
            claim = _frequency_claim(observation, rule, point, event, p, n)
            observed = chosen.get(event, 0) / n if n else None
            results.append(_result(claim, observed))
    return results


def _frequency_claim(observation, rule, point, event, p, n) -> PopulationClaim:
    reason = None
    if not point.always_enabled:
        reason = "candidates may be disabled when the point is reached; weights alone do not fix the frequency"
    elif p is None:
        reason = "the decision weights are dynamic or all zero"
    elif p in (0.0, 1.0) and n < 1:
        reason = "no decision observed"
    elif 0.0 < p < 1.0 and min(n * p, n * (1 - p)) < rule.min_expected:
        reason = f"expected count per outcome is below the minimum {rule.min_expected}"
    forced = p in (0.0, 1.0)
    comparison = _EXACT if (reason is not None or forced) else GroundTruthComparisonRule(
        kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=rule.z * math.sqrt(p * (1 - p) / n),
    )
    claim = _claim(
        observation, claim_id=f"workload.mechanistic.decision.{point.name}.{event}",
        kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target=f"decision.{point.name}.{event}.share", expected=0.0 if p is None else p,
        rule=comparison,
        assumptions=("weights are normalized over the point's candidates",
                     "every candidate is enabled when the point is reached",
                     f"tolerance is {rule.z} standard deviations of a binomial share"),
        eligibility=f"always_enabled and min(n*p, n*(1-p)) >= {rule.min_expected}", reason=reason,
    )
    return PopulationClaim(claim, unit="share of decisions", sample_size=n, min_sample=rule.min_expected)


_OFFERED = {"claim_id": "workload.mechanistic.offered_load", "kind": GroundTruthKind.MECHANISTIC,
            "target_kind": GroundTruthTargetKind.METRIC, "target": "offered_load"}


def _no_service_model(observation: WorkloadObservation, reason: str) -> ClaimResult:
    claim = _claim(
        observation, **_OFFERED, expected=0.0, rule=_EXACT,
        assumptions=("offered load needs a declared service-time model and capacity",),
        eligibility="the domain declares service mechanics", reason=reason,
    )
    return _result(PopulationClaim(claim, unit="erlangs"), None)


def _offered_service(observation: WorkloadObservation, model: ServiceModel) -> float:
    """First-round service, in ``model.unit``, of every case that arrived in the window."""
    command, total = observation.support.arrival_command, 0.0
    for case in observation.cases:
        arrived = any(e.payload.get("trigger") == command and e.occurred_at <= observation.observed_until
                      for e in case.transitions)
        service = None if case.entity is None else model.case_service(case.entity.attributes)
        if arrived and service is not None:
            total += service
    return total


def _offered_moments(observation, rule, model) -> tuple[float, float, str | None]:
    """Expected total service and its standard deviation, in ``model.unit``."""
    if isinstance(observation.spec.arrival, PoissonArrivals):
        # Compound Poisson: Var(sum S_i) = lambda * T * E[S^2].
        mean, reason = _poisson_mean(observation, rule)
        return mean * model.mean, math.sqrt(mean * model.second_moment), reason
    count = _deterministic_count(observation)
    reason = None
    if model.variance > 0 and count < rule.min_expected:
        reason = f"configured count {count} is below the minimum {rule.min_expected}"
    return count * model.mean, math.sqrt(count * model.variance), reason


def _offered_load_result(observation: WorkloadObservation, rule: StatisticalRule) -> ClaimResult:
    factory = observation.support.service_model
    if factory is None:
        return _no_service_model(observation, "the workload configuration declares no service mechanics")
    model = factory(observation.spec)
    if model is None:
        return _no_service_model(observation, "the service attribute has no derivable moments "
                                              "(absent without a default, or an unsupported distribution)")
    if observation.window <= timedelta(0):
        return _no_service_model(observation, "the observed window is empty")
    scale = model.unit / observation.window  # service units -> erlangs over the window
    expected, sd, reason = _offered_moments(observation, rule, model)
    # A zero-variance expectation is exact; the floor only absorbs float summation.
    tolerance = rule.z * sd * scale if sd > 0 else 1e-9 * max(1.0, expected * scale)
    claim = _claim(
        observation, **_OFFERED, expected=expected * scale if reason is None else 0.0,
        rule=GroundTruthComparisonRule(kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE,
                                       tolerance=tolerance if reason is None else 1.0),
        assumptions=(f"per-case first-round service is the {model.attribute!r} attribute in units of {model.unit}",
                     f"E[S] = {model.mean:.6g}, E[S^2] = {model.second_moment:.6g} from the configuration",
                     "offered load = sum of service of cases arrived in the window / window",
                     f"tolerance is {rule.z} standard deviations of the compound arrival-service sum"),
        eligibility=f"Poisson or fixed arrivals, expected count >= {rule.min_expected}, "
                    "max_cases does not bind",
        reason=reason,
    )
    observed = _offered_service(observation, model) * scale
    return _result(PopulationClaim(claim, unit="erlangs", min_sample=rule.min_expected), observed)


DEFAULT_RULE = StatisticalRule()


def assess_observation(
    observation: WorkloadObservation, rule: StatisticalRule = DEFAULT_RULE,
) -> tuple[ClaimResult, ...]:
    return (
        *_invariant_results(observation),
        _arrival_count_result(observation, rule),
        *_decision_results(observation, rule),
        _offered_load_result(observation, rule),
    )


def assess_job(job, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    """Assess one workload ``SimulationJob`` at its last completed tick."""
    observation = observe_job(job)
    return assess_observation(observation, rule)


def pool_results(runs: Iterable[Iterable[ClaimResult]]) -> dict[str, PooledClaim]:
    """Count outcomes per claim across runs; refuse incomparable claims."""
    pooled: dict[str, PooledClaim] = {}
    for run in runs:
        for result in run:
            claim = result.claim.claim
            current = pooled.get(claim.claim_id) or PooledClaim(claim.claim_id, claim.kind, result.claim.unit)
            if (current.kind, current.unit) != (claim.kind, result.claim.unit):
                raise ValueError(f"claim {claim.claim_id!r} is not comparable across runs")
            outcome = "ineligible" if result.passed is None else ("passed" if result.passed else "failed")
            pooled[claim.claim_id] = _bump(current, outcome)
    return pooled


def _bump(current: PooledClaim, outcome: str) -> PooledClaim:
    return replace(current, **{outcome: getattr(current, outcome) + 1})
