"""Ground truth of a Fleet workload run (#772, ADR-0003, ADR-0012 section 5).

``assess_job`` returns the domain-neutral claims of ``sose.workload.ground_truth``
(the INVARIANT claims, the arrival count and the ineligible offered load: Fleet
declares no service model) followed by one MECHANISTIC claim per candidate of each
sampled Fleet branch. Fleet's branches are drawn on the trip and the vehicle, not on
the workload case, so the neutral layer does not see them; this module counts them
from the stored transitions and derives each expected share from the chart's
declared weights alone, normalized over the candidates enabled at the point:

- ``trip_progress`` (``complete`` 0.9, ``interrupt`` 0.1) and ``trip_interruption``
  (``resume`` 0.8, ``abort`` 0.2): every candidate is enabled whenever the point is
  reached, because the only guard (``in_order``) receives the engine's ``now``;
- ``fault_triage``: ``write_off`` is guarded by the open assignment and its weight
  depends on the vehicle. The claim is eligible only when every triage of the run was
  taken under an open assignment, which the store shows; ``write_off`` is then
  disabled and the shares are ``0.55 / 0.95`` and ``0.40 / 0.95``.

The tolerance and the minimum expected count per outcome are those of the
``StatisticalRule`` fixed before the run. A share whose expectation cannot be derived
is an ineligible claim, never a failure.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.organizational.domain_reference_ground_truth import (
    GroundTruthClaim,
    GroundTruthComparisonKind,
    GroundTruthComparisonRule,
    GroundTruthKind,
    GroundTruthTargetKind,
)
from sose.workload import ground_truth as neutral
from sose.workload.decisions import DecisionPoint
from sose.workload.ground_truth import ClaimResult, PopulationClaim, StatisticalRule
from sose.workload.observation import TRANSITION

from .assignment import assignments
from .causality import VEHICLE_TYPE
from .statecharts import FAULT_TRIAGE, TRIP_INTERRUPTION, TRIP_PROGRESS, TripChart, VehicleChart
from .trip import TRIP_TYPE

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)
GUARDED = "write_off"
UNGUARDED_TRIAGE = ("a triage was taken without an open assignment: write_off is then "
                    "enabled with a weight that depends on the vehicle")


@dataclass(frozen=True, slots=True)
class Branch:
    """A sampled Fleet decision: its point, the aggregate and the state it is taken in."""

    point: DecisionPoint
    entity_type: str
    chart: type
    state: str


BRANCHES = (
    Branch(TRIP_PROGRESS, TRIP_TYPE, TripChart, "in_progress"),
    Branch(TRIP_INTERRUPTION, TRIP_TYPE, TripChart, "interrupted"),
    Branch(FAULT_TRIAGE, VEHICLE_TYPE, VehicleChart, "unavailable"),
)


def _decisions(persistence: Any, branch: Branch) -> list[Any]:
    return [event for event in persistence.events()
            if event.name == TRANSITION and event.entity_type == branch.entity_type
            and event.payload["from_state"] == branch.state
            and event.payload["trigger"] in branch.point.candidates]


def _assignment_open(persistence: Any, event: Any) -> bool:
    persistence = entity_reads_of(persistence)
    vehicle = persistence.entity(VEHICLE_TYPE, event.entity_id)
    return any(item.state in {"active", "ended"} and item.interval.contains(event.occurred_at)
               for item in assignments(persistence, vehicle.attributes["tenant_id"],
                                       vehicle_id=vehicle.id))


def enabled_candidates(persistence: Any, branch: Branch, decisions: list[Any]
                       ) -> tuple[frozenset[str] | None, str | None]:
    """The candidates enabled at every decision of the run, or why none can be fixed."""
    if branch.point is not FAULT_TRIAGE:
        return branch.point.candidates, None
    if all(_assignment_open(persistence, event) for event in decisions):
        return branch.point.candidates - {GUARDED}, None
    return None, UNGUARDED_TRIAGE


def expected_shares(branch: Branch, enabled: frozenset[str]) -> dict[str, float]:
    """Declared weights normalized over the enabled candidates; 0 for a disabled one."""
    policy = branch.chart.sose_transition_policy
    weights = {event: float(policy.declared_weight(event)) for event in sorted(enabled)}
    total = sum(weights.values())
    return {event: weights.get(event, 0.0) / total for event in sorted(branch.point.candidates)}


def _reason(p: float | None, n: int, rule: StatisticalRule, why: str | None) -> str | None:
    if why is not None:
        return why
    if p in (0.0, 1.0):
        return None if n >= 1 else "no decision observed"
    if min(n * p, n * (1 - p)) < rule.min_expected:
        return f"expected count per outcome is below the minimum {rule.min_expected}"
    return None


def _comparison(p: float, n: int, rule: StatisticalRule, reason: str | None):
    if reason is not None or p in (0.0, 1.0):
        return _EXACT
    return GroundTruthComparisonRule(kind=GroundTruthComparisonKind.ABSOLUTE_TOLERANCE,
                                     tolerance=rule.z * math.sqrt(p * (1 - p) / n))


def _claim(branch: Branch, event: str, p: float | None, n: int, rule: StatisticalRule,
           why: str | None, provenance: tuple[str, ...]) -> PopulationClaim:
    reason = _reason(p, n, rule, why)
    expected = 0.0 if p is None else p
    claim = GroundTruthClaim(
        claim_id=f"fleet.workload.mechanistic.decision.{branch.point.name}.{event}",
        kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target_name=f"decision.{branch.point.name}.{event}.share", expected=expected,
        comparison_rule=_comparison(expected, n, rule, reason),
        assumptions=(f"declared weights of {branch.chart.__name__} normalized over enabled candidates",
                     f"tolerance is {rule.z} standard deviations of a binomial share"),
        eligibility_rule=(f"enabled candidates are fixed and min(n*p, n*(1-p)) >= "
                          f"{rule.min_expected}"),
        eligible=reason is None, ineligibility_reason=reason, provenance=provenance,
    )
    return PopulationClaim(claim, unit="share of decisions", sample_size=n,
                           min_sample=rule.min_expected)


def _result(claim: PopulationClaim, observed: float | None) -> ClaimResult:
    if not claim.claim.eligible:
        return ClaimResult(claim, observed=observed, passed=None,
                           detail=claim.claim.ineligibility_reason)
    rule, expected = claim.claim.comparison_rule, claim.claim.expected
    passed = observed == expected if rule.kind is GroundTruthComparisonKind.EXACT else (
        abs(observed - expected) <= rule.tolerance)
    return ClaimResult(claim, observed=observed, passed=passed,
                       detail=None if passed else f"observed share {observed} vs {expected}")


def branch_results(persistence: Any, rule: StatisticalRule, provenance: tuple[str, ...]
                   ) -> list[ClaimResult]:
    results = []
    for branch in BRANCHES:
        decisions = _decisions(persistence, branch)
        chosen = Counter(event.payload["trigger"] for event in decisions)
        enabled, why = enabled_candidates(persistence, branch, decisions)
        shares = None if enabled is None else expected_shares(branch, enabled)
        n = len(decisions)
        for event in sorted(branch.point.candidates):
            p = None if shares is None else shares[event]
            claim = _claim(branch, event, p, n, rule, why, provenance)
            results.append(_result(claim, chosen[event] / n if n else None))
    return results


def _provenance(job: Any) -> tuple[str, ...]:
    state = job.state()
    return (f"fleet workload job {job.job_id!r}", f"configuration {state.config_json}",
            f"workload {state.workload_json}")


def assess_job(job: Any, rule: StatisticalRule = neutral.DEFAULT_RULE
               ) -> tuple[ClaimResult, ...]:
    """The neutral workload claims of ``job``, then Fleet's branch claims."""
    return (*neutral.assess_job(job, rule),
            *branch_results(job.domain_persistence, rule, _provenance(job)))


def failed(results: Iterable[ClaimResult]) -> list[str]:
    """The ids of the claims that failed."""
    return [result.claim.claim.claim_id for result in results if result.passed is False]
