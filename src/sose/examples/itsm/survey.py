"""Synthetic CSAT and customer effort (CES) of ITSM workload incidents (#746, ADR-0014).

Binds the behavioral response contract (``sose.survey``) to the persisted
experience of ``itsm_workload_incident`` cases (``experience``):

- **Population.** Incidents arrived in the window and closed by its end
  (trigger ``incident.closed``) whose case declares a ``customer`` identity. The
  customer is the respondent, surveyed once per incident (wave 0). Incidents
  still open are not yet eligible (``open``); closed incidents without a
  customer identity are outside the population (``without_customer``). A run
  whose spec does not declare ``customer`` has an empty population.
- **Signals.** Only experience facts the domain persists (``SIGNALS``). An
  eligible incident missing a declared signal gets no record and is counted as
  ``unavailable``; then the metric is not exact and is ``None`` (no imputation).
- **Models.** Versioned, ASSUMED model documents in ``survey_models/``:
  ``itsm-workload-csat`` (1-5) and ``itsm-workload-ces`` (1-7).
- **Determinism.** ``root_seed`` is the workload seed stored with the job; draws
  are keyed by logical identity, so restart and replay give the same records.

Responses are a **projection**: computed from the store on demand and never
written to it, so the incident's authoritative state, canonical mode and runs
that do not ask for a survey are unchanged. Every record is labeled synthetic
with assumed parameters; no score here is empirical sentiment. First-contact
resolution stays the contact-defined metric of ``contact_metrics`` (#709) and is
not derived from, nor used as, a survey score.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib.resources import files

from sose.examples.itsm.experience import IncidentExperience, incident_experiences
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
from sose.workload.observation import WorkloadObservation, observe_job

CSAT_MODEL = "itsm-workload-csat-v1.model.json"
CES_MODEL = "itsm-workload-ces-v1.model.json"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_HOUR = timedelta(hours=1)


def _hours(start: datetime, end: datetime | None) -> float | None:
    return None if end is None else (end - start) / _HOUR


def _repeat_contacts(experience: IncidentExperience) -> float | None:
    return None if experience.contacts is None else float(experience.contacts - 1)


def _flag(value: bool | None) -> float | None:
    return None if value is None else float(value)


# Signal name -> its value from the persisted experience; ``None`` = not persisted.
SIGNALS: dict[str, Callable[[IncidentExperience], float | None]] = {
    "resolution_hours": lambda e: _hours(e.arrived_at, e.resolved_at),
    "escalated": lambda e: float(e.escalated),
    "reopened": lambda e: float(e.reopened),
    "sla_breached": lambda e: _flag(e.sla_breached),
    "repeat_contacts": _repeat_contacts,
}


def load_model(name: str) -> BehavioralResponseModel:
    """One of the packaged model documents, validated by the contract."""
    return parse_model(files(__package__).joinpath("survey_models", name).read_text(encoding="utf-8"))


def signals_for(model: BehavioralResponseModel, experience: IncidentExperience) -> dict[str, float] | None:
    """Exactly the model's declared signals, or ``None`` if one is not persisted."""
    unknown = sorted({s.name for s in model.signals} - SIGNALS.keys())
    if unknown:
        raise SurveyContractError(f"the ITSM workload does not persist signals {unknown}")
    values = {signal.name: SIGNALS[signal.name](experience) for signal in model.signals}
    if any(value is None for value in values.values()):
        return None
    return {name: float(value) for name, value in values.items() if value is not None}


@dataclass(frozen=True, slots=True)
class SurveyCoverage:
    """Who could answer and who did; ``response_rate`` is over the records drawn."""

    incidents: int = 0
    open: int = 0
    without_customer: int = 0
    eligible: int = 0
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
class SurveyResult:
    """One instrument's synthetic responses and metric over one run.

    ``metric`` is the instrument's headline (CSAT: share of 4 and 5; CES: mean),
    over respondents only, and ``None`` when nobody responded or the coverage is
    not exact. ``evidence`` and ``parameter_status`` are fixed: synthetic, assumed.
    """

    model_id: str
    model_version: str
    parameters_hash: str
    root_seed: int
    responses: tuple[SurveyResponse, ...]
    coverage: SurveyCoverage
    summary: SurveySummary | None
    evidence: str = "synthetic"
    parameter_status: str = "assumed"

    @property
    def metric(self) -> float | None:
        return self.summary.metric if self.summary is not None and self.coverage.exact else None


def _observed_at_us(at: datetime) -> int:
    return (at - _EPOCH) // timedelta(microseconds=1)


def _draw(model, root_seed: int, experience: IncidentExperience, signals) -> SurveyResponse:
    population = model.instrument.population
    subject = Subject(respondent_id=experience.customer_id, domain=population.domain,
                      entity_type=population.entity_type, case_id=experience.incident_id, wave=0)
    return respond(model, root_seed=root_seed, subject=subject, signals=signals,
                   observed_at_us=_observed_at_us(experience.closed_at))


def survey(model: BehavioralResponseModel, experiences, *, root_seed: int) -> SurveyResult:
    """Draw one record per eligible incident with every declared signal persisted."""
    counts = dict.fromkeys(("open", "without_customer", "unavailable"), 0)
    responses = []
    for experience in experiences:
        if not experience.closed:
            counts["open"] += 1
        elif not experience.has_customer:
            counts["without_customer"] += 1
        elif (signals := signals_for(model, experience)) is None:
            counts["unavailable"] += 1
        else:
            responses.append(_draw(model, root_seed, experience, signals))
    responded = sum(1 for response in responses if response.score is not None)
    coverage = SurveyCoverage(
        incidents=len(experiences), eligible=len(responses) + counts["unavailable"],
        responded=responded, non_response=len(responses) - responded, **counts,
    )
    return SurveyResult(
        model_id=model.model_id, model_version=model.model_version,
        parameters_hash=model.parameters_hash, root_seed=root_seed, responses=tuple(responses),
        coverage=coverage, summary=summarize(responses) if responses else None,
    )


@dataclass(frozen=True, slots=True)
class ITSMSurveyMetrics:
    window_start: datetime
    window_end: datetime
    csat: SurveyResult
    ces: SurveyResult

    @property
    def csat_top_two_box(self) -> float | None:
        return self.csat.metric

    @property
    def ces_mean(self) -> float | None:
        return self.ces.metric


def survey_metrics(observation: WorkloadObservation, persistence, *, sla_delay: timedelta,
                   csat_model: BehavioralResponseModel | None = None,
                   ces_model: BehavioralResponseModel | None = None) -> ITSMSurveyMetrics:
    """CSAT and CES of one observed run, seeded by the run's stored workload seed."""
    if observation.spec.seed is None:
        raise SurveyContractError("the workload seed is not resolved; survey draws need it")
    experiences = incident_experiences(observation, persistence, sla_delay=sla_delay)
    seed = observation.spec.seed
    return ITSMSurveyMetrics(
        window_start=observation.start_at, window_end=observation.observed_until,
        csat=survey(csat_model or load_model(CSAT_MODEL), experiences, root_seed=seed),
        ces=survey(ces_model or load_model(CES_MODEL), experiences, root_seed=seed),
    )


def job_survey_metrics(job, **models) -> ITSMSurveyMetrics:
    """Survey metrics of an ITSM workload job at its last completed tick (SLA from its config)."""
    observation = observe_job(job)
    config = job.definition.config_model.model_validate_json(job.state().config_json)
    return survey_metrics(observation, job.domain_persistence, sla_delay=config.sla_delay, **models)
