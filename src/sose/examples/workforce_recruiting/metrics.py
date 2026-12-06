"""The twelve ``hr.*`` catalog metrics against the workforce record (#734, #704).

Each metric has a formula over persisted timestamps, a fidelity (the
``sose.export.semantics`` vocabulary: exact, proxy or missing) and an evidence
class (``ModelSpec``'s). ``OBSERVED`` means read by an explicit rule from the
SOSE record of a synthetic run; it never means empirical. A metric the domain
cannot support is ``missing``: it has no value and no evidence class, and it is
never filled with a stand-in.

In canonical mode every candidate's path and every employment offset is
configured, so a value is a consequence of the configuration and is not ground
truth about variation. Sampled offer and screening decisions are the workload
variant (``workload.py``), where the ADR-0012 claims apply.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sose.export.semantics import FIDELITIES
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.base import Persistence

from .entities import ABSENCE, APPLICATION, EMPLOYEE, OFFER, REQUISITION, SEPARATION
from .history import Record, WorkforceHistory, load_history

_DAY = timedelta(days=1)
# Requisitions and applications that may still reach their end timestamp.
OPEN_STATES = frozenset({"open", "offer_pending", "applied", "screening",
                         "interview_scheduled", "interviewing", "shortlisted", "offered"})


@dataclass(frozen=True, slots=True)
class HrMetric:
    """How one catalog metric maps onto the workforce record."""

    metric_id: str
    fidelity: str
    formula: str
    timestamps: tuple[str, ...] = ()
    unit: str = "ratio"
    note: str = ""

    def __post_init__(self) -> None:
        if self.fidelity not in FIDELITIES - {"assumed"}:
            raise ValueError(f"unsupported fidelity: {self.fidelity}")
        if self.fidelity != "exact" and not self.note:
            raise ValueError(f"{self.metric_id}: a non-exact metric needs a note")
        if (self.fidelity == "missing") != (not self.timestamps):
            raise ValueError(f"{self.metric_id}: only a missing metric has no timestamps")

    @property
    def evidence_class(self) -> EvidenceClass | None:
        return {"exact": EvidenceClass.OBSERVED, "proxy": EvidenceClass.ASSUMED}.get(
            self.fidelity)

    @property
    def derivable(self) -> bool:
        return self.fidelity != "missing"


_EMPLOYED = ("workforce_employee.created_at (hire)",
             "workforce_employee separate.occurred_at (exit)")

HR_METRICS: tuple[HrMetric, ...] = (
    HrMetric("hr.absenteeism_rate", "proxy",
             "unplanned absence time in window / employed time in window",
             ("workforce_absence.created_at", "workforce_absence close.occurred_at", *_EMPLOYED),
             note="No work schedule is modelled: every employed calendar day is assumed "
                  "to be scheduled time. Planned absence (vacation) is excluded."),
    HrMetric("hr.cost_per_hire", "missing", "recruiting cost / hires", unit="currency",
             note="No recruiting cost, fee or time-cost model exists; needs modelled cost "
                  "attributes (tier 2), never a configured constant."),
    HrMetric("hr.employee_engagement_score", "missing", "mean engagement response",
             unit="score_1_5",
             note="Not derived from the record: engagement is a synthetic survey response "
                  "with assumed parameters, drawn by the #748 adapter (engagement.py) under "
                  "the #745 contract from a seed and a model; never observed."),
    HrMetric("hr.headcount", "exact", "employees hired at or before t and not exited by t",
             _EMPLOYED, unit="employees"),
    HrMetric("hr.headcount_growth_rate", "exact",
             "(headcount(end) - headcount(start)) / headcount(start)", _EMPLOYED,
             note="Undefined (no value) when headcount(start) is 0."),
    HrMetric("hr.involuntary_turnover_rate", "exact",
             "involuntary exits in window / time-weighted mean headcount in window",
             (*_EMPLOYED, "workforce_separation.kind"),
             note="Undefined (no value) when the mean headcount is 0."),
    HrMetric("hr.offer_acceptance_rate", "exact",
             "offers accepted / offers resolved (accepted, declined or expired) in window",
             ("workforce_offer accept|decline|expire.occurred_at",),
             note="Offers still outstanding at the window end are censored, not counted."),
    HrMetric("hr.retention_rate", "exact",
             "employees at start still employed at end / headcount(start)", _EMPLOYED,
             note="Undefined (no value) when headcount(start) is 0."),
    HrMetric("hr.revenue_per_employee", "missing", "revenue / mean headcount",
             unit="currency_per_employee",
             note="Revenue is not produced by this domain; it is cross-domain or exogenous "
                  "input (#710) and is never simulated here. sose.unit_economics (#741) "
                  "derives it from another domain's revenue and this headcount."),
    HrMetric("hr.time_to_fill", "exact", "requisition fill - requisition opening",
             ("workforce_job_requisition.created_at",
              "workforce_job_requisition fill.occurred_at"), unit="days"),
    HrMetric("hr.time_to_hire", "exact", "application hire - application arrival",
             ("workforce_application.created_at", "workforce_application hire.occurred_at"),
             unit="days"),
    HrMetric("hr.voluntary_turnover_rate", "exact",
             "voluntary exits in window / time-weighted mean headcount in window",
             (*_EMPLOYED, "workforce_separation.kind"),
             note="Undefined (no value) when the mean headcount is 0."),
)
METRICS_BY_ID = {metric.metric_id: metric for metric in HR_METRICS}


@dataclass(frozen=True, slots=True)
class HrMetricValue:
    metric: HrMetric
    value: float | None
    numerator: float | None = None
    denominator: float | None = None
    censored: int = 0


def _exit_at(employee: Record) -> datetime | None:
    return employee.first("separate")


def _employed_at(employee: Record, moment: datetime) -> bool:
    exit_at = _exit_at(employee)
    return employee.created_at <= moment and (exit_at is None or exit_at > moment)


def headcount(history: WorkforceHistory, moment: datetime) -> int:
    return sum(_employed_at(employee, moment) for employee in history.of(EMPLOYEE))


def _ratio(numerator: float, denominator: float) -> float | None:
    return None if denominator == 0 else numerator / denominator


def _overlap(start: datetime, end: datetime | None, lo: datetime, hi: datetime) -> timedelta:
    end = hi if end is None else min(end, hi)
    return max(end - max(start, lo), timedelta(0))


def _employed_time(history: WorkforceHistory, start: datetime, end: datetime) -> timedelta:
    return sum((_overlap(e.created_at, _exit_at(e), start, end)
                for e in history.of(EMPLOYEE)), timedelta(0))


def mean_headcount(history: WorkforceHistory, start: datetime, end: datetime) -> float:
    """Employed time over the window length; the point headcount for an empty window."""
    if end == start:
        return float(headcount(history, start))
    return _employed_time(history, start, end) / (end - start)


def _absenteeism(history: WorkforceHistory, start: datetime, end: datetime):
    employed = _employed_time(history, start, end)
    absent = sum((_overlap(a.created_at, a.first("close"), start, end)
                  for a in history.of(ABSENCE) if not a.attributes["planned"]), timedelta(0))
    return absent / _DAY, employed / _DAY


def _turnover(history: WorkforceHistory, start: datetime, end: datetime, kind: str):
    employees = {employee.entity_id: employee for employee in history.of(EMPLOYEE)}
    exits = 0
    for separation in history.of(SEPARATION):
        exit_at = _exit_at(employees[separation.attributes["employee_id"]])
        exits += (separation.attributes["kind"] == kind and exit_at is not None
                  and start < exit_at <= end)
    return exits, mean_headcount(history, start, end)


def _offers(history: WorkforceHistory, start: datetime, end: datetime):
    resolved = accepted = censored = 0
    for offer in history.of(OFFER):
        if offer.state == "extended" or not offer.transitions:
            censored += offer.created_at <= end
            continue
        resolved_at = offer.transitions[-1].occurred_at
        if start <= resolved_at <= end:
            resolved += 1
            accepted += offer.state == "accepted"
    return accepted, resolved, censored


def _durations(records, trigger: str, start: datetime, end: datetime):
    """Days from creation to ``trigger``; records still open are censored, not values."""
    values, censored = [], 0
    for record in records:
        done = record.first(trigger)
        if done is None:
            censored += record.state in OPEN_STATES
        elif start <= done <= end:
            values.append((done - record.created_at) / _DAY)
    return values, censored


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _rate(metric_id, numerator, denominator, censored=0) -> HrMetricValue:
    return HrMetricValue(METRICS_BY_ID[metric_id], _ratio(numerator, denominator),
                         numerator, denominator, censored)


def _staffing(history: WorkforceHistory, start: datetime, end: datetime):
    at_start, at_end = headcount(history, start), headcount(history, end)
    retained = sum(_employed_at(e, start) and _employed_at(e, end)
                   for e in history.of(EMPLOYEE))
    return (
        HrMetricValue(METRICS_BY_ID["hr.headcount"], float(at_end)),
        _rate("hr.headcount_growth_rate", at_end - at_start, at_start),
        _rate("hr.retention_rate", retained, at_start),
        _rate("hr.voluntary_turnover_rate", *_turnover(history, start, end, "voluntary")),
        _rate("hr.involuntary_turnover_rate", *_turnover(history, start, end, "involuntary")),
        _rate("hr.absenteeism_rate", *_absenteeism(history, start, end)),
    )


def _recruiting(history: WorkforceHistory, start: datetime, end: datetime):
    fill, fill_censored = _durations(history.of(REQUISITION), "fill", start, end)
    hire, hire_censored = _durations(history.of(APPLICATION), "hire", start, end)
    accepted, resolved, open_offers = _offers(history, start, end)
    return (
        _rate("hr.offer_acceptance_rate", accepted, resolved, open_offers),
        HrMetricValue(METRICS_BY_ID["hr.time_to_fill"], _mean(fill), censored=fill_censored),
        HrMetricValue(METRICS_BY_ID["hr.time_to_hire"], _mean(hire), censored=hire_censored),
    )


def derive_hr_metrics(
    persistence: Persistence, *, start: datetime, end: datetime, owner_id: str | None = None,
) -> dict[str, HrMetricValue]:
    """Every ``hr.*`` metric over ``[start, end]``; a missing one has no value.

    ``censored`` counts the records still open when observed, without their end
    timestamp: requisitions not yet filled, applications still in the pipeline and
    offers still outstanding. Closed records without the end timestamp (a rejected
    application, a cancelled requisition) are outside the population.
    """
    if end < start:
        raise ValueError("the window end precedes its start")
    history = load_history(persistence, owner_id=owner_id)
    values = (*_staffing(history, start, end), *_recruiting(history, start, end))
    derived = {value.metric.metric_id: value for value in values}
    for metric in HR_METRICS:
        derived.setdefault(metric.metric_id, HrMetricValue(metric, None))
    return dict(sorted(derived.items()))
