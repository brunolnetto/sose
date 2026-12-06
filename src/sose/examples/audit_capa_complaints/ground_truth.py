"""Metric-level claims of an Audit, CAPA and complaints workload run (#738, #699).

The domain-neutral claims of ``sose.workload.ground_truth.assess_job`` already
cover the arrival count and the share of each sampled decision (``verdict``,
``action`` and ``effectiveness``; every candidate is always enabled, so those
shares are eligible). This module adds one claim per catalog metric:

- ``quality.corrective_action_on_time_rate`` has an exact mechanistic
  expectation. A complaint CAPA takes no resource, every delay is a whole number
  of ticks and it opens at a planning boundary, so its ``j``-th effectiveness
  check happens exactly ``plan + j * (implement + verify)`` after it opens. It is
  therefore on time iff its complaint's number of ``ineffective`` decisions is at
  most ``K``, the largest ``k`` with ``plan + (k + 1) * (implement + verify) <=
  allowance.complaint``. The expectation counts decisions; the measured value
  reads only CAPA transitions. Eligible whenever a CAPA falls due in the window;
- ``quality.customer_complaint_rate`` has an exact expectation: every arrival in
  the window is one complaint received (workload screening merges none), over the
  configured delivery volume of the window. Eligible when that input is supplied;
- ``quality.audit_nonconformity_rate`` has no population: workload mode records no
  audit, so its claim is ineligible and says why. An ineligible claim is neither a
  failure nor ground truth.
"""

from __future__ import annotations

from datetime import datetime
from fractions import Fraction

from sose.organizational.domain_reference_ground_truth import (
    GroundTruthClaim,
    GroundTruthComparisonKind,
    GroundTruthComparisonRule,
    GroundTruthKind,
    GroundTruthTargetKind,
)
from sose.workload.ground_truth import ClaimResult, PopulationClaim
from sose.workload.observation import observe_job

from . import identity
from .config import AuditCapaComplaintsConfig
from .history import read_facts
from .metric_catalog import BY_ID, MetricDefinition
from .metrics import Status, Window, config_inputs, measure

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)
NONCONFORMITY = "quality.audit_nonconformity_rate"
ON_TIME = "quality.corrective_action_on_time_rate"
COMPLAINTS = "quality.customer_complaint_rate"
ON_TIME_ASSUMPTION = ("a complaint CAPA's j-th effectiveness check happens exactly plan + j * "
                      "(implement + verify) after it opens: it holds no resource and every delay "
                      "is a whole number of ticks")
COMPLAINT_ASSUMPTION = "workload screening merges no complaint: each arrival is one complaint"
NO_AUDITS = "workload mode records no audit, so this metric has no population"


def checks_allowed(config: AuditCapaComplaintsConfig) -> int:
    """``K + 1``: how many effectiveness checks a complaint CAPA can take and still be on time."""
    delays = config.delays
    return max((config.allowance.complaint - delays.plan) // (delays.implement + delays.verify), 0)


def _claim(observation, metric: MetricDefinition, *, expected, assumptions, eligibility,
           reason) -> PopulationClaim:
    claim = GroundTruthClaim(
        claim_id=f"audit_capa_complaints.mechanistic.{metric.metric_id.split('.')[1]}",
        kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target_name=metric.metric_id, expected=expected, comparison_rule=_EXACT,
        assumptions=assumptions, eligibility_rule=eligibility, eligible=reason is None,
        ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"))
    return PopulationClaim(claim, unit=metric.unit.value)


def _compare(claim: PopulationClaim, expected: Fraction, measured) -> ClaimResult:
    observed = float(measured.value)
    passed = measured.value == expected
    return ClaimResult(claim, observed=observed, passed=passed,
                       detail=None if passed else f"observed {observed:.6f}, expected {float(expected):.6f}")


def _ineligible(claim: PopulationClaim, measured, reason: str) -> ClaimResult:
    observed = None if measured.status is not Status.VALUE else float(measured.value)
    return ClaimResult(claim, observed=observed, passed=None, detail=reason)


def _ineffective(observation) -> dict[str, int]:
    return {case.case_id: sum(1 for event in case.transitions
                              if event.payload["trigger"] == "ineffective")
            for case in observation.cases}


def _on_time(observation, facts, window: Window, config: AuditCapaComplaintsConfig,
             measured) -> ClaimResult:
    allowed = checks_allowed(config)
    failures = _ineffective(observation)
    by_capa = {identity.capa_id(case_id): count for case_id, count in failures.items()}
    due = [capa for capa in facts.capas if window.contains(capa.due_at)]
    expected = Fraction(sum(1 for capa in due if by_capa[capa.id] < allowed), len(due) or 1)
    reason = None if due else "no CAPA fell due in the window"
    claim = _claim(observation, BY_ID[ON_TIME], expected=float(expected),
                   assumptions=(ON_TIME_ASSUMPTION,),
                   eligibility="at least one CAPA due in the window", reason=reason)
    return _ineligible(claim, measured, reason) if reason else _compare(claim, expected, measured)


def _complaint_rate(observation, window: Window, config: AuditCapaComplaintsConfig,
                    measured) -> ClaimResult:
    units = config.delivered_units_per_day
    arrivals = sum(1 for case in observation.cases if case.entity is not None and window.contains(
        datetime.fromisoformat(case.entity.attributes["arrived_at"])))
    reason = None if units is not None else "delivered_units_per_day was not supplied"
    expected = Fraction(arrivals) / (units * window.days) if units is not None else Fraction(0)
    claim = _claim(observation, BY_ID[COMPLAINTS], expected=float(expected),
                   assumptions=(COMPLAINT_ASSUMPTION,),
                   eligibility="the delivery volume input is supplied", reason=reason)
    return _ineligible(claim, measured, reason) if reason else _compare(claim, expected, measured)


def quality_claims(observation, persistence, config: AuditCapaComplaintsConfig
                   ) -> tuple[ClaimResult, ...]:
    """One claim per catalog quality metric over the observed window."""
    facts = read_facts(persistence, observation.owner_id)
    window = Window(observation.start_at, observation.observed_until)
    inputs = config_inputs(config)

    def measured(metric_id: str):
        return measure(facts, metric_id, window, inputs)

    nonconformity = _claim(observation, BY_ID[NONCONFORMITY], expected=0.0,
                           assumptions=(NO_AUDITS,), eligibility="audits are recorded",
                           reason=NO_AUDITS)
    return (
        _ineligible(nonconformity, measured(NONCONFORMITY), NO_AUDITS),
        _on_time(observation, facts, window, config, measured(ON_TIME)),
        _complaint_rate(observation, window, config, measured(COMPLAINTS)),
    )


def assess_quality_job(job) -> tuple[ClaimResult, ...]:
    observation = observe_job(job)
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return quality_claims(observation, job.domain_persistence, config)
