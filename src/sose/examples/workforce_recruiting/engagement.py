"""Synthetic employee engagement from workforce experience (#748, ADR-0014).

Binds the behavioral response contract (``sose.survey``) to the employee
experience timeline of the workforce domain (``observability.employee_experience``):

- **Respondent.** The employee (``workforce_employee``), never a requisition,
  an application or an offer. The employee is also the case.
- **Population.** Every employee employed at some instant of the window: hired
  by its end and not exited by its start (``exited_before_window``). Each is
  surveyed once (wave 0) at the *survey instant*, the earlier of the window end
  and the exit. Leavers therefore stay in the population, surveyed at exit; they
  are counted in ``coverage.leavers``. An employee who has not completed
  onboarding by the survey instant is outside it (``onboarding``).
- **Signals.** Only experience events the domain models (``SIGNALS``), read up to
  the survey instant: onboarding time, unplanned absence time, role changes and
  whether an absence is open. Hire, notice, exit, tenure and the lifecycle state
  are never score signals: they are retention facts, not engagement.
- **Not derivable.** A model that declares a signal the domain does not model
  (development, allocation, workload, pay, ...) gives no draw and a result with
  ``derivable = False`` naming the missing signals; its metric is ``None``.
- **Determinism.** ``root_seed`` is the job's ``random_seed``; draws are keyed by
  logical identity, so restart and replay give the same records.

Responses are a **projection**: computed on demand, never written to the store,
labelled synthetic with assumed parameters. Non-response is never imputed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib.resources import files

from sose.persistence.base import Persistence
from sose.survey import (
    BehavioralResponseModel,
    Subject,
    SurveyContractError,
    SurveyResponse,
    SurveySummary,
    parse_model,
    respond,
    summarize,
)

from .employment import PLANNED_ABSENCE_KINDS
from .entities import EMPLOYEE
from .history import load_history
from .observability import ExperienceEvent, employee_experience

ENGAGEMENT_MODEL = "workforce-employee-engagement-v1.model.json"
EXCLUSION_REASONS = ("onboarding", "exited_before_window")
_DAY = timedelta(days=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class EmployeeTimeline:
    """One employee's experience events (``employee_experience``), hire first."""

    employee_id: str
    events: tuple[ExperienceEvent, ...]

    def first(self, event: str) -> datetime | None:
        return next((e.occurred_at for e in self.events if e.event == event), None)

    @property
    def hired_at(self) -> datetime:
        return self.events[0].occurred_at


@dataclass(frozen=True, slots=True)
class Experience:
    """The experience of one eligible employee up to their survey instant."""

    timeline: EmployeeTimeline
    surveyed_at: datetime
    left: bool

    def until(self) -> tuple[ExperienceEvent, ...]:
        return tuple(e for e in self.timeline.events if e.occurred_at <= self.surveyed_at)


def _onboarding_days(experience: Experience) -> float | None:
    onboarded = experience.timeline.first("complete_onboarding")
    return None if onboarded is None else (onboarded - experience.timeline.hired_at) / _DAY


def _unplanned(spell: tuple[datetime, bool], until: datetime) -> timedelta:
    started, unplanned = spell
    return until - started if unplanned else timedelta(0)


def _absence(experience: Experience) -> tuple[float | None, float]:
    """Unplanned days on leave and whether a spell is open, at the survey instant.

    A spell whose kind is not recorded makes the unplanned time unknown.
    """
    unplanned, known, opened = timedelta(0), True, None
    for event in experience.until():
        if event.event == "start_absence":
            known = known and event.detail is not None
            opened = (event.occurred_at, event.detail not in PLANNED_ABSENCE_KINDS)
        elif event.event == "end_absence" and opened is not None:
            unplanned += _unplanned(opened, event.occurred_at)
            opened = None
    if opened is not None:
        unplanned += _unplanned(opened, experience.surveyed_at)
    return (unplanned / _DAY if known else None), float(opened is not None)


# Signal name -> its value from the modelled experience; ``None`` = not known for this employee.
SIGNALS: dict[str, Callable[[Experience], float | None]] = {
    "onboarding_days": _onboarding_days,
    "unplanned_absence_days": lambda experience: _absence(experience)[0],
    "role_changes": lambda experience: float(
        sum(e.event == "change_role" for e in experience.until())),
    "on_leave": lambda experience: _absence(experience)[1],
}
SIGNAL_EVENTS: dict[str, tuple[str, ...]] = {
    "onboarding_days": ("hire", "complete_onboarding"),
    "unplanned_absence_days": ("start_absence", "end_absence"),
    "role_changes": ("change_role",),
    "on_leave": ("start_absence", "end_absence"),
}
"""The modelled experience events (``EXPERIENCE_EVENTS``) each signal reads.
``resign``, ``dismiss`` and ``separate`` are read by none: they only set the survey instant."""
NOT_MODELLED = ("development", "allocation", "workload", "pay", "manager", "performance")
"""Experience dimensions the domain does not model (#734 §7.3); never proxied."""


def load_model(name: str = ENGAGEMENT_MODEL) -> BehavioralResponseModel:
    """A packaged engagement model document, validated by the contract."""
    text = files(__package__).joinpath("engagement_models", name).read_text(encoding="utf-8")
    return parse_model(text)


def missing_signals(model: BehavioralResponseModel) -> tuple[str, ...]:
    """Declared signals the workforce domain does not model (empty when derivable)."""
    return tuple(sorted({signal.name for signal in model.signals} - SIGNALS.keys()))


def signals_for(model: BehavioralResponseModel, experience: Experience) -> dict[str, float] | None:
    """Exactly the model's declared signals, or ``None`` if one is unknown for this employee."""
    if missing_signals(model):
        raise SurveyContractError(
            f"the workforce domain does not model signals {list(missing_signals(model))}")
    values = {signal.name: SIGNALS[signal.name](experience) for signal in model.signals}
    if any(value is None for value in values.values()):
        return None
    return {name: float(value) for name, value in values.items() if value is not None}


def classify(timeline: EmployeeTimeline, *, start: datetime, end: datetime) -> Experience | str:
    """The employee's experience at their survey instant, or why they are outside the population."""
    exit_at = timeline.first("separate")
    if exit_at is not None and exit_at <= start:
        return "exited_before_window"
    surveyed_at = end if exit_at is None else min(exit_at, end)
    left = exit_at is not None and exit_at <= end
    onboarded = timeline.first("complete_onboarding")
    if onboarded is None or onboarded > surveyed_at:
        return "onboarding"
    return Experience(timeline=timeline, surveyed_at=surveyed_at, left=left)


@dataclass(frozen=True, slots=True)
class EngagementCoverage:
    """Who could answer and who did. ``units`` = employees hired by the window end
    = ``sum(excluded) + eligible``; ``leavers`` are eligible employees surveyed at exit."""

    units: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
    eligible: int = 0
    leavers: int = 0
    unavailable: int = 0
    responded: int = 0
    non_response: int = 0

    @property
    def exact(self) -> bool:
        return self.unavailable == 0

    @property
    def response_rate(self) -> float | None:
        drawn = self.responded + self.non_response
        return self.responded / drawn if drawn else None


@dataclass(frozen=True, slots=True)
class EngagementResult:
    """Synthetic engagement responses and their mean (1..5) over respondents only.

    ``metric`` is ``None`` when the model is not derivable from the domain, when
    nobody responded, or when the coverage is not exact.
    """

    model_id: str
    model_version: str
    parameters_hash: str
    root_seed: int
    window_start: datetime
    window_end: datetime
    responses: tuple[SurveyResponse, ...]
    coverage: EngagementCoverage
    summary: SurveySummary | None
    missing_signals: tuple[str, ...] = ()
    evidence: str = "synthetic"
    parameter_status: str = "assumed"

    @property
    def derivable(self) -> bool:
        return not self.missing_signals

    @property
    def metric(self) -> float | None:
        if not self.derivable or self.summary is None or not self.coverage.exact:
            return None
        return self.summary.metric


def _observed_at_us(at: datetime) -> int:
    return (at - _EPOCH) // timedelta(microseconds=1)


def _draw(model: BehavioralResponseModel, root_seed: int, experience: Experience,
          signals: dict[str, float]) -> SurveyResponse:
    population = model.instrument.population
    employee = experience.timeline.employee_id
    subject = Subject(respondent_id=employee, domain=population.domain,
                      entity_type=population.entity_type, case_id=employee, wave=0)
    return respond(model, root_seed=root_seed, subject=subject, signals=signals,
                   observed_at_us=_observed_at_us(experience.surveyed_at))


def _partition(timelines, start: datetime, end: datetime):
    """Employees hired by ``end``: the eligible experiences and the exclusions by reason."""
    excluded, eligible, units = dict.fromkeys(EXCLUSION_REASONS, 0), [], 0
    for timeline in timelines:
        if timeline.hired_at > end:
            continue
        units += 1
        found = classify(timeline, start=start, end=end)
        if isinstance(found, str):
            excluded[found] += 1
        else:
            eligible.append(found)
    return units, excluded, eligible


def _responses(model, root_seed: int, eligible, *, derivable: bool):
    """One record per eligible employee whose signals are known; the rest are unavailable."""
    responses, unavailable = [], 0
    for experience in eligible:
        signals = signals_for(model, experience) if derivable else None
        if signals is None:
            unavailable += 1
        else:
            responses.append(_draw(model, root_seed, experience, signals))
    return responses, unavailable


def engagement(model: BehavioralResponseModel, timelines: Iterable[EmployeeTimeline], *,
               start: datetime, end: datetime, root_seed: int) -> EngagementResult:
    """One record per eligible employee; nothing is drawn if the model is not derivable."""
    if end < start:
        raise SurveyContractError("the window end precedes its start")
    if root_seed < 0:
        raise SurveyContractError("survey draws need a non-negative run seed")
    missing = missing_signals(model)
    units, excluded, eligible = _partition(timelines, start, end)
    responses, unavailable = _responses(model, root_seed, eligible, derivable=not missing)
    responded = sum(response.score is not None for response in responses)
    coverage = EngagementCoverage(
        units=units, excluded=excluded, eligible=len(eligible),
        leavers=sum(e.left for e in eligible), unavailable=unavailable,
        responded=responded, non_response=len(responses) - responded)
    return EngagementResult(
        model_id=model.model_id, model_version=model.model_version,
        parameters_hash=model.parameters_hash, root_seed=root_seed, window_start=start,
        window_end=end, responses=tuple(responses), coverage=coverage,
        summary=summarize(responses) if responses else None, missing_signals=missing)


def employee_timelines(persistence: Persistence, *, owner_id: str | None = None,
                       ) -> tuple[EmployeeTimeline, ...]:
    """Every persisted employee's experience timeline, in hire order."""
    employees = load_history(persistence, owner_id=owner_id).of(EMPLOYEE)
    return tuple(
        EmployeeTimeline(e.entity_id, employee_experience(persistence, e.entity_id,
                                                          owner_id=owner_id))
        for e in employees)


def engagement_metrics(persistence: Persistence, *, start: datetime, end: datetime,
                       root_seed: int, model: BehavioralResponseModel | None = None,
                       owner_id: str | None = None) -> EngagementResult:
    """Synthetic engagement of the store's employees over ``[start, end]``."""
    return engagement(model or load_model(), employee_timelines(persistence, owner_id=owner_id),
                      start=start, end=end, root_seed=root_seed)


def job_engagement_metrics(job, *, model: BehavioralResponseModel | None = None,
                           ) -> EngagementResult:
    """Engagement of a workforce job over ``[start_at, logical_time]``, seeded by its ``random_seed``."""
    state = job.state()
    if state is None:
        raise SurveyContractError(f"job {job.job_id} is not initialized")
    config = job.definition.config_model.model_validate_json(state.config_json)
    return engagement_metrics(job.domain_persistence, start=config.start_at,
                              end=state.logical_time, root_seed=config.random_seed, model=model,
                              owner_id=job.job_id)

