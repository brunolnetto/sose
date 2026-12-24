"""Mechanistic claims of a Storefront workload run (#737, #699).

Four metrics have an expectation that follows from the configuration alone,
with ``s`` the normalized weights of a decision point (the chart's, with the
spec's overrides):

- ``ecommerce.cart_add_rate``: a session's first add can only come from the
  ``browse`` point, reached at steps ``1 .. T-1`` (``T`` the session timeout)
  until the shopper adds or leaves, so ``E = a/(a+l) * (1 - v^(T-1))`` with
  ``a, l, v`` the shares of ``add_to_cart``, ``leave`` and ``view_product``;
- ``ecommerce.return_rate``: every placed order takes one ``after_purchase``
  decision, and only kept or returned orders are delivered, so ``E = r/(k+r)``;
- ``storefront.order_cancellation_rate``: ``E = c``, the share of ``cancel_order``;
- ``storefront.payment_authorization_rate``: ``E`` = the share of ``authorize``.

Each is compared with the measured metric (``metrics``, which counts
transitions and never reads a decision) within ``z`` binomial standard
deviations. A claim is ineligible below the rule's minimum expected count, and
the cart-add claim also while a session is still open at the window end (an
open session would censor the share: shoppers who add stay longer). Every
other metric gets an ineligible claim with its reason.
"""

from __future__ import annotations

import math

from sose.core.entity_reads import entity_reads_of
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

from .foundation import SESSION
from .metric_catalog import METRICS
from .metrics import compute, read_records
from .workload_chart import AFTER_PURCHASE, AUTHORIZATION, BROWSE

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)


def shares(spec, chart, point) -> dict[str, float]:
    """Normalized weights of ``point``: the chart's, with the spec's overrides."""
    policy = chart_policy(chart)
    overrides = spec.decisions.get(point.name, {})
    weights = {event: float(overrides.get(event, policy.declared_weight(event))) for event in sorted(point.candidates)}
    total = sum(weights.values())
    return {event: weight / total for event, weight in weights.items()}


def expected_cart_add(browse: dict[str, float], timeout_steps: int) -> float:
    a, leave, v = browse["add_to_cart"], browse["leave"], browse["view_product"]
    return 0.0 if a == 0 else a / (a + leave) * (1 - v ** (timeout_steps - 1))


def expectations(spec, chart, timeout_steps: int) -> dict[str, float | None]:
    after = shares(spec, chart, AFTER_PURCHASE)
    delivered = after["keep_order"] + after["return_order"]
    return {
        "ecommerce.cart_add_rate": expected_cart_add(shares(spec, chart, BROWSE), timeout_steps),
        "ecommerce.return_rate": after["return_order"] / delivered if delivered else None,
        "storefront.order_cancellation_rate": after["cancel_order"],
        "storefront.payment_authorization_rate": shares(spec, chart, AUTHORIZATION)["authorize"],
    }


def _claim(observation, *, target, expected, rule, assumptions, eligibility, reason):
    return GroundTruthClaim(
        claim_id=f"storefront.mechanistic.{target.split('.')[1]}", kind=GroundTruthKind.MECHANISTIC,
        target_kind=GroundTruthTargetKind.METRIC, target_name=target, expected=expected,
        comparison_rule=rule, assumptions=assumptions, eligibility_rule=eligibility,
        eligible=reason is None, ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"),
    )


def _reason(p: float | None, size: int, rule: StatisticalRule, censored: bool) -> str | None:
    if p is None:
        return "the decision weights that define the expectation are all zero"
    if censored:
        return "a session is still open at the window end, which would censor the share"
    if size == 0:
        return "the metric has no population in the window"
    if min(size * p, size * (1 - p)) < rule.min_expected:
        return f"expected count per outcome is below the minimum {rule.min_expected}"
    return None


def _result(observation, metric, p, measured, rule, censored) -> ClaimResult:
    size = measured.sample_size or 0
    reason = _reason(p, size, rule, censored)
    comparison = _EXACT if reason else GroundTruthComparisonRule(
        kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE, tolerance=rule.z * math.sqrt(p * (1 - p) / size))
    claim = _claim(observation, target=metric.metric_id, expected=0.0 if p is None else p, rule=comparison,
                   assumptions=("decision weights normalized over the point's candidates",
                                "every candidate is enabled whenever the point is reached",
                                f"tolerance is {rule.z} standard deviations of a binomial share"),
                   eligibility=f"min(n*p, n*(1-p)) >= {rule.min_expected}", reason=reason)
    observed = measured.value if measured.status == "value" else None
    result = PopulationClaim(claim, unit=metric.unit, sample_size=size, min_sample=rule.min_expected)
    if reason is not None:
        return ClaimResult(result, observed=observed, passed=None, detail=reason)
    passed = abs(observed - p) <= comparison.tolerance
    return ClaimResult(result, observed=observed, passed=passed,
                       detail=None if passed else f"observed {observed:.4f}, expected {p:.4f}")


def _no_expectation(observation, metric) -> ClaimResult:
    reason = ("not derivable by this domain" if metric.derivability == "not_derivable"
              else "derived downstream from the export (ADR-0023), not by SOSE" if metric.downstream
              else "no closed-form expectation of this metric follows from the configuration")
    claim = _claim(observation, target=metric.metric_id, expected=0.0, rule=_EXACT,
                   assumptions=("a mechanistic claim needs an expectation derived from the configuration",),
                   eligibility="a configured closed form exists", reason=reason)
    return ClaimResult(PopulationClaim(claim, unit=metric.unit), observed=None, passed=None, detail=reason)


def storefront_claims(observation, persistence, config, rule: StatisticalRule = DEFAULT_RULE):
    """One claim per declared metric: four are eligible when populated, the rest are not."""
    persistence = entity_reads_of(persistence)
    records = read_records(persistence, start_at=observation.start_at, observed_until=observation.observed_until)
    measured = compute(records, cancellation_window=config.cancellation_window,
                       return_window=config.return_window)
    expected = expectations(observation.spec, observation.support.case_entity_type.chart_factory,
                            config.session_timeout_steps)
    open_session = any(e.entity_type == SESSION and e.state != "ended" for e in persistence.entities())
    return tuple(
        _result(observation, m, expected[m.metric_id], measured[m.metric_id], rule,
                censored=open_session and m.metric_id == "ecommerce.cart_add_rate")
        if m.metric_id in expected else _no_expectation(observation, m)
        for m in METRICS
    )


def assess_storefront_job(job, rule: StatisticalRule = DEFAULT_RULE) -> tuple[ClaimResult, ...]:
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return storefront_claims(observe_job(job), job.domain_persistence, config, rule)
