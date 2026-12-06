"""Mechanistic retention claims of a Product usage workload run (#731, #699).

Every day ``n >= 1`` after its first-session day, a user who has not abandoned
takes the ``engagement`` decision once, with the normalized weights ``r``
(``return_visit``), ``s`` (``stay_away``) and ``a`` (``abandon``); a return is
the only way to hold a session that day. So, from the configuration alone,

    E[retention_dn] = r * (1 - a) ** (n - 1)

for every cohort user whose day ``n`` is complete. The claim is compared with
the measured retention (``metrics``, which reads session starts, never the
decisions) within ``z`` binomial standard deviations, and is ineligible below
the rule's minimum expected count. No other product metric has a closed-form
expectation here; ``product_claims`` says so with an ineligible claim each.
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
from .metrics import read_records, retention_counts
from .workload import ENGAGEMENT

RETENTION_DAYS = (1, 7, 30)
_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)


def engagement_shares(spec, chart) -> dict[str, float]:
    """Normalized engagement weights: the chart's, with the spec's overrides."""
    policy = chart_policy(chart)
    overrides = spec.decisions.get(ENGAGEMENT.name, {})
    weights = {event: float(overrides.get(event, policy.declared_weight(event)))
               for event in sorted(ENGAGEMENT.candidates)}
    total = sum(weights.values())
    return {event: weight / total for event, weight in weights.items()}


def expected_retention(shares: dict[str, float], n: int) -> float:
    return shares["return_visit"] * (1 - shares["abandon"]) ** (n - 1)


def _claim(observation, *, claim_id, target, expected, rule, assumptions, eligibility, reason):
    return GroundTruthClaim(
        claim_id=claim_id, kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target_name=target, expected=expected, comparison_rule=rule, assumptions=assumptions,
        eligibility_rule=eligibility, eligible=reason is None, ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"),
    )


def _reason(p: float, size: int, rule: StatisticalRule) -> str | None:
    if size == 0:
        return "no cohort user has this day complete"
    if min(size * p, size * (1 - p)) < rule.min_expected:
        return f"expected count per outcome is below the minimum {rule.min_expected}"
    return None


def _retention_result(observation, records, shares, n: int, rule: StatisticalRule) -> ClaimResult:
    retained, size = retention_counts(records, n)
    p = expected_retention(shares, n)
    reason = _reason(p, size, rule)
    comparison = _EXACT if reason else GroundTruthComparisonRule(
        kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=rule.z * math.sqrt(p * (1 - p) / size))
    claim = _claim(
        observation, claim_id=f"product_usage.mechanistic.retention_d{n}", target=f"product.retention_d{n}",
        expected=p, rule=comparison,
        assumptions=("one engagement decision per surviving user and day, weights normalized",
                     "a session on day n happens if and only if the day-n decision is return_visit",
                     f"tolerance is {rule.z} standard deviations of a binomial share"),
        eligibility=f"min(n*p, n*(1-p)) >= {rule.min_expected}", reason=reason,
    )
    observed = retained / size if size else None
    result = PopulationClaim(claim, unit="share of cohort", sample_size=size, min_sample=rule.min_expected)
    if reason is not None:
        return ClaimResult(result, observed=observed, passed=None, detail=reason)
    passed = abs(observed - p) <= comparison.tolerance
    return ClaimResult(result, observed=observed, passed=passed,
                       detail=None if passed else f"observed {observed:.4f}, expected {p:.4f}")


def _no_expectation(observation, metric) -> ClaimResult:
    reason = ("not derivable by this domain" if metric.derivability == "not_derivable"
              else "no closed-form expectation of this metric follows from the configuration")
    claim = _claim(observation, claim_id=f"product_usage.mechanistic.{metric.metric_id.split('.')[1]}",
                   target=metric.metric_id, expected=0.0, rule=_EXACT,
                   assumptions=("a mechanistic claim needs an expectation derived from the configuration",),
                   eligibility="a configured closed form exists", reason=reason)
    return ClaimResult(PopulationClaim(claim, unit=metric.unit), observed=None, passed=None, detail=reason)


def product_claims(observation, persistence, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    """One claim per catalog product metric: retention is eligible, the rest are not."""
    records = read_records(persistence, start_at=observation.start_at,
                           observed_until=observation.observed_until)
    shares = engagement_shares(observation.spec, observation.support.case_entity_type.chart_factory)
    retention = {f"product.retention_d{n}": n for n in RETENTION_DAYS}
    return tuple(
        _retention_result(observation, records, shares, retention[m.metric_id], rule)
        if m.metric_id in retention else _no_expectation(observation, m)
        for m in METRICS
    )


def assess_product_job(job, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    return product_claims(observe_job(job), job.domain_persistence, rule)
