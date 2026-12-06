"""Compute the Security metrics this domain supports, over a half-open window (#736).

``measure`` returns a ``MetricResult`` that carries the metric's derivability and
evidence class with its value. A zero denominator or an empty population is
``undefined`` and a metric with no supporting record is ``not_derivable``: neither
is reported as zero. Ratios and means are exact ``Fraction`` values.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from fractions import Fraction

from sose.organizational.model_spec import EvidenceClass

from .history import IncidentFacts, SecurityFacts
from .metric_catalog import BY_ID, Derivability

SECONDS_PER_HOUR = 3_600
SECONDS_PER_DAY = 86_400


class Undefined(Exception):
    """The formula has no value here, for example an empty population."""


class Status(StrEnum):
    VALUE = "value"
    UNDEFINED = "undefined"
    NOT_DERIVABLE = "not_derivable"


@dataclass(frozen=True, slots=True)
class Window:
    """A half-open period ``[start, end)`` of logical time."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None or self.end <= self.start:
            raise ValueError("a window is timezone-aware and ends after it starts")

    def contains(self, at: datetime | None) -> bool:
        return at is not None and self.start <= at < self.end


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: Status
    value: int | Fraction | None
    derivability: Derivability
    evidence: EvidenceClass | None
    reason: str = ""


def _ratio(numerator: int | Fraction, denominator: int | Fraction) -> Fraction:
    if denominator == 0:
        raise Undefined("the population is empty")
    return Fraction(numerator) / Fraction(denominator)


def _in(delta: timedelta, seconds: int) -> Fraction:
    return Fraction(delta // timedelta(seconds=1), seconds)


def _mean(values: list[Fraction]) -> Fraction:
    return _ratio(sum(values, Fraction(0)), len(values))


def _opened(facts: SecurityFacts, window: Window) -> list[IncidentFacts]:
    return [item for item in facts.incidents if window.contains(item.opened_at)]


def security_incident_count(facts: SecurityFacts, window: Window) -> int:
    return len(_opened(facts, window))


def mean_time_to_detect(facts: SecurityFacts, window: Window) -> Fraction:
    delays = []
    for incident in _opened(facts, window):
        onset = None if incident.threat_id is None else facts.onsets.get(incident.threat_id)
        if onset is not None:
            detected = facts.detection(incident.detection_id).detected_at
            delays.append(_in(detected - onset, SECONDS_PER_HOUR))
    return _mean(delays)


def mean_time_to_contain(facts: SecurityFacts, window: Window) -> Fraction:
    return _mean([_in(item.contained_at - facts.detection(item.detection_id).detected_at,
                      SECONDS_PER_HOUR)
                  for item in facts.incidents if window.contains(item.contained_at)])


def mean_time_to_remediate(facts: SecurityFacts, window: Window) -> Fraction:
    return _mean([_in(item.remediated_at - item.discovered_at, SECONDS_PER_DAY)
                  for item in facts.vulnerabilities if window.contains(item.remediated_at)])


def vulnerability_remediation_sla_rate(facts: SecurityFacts, window: Window) -> Fraction:
    due = [item for item in facts.vulnerabilities if window.contains(item.sla_due_at)
           and not (item.risk_accepted_at is not None and item.risk_accepted_at <= item.sla_due_at)]
    met = [item for item in due
           if item.remediated_at is not None and item.remediated_at <= item.sla_due_at]
    return _ratio(len(met), len(due))


def critical_vulnerability_count(facts: SecurityFacts, window: Window) -> int:
    return sum(1 for item in facts.vulnerabilities if item.severity == "critical"
               and item.state_at(window.end) in {"open", "remediating"})


def security_control_compliance(facts: SecurityFacts, window: Window) -> Fraction:
    latest: dict[str, tuple[datetime, str]] = {}
    for test in facts.control_tests:
        completion = test.completion
        if completion is not None and window.contains(completion.at):
            current = latest.get(test.control_id)
            if current is None or completion.at >= current[0]:
                latest[test.control_id] = (completion.at, completion.to_state)
    return _ratio(sum(1 for _, state in latest.values() if state == "passed"), len(latest))


Formula = Callable[[SecurityFacts, Window], int | Fraction]
# One formula per metric that is not ``not_derivable``.
FORMULAS: Mapping[str, Formula] = {
    "security.critical_vulnerability_count": critical_vulnerability_count,
    "security.mean_time_to_contain": mean_time_to_contain,
    "security.mean_time_to_detect": mean_time_to_detect,
    "security.mean_time_to_remediate": mean_time_to_remediate,
    "security.security_control_compliance": security_control_compliance,
    "security.security_incident_count": security_incident_count,
    "security.vulnerability_remediation_sla_rate": vulnerability_remediation_sla_rate,
}


def measure(facts: SecurityFacts, metric_id: str, window: Window) -> MetricResult:
    """The value of one catalog metric over ``window``, labelled with its derivability."""
    definition = BY_ID[metric_id]

    def result(status: Status, value: int | Fraction | None = None, reason: str = "") -> MetricResult:
        return MetricResult(metric_id, status, value, definition.derivability, definition.evidence,
                            reason)

    if definition.derivability is Derivability.NOT_DERIVABLE:
        return result(Status.NOT_DERIVABLE, reason=definition.note)
    try:
        return result(Status.VALUE, FORMULAS[metric_id](facts, window))
    except Undefined as exc:
        return result(Status.UNDEFINED, reason=str(exc))


def measure_all(facts: SecurityFacts, window: Window) -> tuple[MetricResult, ...]:
    return tuple(measure(facts, metric_id, window) for metric_id in sorted(BY_ID))
