"""Metric-level claims of a Security Operations workload run (#736, #699).

The domain-neutral claims of ``sose.workload.ground_truth.assess_job`` already
cover the arrival count and the share of each sampled decision (``alerting``,
``hunt`` and ``triage``; every candidate is always enabled, so those shares are
eligible). This module adds one claim per catalog ``security.*`` metric:

- ``security.mean_time_to_contain`` has an exact mechanistic lower bound: an
  incident is contained no earlier than ``delays.triage + delays.contain`` after
  the detection it came from, since waiting for an analyst only adds time. The
  claim is eligible whenever an incident was contained in the window;
- every other metric has no closed form that follows from the configuration (it
  depends on onset times relative to the hunt schedule, on queueing for analysts,
  or on records workload mode does not create), so its claim is ineligible and
  says why. An ineligible claim is neither a failure nor ground truth.

The measured value comes from ``metrics.measure``, which reads recorded
transitions only, never the decisions.
"""

from __future__ import annotations

from datetime import timedelta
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

from .config import SecurityOperationsConfig
from .history import read_facts
from .metric_catalog import DEFINITIONS, MetricDefinition
from .metrics import Status, Window, measure

_EXACT = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.EXACT)
_LOWER = GroundTruthComparisonRule(kind=GroundTruthComparisonKind.LOWER_BOUND)
CONTAIN = "security.mean_time_to_contain"
CONTAIN_ASSUMPTION = ("a detection is triaged for delays.triage once an analyst holds it, and its "
                      "incident is contained delays.contain after it opens; waiting for an "
                      "analyst only adds time")
NO_CLOSED_FORM = "a mechanistic claim needs an expectation derived from the configuration"
NO_RECORDS = ("workload mode records no vulnerability and no control test, so this metric "
              "has no population")
REASONS = {
    "security.critical_vulnerability_count": NO_RECORDS,
    "security.mean_time_to_remediate": NO_RECORDS,
    "security.security_control_compliance": NO_RECORDS,
    "security.vulnerability_remediation_sla_rate": NO_RECORDS,
    "security.mean_time_to_detect": "depends on each onset's position relative to the hunt "
                                    "schedule and on tick quantization; no closed form",
    "security.security_incident_count": "depends on hunt timing and on detections still in "
                                        "triage at the window end; no closed form",
}


def _hours(delta: timedelta) -> Fraction:
    return Fraction(delta // timedelta(seconds=1), 3600)


def _claim(observation, metric: MetricDefinition, *, expected, rule, assumptions, eligibility,
           reason) -> GroundTruthClaim:
    return GroundTruthClaim(
        claim_id=f"security_operations.mechanistic.{metric.metric_id.split('.')[1]}",
        kind=GroundTruthKind.MECHANISTIC, target_kind=GroundTruthTargetKind.METRIC,
        target_name=metric.metric_id, expected=expected, comparison_rule=rule,
        assumptions=assumptions, eligibility_rule=eligibility, eligible=reason is None,
        ineligibility_reason=reason,
        provenance=(f"workload seed {observation.spec.seed}",
                    f"domain {observation.domain!r} owner {observation.owner_id!r}"))


def _contain_result(observation, metric: MetricDefinition, config: SecurityOperationsConfig,
                    measured) -> ClaimResult:
    bound = _hours(config.delays.triage + config.delays.contain)
    reason = None if measured.status is Status.VALUE else "no incident was contained in the window"
    claim = _claim(observation, metric, expected=float(bound), rule=_LOWER,
                   assumptions=(CONTAIN_ASSUMPTION,),
                   eligibility="at least one incident contained in the window", reason=reason)
    population = PopulationClaim(claim, unit=metric.unit.value)
    if reason is not None:
        return ClaimResult(population, observed=None, passed=None, detail=reason)
    observed = float(measured.value)
    passed = observed >= float(bound)
    return ClaimResult(population, observed=observed, passed=passed,
                       detail=None if passed else f"observed {observed:.4f} h below {float(bound)} h")


def _no_expectation(observation, metric: MetricDefinition, measured) -> ClaimResult:
    reason = metric.note if metric.derivability.value == "not_derivable" else REASONS[metric.metric_id]
    claim = _claim(observation, metric, expected=0.0, rule=_EXACT,
                   assumptions=(NO_CLOSED_FORM,),
                   eligibility="a configured closed form exists", reason=reason)
    observed = None if measured.status is not Status.VALUE else float(measured.value)
    return ClaimResult(PopulationClaim(claim, unit=metric.unit.value), observed=observed,
                       passed=None, detail=reason)


def security_claims(observation, persistence, config: SecurityOperationsConfig
                    ) -> tuple[ClaimResult, ...]:
    """One claim per catalog security metric over the observed window."""
    facts = read_facts(persistence, observation.owner_id)
    window = Window(observation.start_at, observation.observed_until)
    results = []
    for metric in DEFINITIONS:
        measured = measure(facts, metric.metric_id, window)
        if metric.metric_id == CONTAIN:
            results.append(_contain_result(observation, metric, config, measured))
        else:
            results.append(_no_expectation(observation, metric, measured))
    return tuple(results)


def assess_security_job(job) -> tuple[ClaimResult, ...]:
    observation = observe_job(job)
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return security_claims(observation, job.domain_persistence, config)
