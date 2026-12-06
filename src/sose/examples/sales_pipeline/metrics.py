"""Compute the Sales metrics this domain supports, over a half-open window (#732).

``measure`` returns a ``MetricResult`` that carries the metric's derivability and
evidence class with its value, so a proxy or an input-dependent value is never
mistaken for an observed one. A zero denominator is ``undefined``, a missing input
is ``input_missing`` and a metric with no supporting record is ``not_derivable``:
none of them is reported as zero. Ratios and means are exact ``Fraction`` values.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from typing import Any

from sose.organizational.model_spec import EvidenceClass

from . import vocabulary as v
from .history import ContractFacts, OpportunityFacts, PipelineFacts, open_pipeline
from .metric_catalog import BY_ID, Derivability

SECONDS_PER_DAY = 86_400


class Undefined(Exception):
    """The formula has no value here, for example a zero denominator."""


class InputMissing(Exception):
    """An input the metric needs was not supplied."""


class Status(StrEnum):
    VALUE = "value"
    UNDEFINED = "undefined"
    INPUT_MISSING = "input_missing"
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
    value: int | Fraction | float | None
    derivability: Derivability
    evidence: EvidenceClass | None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Inputs:
    """Inputs the canonical facts do not carry. Stage probabilities are assumed.

    ``forecast`` is a ``forecast.SalesForecastEvaluation`` read from the durable
    pipeline forecast records of a workload job (#757).
    """

    stage_probabilities: Mapping[str, Fraction] | None = None
    forecast: Any = None


NO_INPUTS = Inputs()


# --- selections ------------------------------------------------------------------------------


def _closed(facts: PipelineFacts, window: Window, kind: str | None = None
            ) -> list[OpportunityFacts]:
    return [item for item in facts.opportunities
            if item.close is not None and window.contains(item.close.at)
            and kind in (None, item.kind)]


def _won(facts: PipelineFacts, window: Window, kind: str | None = None) -> list[OpportunityFacts]:
    return [item for item in _closed(facts, window, kind) if item.close.to_state == v.WON]


def _signed(facts: PipelineFacts, window: Window, kind: str | None = None
            ) -> list[ContractFacts]:
    return [item for item in facts.contracts if window.contains(item.signed_at)
            and kind in (None, facts.opportunity(item.opportunity_id).kind)]


def _ratio(numerator: int | Fraction, denominator: int | Fraction) -> Fraction:
    if denominator == 0:
        raise Undefined("the denominator is zero")
    return Fraction(numerator) / Fraction(denominator)


def _days(delta: timedelta) -> Fraction:
    return Fraction(delta // timedelta(seconds=1), SECONDS_PER_DAY)


def _mean(values: list[Fraction]) -> Fraction:
    return _ratio(sum(values, Fraction(0)), len(values))


def _amount(items: Iterable[ContractFacts | object], field: str) -> int:
    items = list(items)
    if len({item.currency for item in items}) > 1:
        raise Undefined("amounts in more than one currency, and no exchange rate")
    return sum(getattr(item, field) for item in items)


# --- formulas ----------------------------------------------------------------------------------

Formula = Callable[[PipelineFacts, Window, Inputs], int | Fraction | float]


def bookings(facts: PipelineFacts, window: Window, _inputs: Inputs = NO_INPUTS) -> int:
    return _amount(_signed(facts, window), "contract_amount_minor")


def _kind_bookings(kind: str) -> Formula:
    return lambda facts, window, _inputs: _amount(_signed(facts, window, kind),
                                                  "contract_amount_minor")


def average_deal_size(facts: PipelineFacts, window: Window, _inputs: Inputs = NO_INPUTS
                      ) -> Fraction:
    return _ratio(bookings(facts, window), len(_signed(facts, window)))


def discount_rate(facts: PipelineFacts, window: Window, _inputs: Inputs) -> Fraction:
    signed = _signed(facts, window)
    return 1 - _ratio(_amount(signed, "contract_amount_minor"),
                      _amount(signed, "list_amount_minor"))


def win_rate(facts: PipelineFacts, window: Window, _inputs: Inputs = NO_INPUTS) -> Fraction:
    return _ratio(len(_won(facts, window)), len(_closed(facts, window)))


def lost_rate(facts: PipelineFacts, window: Window, _inputs: Inputs) -> Fraction:
    return 1 - win_rate(facts, window)


def opportunity_to_customer_rate(facts: PipelineFacts, window: Window, _inputs: Inputs
                                 ) -> Fraction:
    return _ratio(len(_won(facts, window, v.NEW_BUSINESS)),
                  len(_closed(facts, window, v.NEW_BUSINESS)))


def lead_to_opportunity_rate(facts: PipelineFacts, window: Window, _inputs: Inputs) -> Fraction:
    decided = [lead.decision for lead in facts.leads
               if lead.decision is not None and window.contains(lead.decision.at)]
    converted = [item for item in decided if item.to_state == "converted"]
    return _ratio(len(converted), len(decided))


def opportunities_created(facts: PipelineFacts, window: Window, _inputs: Inputs) -> int:
    return sum(1 for item in facts.opportunities if window.contains(item.created_at))


def average_days_to_close_won(facts: PipelineFacts, window: Window,
                              _inputs: Inputs = NO_INPUTS) -> Fraction:
    return _mean([_days(item.close.at - item.created_at) for item in _won(facts, window)])


def sales_cycle_length(facts: PipelineFacts, window: Window, _inputs: Inputs) -> Fraction:
    return _mean([_days(item.close.at - facts.lead(item.lead_id).created_at)
                  for item in _won(facts, window, v.NEW_BUSINESS)])


def pipeline_value(facts: PipelineFacts, at: datetime) -> int:
    return _amount(open_pipeline(facts, at), "amount_minor")


def sales_target(facts: PipelineFacts, window: Window, _inputs: Inputs = NO_INPUTS) -> int:
    quotas = [quota for quota in facts.quotas
              if (quota.period_start, quota.period_end) == (window.start, window.end)]
    if not quotas:
        raise InputMissing("no exogenous quota covers exactly this window")
    return _amount(quotas, "amount_minor")


def weighted_pipeline(facts: PipelineFacts, window: Window, inputs: Inputs) -> Fraction:
    probabilities = inputs.stage_probabilities
    if probabilities is None:
        raise InputMissing("stage probabilities are an assumed input and were not supplied")
    if set(probabilities) != set(v.OPEN_STAGES) or any(
            not 0 <= Fraction(value) <= 1 for value in probabilities.values()):
        raise ValueError("stage probabilities give each open stage a value in [0, 1]")
    snapshot = open_pipeline(facts, window.end)
    _amount(snapshot, "amount_minor")
    return sum((item.amount_minor * Fraction(probabilities[item.stage]) for item in snapshot),
               Fraction(0))


def sales_velocity(facts: PipelineFacts, window: Window, _inputs: Inputs) -> Fraction:
    count = len(open_pipeline(facts, window.start))
    return _ratio(count * average_deal_size(facts, window) * win_rate(facts, window),
                  average_days_to_close_won(facts, window))


def forecast_accuracy(_facts: PipelineFacts, window: Window, inputs: Inputs) -> float:
    """``accuracy = 1 - WAPE`` of the metric policy over the forecast buckets inside the window."""
    if inputs.forecast is None:
        raise Undefined("no durable pipeline forecast was supplied: forecasts are issued in "
                        "workload mode with a forecast block (#757)")
    summary = inputs.forecast.accuracy_in(window.start, window.end)
    if "accuracy" not in summary.metrics:
        raise Undefined(f"forecast accuracy: {summary.ineligible['accuracy']}")
    return summary.metrics["accuracy"]


# One formula per metric that is not ``not_derivable``.
FORMULAS: Mapping[str, Formula] = {
    "sales.average_days_to_close_won": average_days_to_close_won,
    "sales.average_deal_size": average_deal_size,
    "sales.average_revenue_per_sales_rep": lambda facts, window, _inputs: _ratio(
        bookings(facts, window), len(facts.reps)),
    "sales.bookings": bookings,
    "sales.discount_rate": discount_rate,
    "sales.expansion_revenue": _kind_bookings(v.EXPANSION),
    "sales.forecast_accuracy": forecast_accuracy,
    "sales.lead_to_opportunity_rate": lead_to_opportunity_rate,
    "sales.lost_rate": lost_rate,
    "sales.new_logo_revenue": _kind_bookings(v.NEW_BUSINESS),
    "sales.opportunities_created": opportunities_created,
    "sales.opportunity_to_customer_rate": opportunity_to_customer_rate,
    "sales.pipeline_coverage": lambda facts, window, _inputs: _ratio(
        pipeline_value(facts, window.start), sales_target(facts, window)),
    "sales.pipeline_value": lambda facts, window, _inputs: pipeline_value(facts, window.end),
    "sales.quota_attainment": lambda facts, window, _inputs: _ratio(
        bookings(facts, window), sales_target(facts, window)),
    "sales.sales_cycle_length": sales_cycle_length,
    "sales.sales_target": sales_target,
    "sales.sales_velocity": sales_velocity,
    "sales.weighted_pipeline": weighted_pipeline,
    "sales.win_rate": win_rate,
}


def measure(facts: PipelineFacts, metric_id: str, window: Window,
            inputs: Inputs = NO_INPUTS) -> MetricResult:
    """The value of one catalog metric over ``window``, labelled with its derivability."""
    definition = BY_ID[metric_id]

    def result(status: Status, value: Fraction | float | None = None, reason: str = ""
               ) -> MetricResult:
        return MetricResult(metric_id, status, value, definition.derivability,
                            definition.evidence, reason)

    if definition.derivability is Derivability.NOT_DERIVABLE:
        return result(Status.NOT_DERIVABLE, reason=definition.note)
    try:
        return result(Status.VALUE, FORMULAS[metric_id](facts, window, inputs))
    except Undefined as exc:
        return result(Status.UNDEFINED, reason=str(exc))
    except InputMissing as exc:
        return result(Status.INPUT_MISSING, reason=str(exc))


def measure_all(facts: PipelineFacts, window: Window, inputs: Inputs = NO_INPUTS
                ) -> tuple[MetricResult, ...]:
    return tuple(measure(facts, metric_id, window, inputs) for metric_id in sorted(BY_ID))
