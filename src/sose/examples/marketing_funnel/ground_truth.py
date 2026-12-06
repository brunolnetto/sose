"""Mechanistic claims of a Marketing funnel workload run (#733, #699).

Each claimed rate is a share of independent decisions whose candidates are all
enabled whenever the decision is taken (``always_enabled``), so its expectation
follows from the normalized decision weights alone (``e`` = email_response,
``c`` = conversion, ``s`` = sales_review):

- ``email_open_rate``  = (e.open + e.click) / (1 - e.bounce)
- ``email_click_rate`` = e.click / (1 - e.bounce)
- ``unsubscribe_rate`` = e.unsubscribe / (1 - e.bounce)
- ``website_conversion_rate`` = c.convert_lead + c.convert_signup
- ``mql_to_sql_rate`` = s.accept

The measured value (``metrics``, which reads transitions, never the decisions)
is compared within ``z`` binomial standard deviations, and a claim is
ineligible below the rule's minimum expected count. Every other marketing
metric gets an ineligible claim that says why it has no closed form.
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
from .metrics import email_counts, read_records, review_counts, website_conversion_counts
from .workload import CONVERSION, EMAIL_RESPONSE, SALES_REVIEW

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)


def decision_shares(spec, chart, point) -> dict[str, float]:
    """Normalized weights of one decision point: the chart's, with the spec's overrides."""
    policy = chart_policy(chart)
    overrides = spec.decisions.get(point.name, {})
    weights = {event: float(overrides.get(event, policy.declared_weight(event)))
               for event in sorted(point.candidates)}
    total = sum(weights.values())
    return {event: weight / total for event, weight in weights.items()}


def expectations(spec, chart) -> dict[str, float | None]:
    """Expected value of each claimed metric; ``None`` when every email bounces."""
    e = decision_shares(spec, chart, EMAIL_RESPONSE)
    c = decision_shares(spec, chart, CONVERSION)
    s = decision_shares(spec, chart, SALES_REVIEW)
    delivered = 1 - e["bounce_email"]
    email = {} if delivered <= 0 else {
        "marketing.email_open_rate": (e["open_email"] + e["click_email"]) / delivered,
        "marketing.email_click_rate": e["click_email"] / delivered,
        "marketing.unsubscribe_rate": e["unsubscribe_email"] / delivered,
    }
    return {
        "marketing.email_open_rate": None, "marketing.email_click_rate": None,
        "marketing.unsubscribe_rate": None, **email,
        "marketing.website_conversion_rate": c["convert_lead"] + c["convert_signup"],
        "marketing.mql_to_sql_rate": s["accept_lead"],
    }


def _counts(records) -> dict[str, tuple[int, int]]:
    emails = email_counts(records)
    return {
        "marketing.email_open_rate": emails["open"], "marketing.email_click_rate": emails["click"],
        "marketing.unsubscribe_rate": emails["unsubscribe"],
        "marketing.website_conversion_rate": website_conversion_counts(records),
        "marketing.mql_to_sql_rate": review_counts(records),
    }


def _claim(observation, *, target, expected, rule, assumptions, eligibility, reason):
    return GroundTruthClaim(
        claim_id=f"marketing_funnel.mechanistic.{target.split('.')[1]}", kind=GroundTruthKind.MECHANISTIC,
        target_kind=GroundTruthTargetKind.METRIC, target_name=target, expected=expected,
        comparison_rule=rule, assumptions=assumptions, eligibility_rule=eligibility,
        eligible=reason is None, ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"),
    )


def _reason(p: float | None, size: int, rule: StatisticalRule) -> str | None:
    if p is None:
        return "every email bounces, so no email is delivered"
    if size == 0:
        return "no decision of this kind is observed in the window"
    if min(size * p, size * (1 - p)) < rule.min_expected:
        return f"expected count per outcome is below the minimum {rule.min_expected}"
    return None


def _rate_result(observation, target: str, p: float | None, counts, rule: StatisticalRule) -> ClaimResult:
    hits, size = counts
    reason = _reason(p, size, rule)
    comparison = _EXACT if reason else GroundTruthComparisonRule(
        kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=rule.z * math.sqrt(p * (1 - p) / size))
    claim = _claim(
        observation, target=target, expected=0.0 if p is None else p, rule=comparison,
        assumptions=("one independent decision per counted unit, weights normalized",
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
              else "no closed-form expectation of this metric follows from the configuration")
    claim = _claim(observation, target=metric.metric_id, expected=0.0, rule=_EXACT,
                   assumptions=("a mechanistic claim needs an expectation derived from the configuration",),
                   eligibility="a configured closed form exists", reason=reason)
    return ClaimResult(PopulationClaim(claim, unit=metric.unit), observed=None, passed=None, detail=reason)


def funnel_claims(observation, persistence, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    """One claim per catalog marketing metric: the five decision shares are eligible, the rest are not."""
    records = read_records(persistence, start_at=observation.start_at,
                           observed_until=observation.observed_until)
    expected = expectations(observation.spec, observation.support.case_entity_type.chart_factory)
    counts = _counts(records)
    return tuple(
        _rate_result(observation, m.metric_id, expected[m.metric_id], counts[m.metric_id], rule)
        if m.metric_id in expected else _no_expectation(observation, m)
        for m in METRICS
    )


def assess_funnel_job(job, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    return funnel_claims(observe_job(job), job.domain_persistence, rule)
