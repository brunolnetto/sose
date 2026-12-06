"""Mechanistic claims of a Software delivery workload run (#735, #699).

Two catalog rates have a closed-form expectation that follows from the
normalized decision weights alone, because every candidate of their decisions
is enabled whenever the decision is taken (``always_enabled``) and each counted
unit takes its decisions independently (``a`` = rollout.abort_rollout,
``f`` = bake.fail_bake, ``m`` = ``max_rollout_attempts``):

- ``change_fail_rate`` = f: one bake decision per release deployment that ends
  its bake window;
- ``release_success_rate`` = (1 - a ** m) * (1 - f): a release is withdrawn when
  all m rollout attempts abort, and otherwise is certified when its one live
  deployment passes the bake window.

The measured value (``metrics``, which reads transitions, never the decisions)
is compared within ``z`` binomial standard deviations, and a claim is
ineligible below the rule's minimum expected count. Every other metric gets an
ineligible claim that says why it has no closed form: its value depends on
queueing at the finite resources or on the arrival process.
"""

from __future__ import annotations

import math

from sose.organizational.domain_reference_ground_truth import (
    GroundTruthClaim,
    GroundTruthComparisonKind,
    GroundTruthComparisonRule,
    GroundTruthKind,
    GroundTruthTargetKind,
)
from sose.workload.decisions import chart_policy
from sose.workload.ground_truth import DEFAULT_RULE, ClaimResult, PopulationClaim, StatisticalRule
from sose.workload.observation import observe_job

from .metric_catalog import METRICS
from .metrics import change_fail_counts, read_records, release_success_counts
from .workload import BAKE, ROLLOUT

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)
CHANGE_FAIL, RELEASE_SUCCESS = "engineering.change_fail_rate", "engineering.release_success_rate"


def decision_shares(spec, chart, point) -> dict[str, float]:
    """Normalized weights of one decision point: the chart's, with the spec's overrides."""
    policy = chart_policy(chart)
    overrides = spec.decisions.get(point.name, {})
    weights = {event: float(overrides.get(event, policy.declared_weight(event)))
               for event in sorted(point.candidates)}
    total = sum(weights.values())
    return {event: weight / total for event, weight in weights.items()}


def expectations(spec, chart, max_rollout_attempts: int) -> dict[str, float]:
    a = decision_shares(spec, chart, ROLLOUT)["abort_rollout"]
    f = decision_shares(spec, chart, BAKE)["fail_bake"]
    return {CHANGE_FAIL: f, RELEASE_SUCCESS: (1 - a ** max_rollout_attempts) * (1 - f)}


def _claim(observation, *, target, expected, rule, assumptions, eligibility, reason):
    return GroundTruthClaim(
        claim_id=f"software_delivery.mechanistic.{target.split('.')[1]}",
        kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target_name=target, expected=expected, comparison_rule=rule, assumptions=assumptions,
        eligibility_rule=eligibility, eligible=reason is None, ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"),
    )


def _reason(p: float, size: int, rule: StatisticalRule) -> str | None:
    if size == 0:
        return "no unit of this rate concluded in the window"
    if min(size * p, size * (1 - p)) < rule.min_expected:
        return f"expected count per outcome is below the minimum {rule.min_expected}"
    return None


def rate_result(observation, target: str, p: float, counts: tuple[int, int],
                rule: StatisticalRule = DEFAULT_RULE) -> ClaimResult:
    hits, size = counts
    reason = _reason(p, size, rule)
    comparison = _EXACT if reason else GroundTruthComparisonRule(
        kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=rule.z * math.sqrt(p * (1 - p) / size))
    claim = _claim(
        observation, target=target, expected=p, rule=comparison,
        assumptions=("independent decisions per counted unit, weights normalized",
                     f"tolerance is {rule.z} standard deviations of a binomial share"),
        eligibility=f"min(n*p, n*(1-p)) >= {rule.min_expected}", reason=reason,
    )
    observed = hits / size if size else None
    result = PopulationClaim(claim, unit="share", sample_size=size, min_sample=rule.min_expected)
    if reason is not None:
        return ClaimResult(result, observed=observed, passed=None, detail=reason)
    passed = abs(observed - p) <= comparison.tolerance
    return ClaimResult(result, observed=observed, passed=passed,
                       detail=None if passed else f"observed {observed:.4f}, expected {p:.4f}")


def _no_expectation(observation, metric) -> ClaimResult:
    reason = ("not derivable by this domain" if metric.derivability == "not_derivable"
              else "no closed-form expectation: the value depends on queueing at finite "
                   "resources or on the arrival process")
    claim = _claim(observation, target=metric.metric_id, expected=0.0, rule=_EXACT,
                   assumptions=("a mechanistic claim needs an expectation derived from the configuration",),
                   eligibility="a configured closed form exists", reason=reason)
    return ClaimResult(PopulationClaim(claim, unit=metric.unit), observed=None, passed=None, detail=reason)


def delivery_claims(observation, persistence, config, rule: StatisticalRule = DEFAULT_RULE):
    """One claim per catalog metric of the domain: two are eligible, the rest are not."""
    records = read_records(persistence, start_at=observation.start_at,
                           observed_until=observation.observed_until)
    chart = observation.support.case_entity_type.chart_factory
    expected = expectations(observation.spec, chart, config.max_rollout_attempts)
    counts = {CHANGE_FAIL: change_fail_counts(records), RELEASE_SUCCESS: release_success_counts(records)}
    return tuple(
        rate_result(observation, m.metric_id, expected[m.metric_id], counts[m.metric_id], rule)
        if m.metric_id in expected else _no_expectation(observation, m)
        for m in METRICS
    )


def assess_delivery_job(job, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    state = job.state()
    config = job.definition.config_model.model_validate_json(state.config_json)
    return delivery_claims(observe_job(job), job.domain_persistence, config, rule)
