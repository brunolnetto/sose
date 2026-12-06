"""Compute the quality metrics this domain supports, over a half-open window (#738).

``measure`` returns a ``MetricResult`` that carries the metric's derivability and
evidence class with its value. A zero denominator or an empty population is
``undefined`` and a missing input is ``input_missing``: neither is reported as
zero. Ratios are exact ``Fraction`` values.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from fractions import Fraction

from sose.organizational.model_spec import EvidenceClass

from .history import AccFacts
from .metric_catalog import BY_ID, Derivability

SECONDS_PER_DAY = 86_400


class Undefined(Exception):
    """The formula has no value here, for example an empty population."""


class InputMissing(Exception):
    """An input the formula needs was not supplied."""


class Status(StrEnum):
    VALUE = "value"
    UNDEFINED = "undefined"
    INPUT_MISSING = "input_missing"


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

    @property
    def days(self) -> Fraction:
        return Fraction((self.end - self.start) // timedelta(seconds=1), SECONDS_PER_DAY)


@dataclass(frozen=True, slots=True)
class Inputs:
    """Exogenous inputs some metrics need (``None`` when not supplied)."""

    delivered_units_per_day: int | None = None


NO_INPUTS = Inputs()


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: Status
    value: Fraction | None
    derivability: Derivability
    evidence: EvidenceClass
    reason: str = ""


def _ratio(numerator: int | Fraction, denominator: int | Fraction) -> Fraction:
    if denominator == 0:
        raise Undefined("the population is empty")
    return Fraction(numerator) / Fraction(denominator)


def _before(at: datetime | None, instant: datetime) -> bool:
    return at is not None and at < instant


def audit_nonconformity_rate(facts: AccFacts, window: Window, inputs: Inputs) -> Fraction:
    reported = [audit for audit in facts.audits if window.contains(audit.reported_at)]
    audited = {audit.id for audit in reported}
    nonconformities = sum(1 for finding in facts.findings if finding.audit_id in audited
                          and finding.confirmed_at is not None
                          and not _before(finding.withdrawn_at, window.end))
    return _ratio(nonconformities, sum(audit.requirements_audited for audit in reported))


def corrective_action_on_time_rate(facts: AccFacts, window: Window, inputs: Inputs) -> Fraction:
    due = [capa for capa in facts.capas if window.contains(capa.due_at)
           and not (capa.cancelled_at is not None and capa.cancelled_at <= capa.due_at)]
    met = [capa for capa in due if capa.closed_at is not None and capa.closed_at <= capa.due_at]
    return _ratio(len(met), len(due))


def customer_complaint_rate(facts: AccFacts, window: Window, inputs: Inputs) -> Fraction:
    if inputs.delivered_units_per_day is None:
        raise InputMissing("delivered_units_per_day was not supplied")
    received = sum(1 for complaint in facts.complaints if window.contains(complaint.received_at)
                   and not _before(complaint.merged_at, window.end))
    return _ratio(received, inputs.delivered_units_per_day * window.days)


Formula = Callable[[AccFacts, Window, Inputs], Fraction]
FORMULAS: Mapping[str, Formula] = {
    "quality.audit_nonconformity_rate": audit_nonconformity_rate,
    "quality.corrective_action_on_time_rate": corrective_action_on_time_rate,
    "quality.customer_complaint_rate": customer_complaint_rate,
}


def measure(facts: AccFacts, metric_id: str, window: Window, inputs: Inputs = NO_INPUTS) -> MetricResult:
    """The value of one catalog metric over ``window``, labelled with its derivability."""
    definition = BY_ID[metric_id]

    def result(status: Status, value: Fraction | None = None, reason: str = "") -> MetricResult:
        return MetricResult(metric_id, status, value, definition.derivability, definition.evidence,
                            reason)

    try:
        return result(Status.VALUE, FORMULAS[metric_id](facts, window, inputs))
    except Undefined as exc:
        return result(Status.UNDEFINED, reason=str(exc))
    except InputMissing as exc:
        return result(Status.INPUT_MISSING, reason=str(exc))


def measure_all(facts: AccFacts, window: Window, inputs: Inputs = NO_INPUTS) -> tuple[MetricResult, ...]:
    return tuple(measure(facts, metric_id, window, inputs) for metric_id in sorted(BY_ID))


def config_inputs(config) -> Inputs:
    """The exogenous inputs a configuration supplies."""
    return Inputs(delivered_units_per_day=config.delivered_units_per_day)
