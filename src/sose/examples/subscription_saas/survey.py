"""Synthetic CSAT and NPS of Subscription SaaS customer accounts (#747, ADR-0014).

Binds the behavioral response contract (``sose.survey``) to the persisted
lifecycle experience of ``saas_subscription`` (``experience``):

- **Respondent.** The customer account a subscription declares (``customer_id``),
  never the subscription itself and never a person: the domain persists no
  individual. A subscription without an account identity has no respondent
  (``without_customer``).
- **CSAT** (1-5, transactional): one record per plan change applied and
  provisioned by the window end (``plan_change.provisioned``). Changes still
  scheduled or applied but not provisioned are ``pending``; changes cancelled
  before applying were never delivered (``cancelled``).
- **NPS** (0-10, relationship): one record per customer account with a
  subscription not ended by the window end, asked at the window end. Several
  subscriptions of one account give one record (``merged``); accounts whose
  subscriptions all ended are ``churned``. Cancellation is not a signal.
- **Signals.** Only experience facts the domain persists (``CSAT_SIGNALS``,
  ``NPS_SIGNALS``). A declared signal that is unknown for a unit gives no record
  and counts as ``unavailable``; the metric is then ``None`` (no imputation).
- **Determinism.** ``root_seed`` is the job's ``random_seed``, stored in its
  config; draws are keyed by logical identity, so restart and replay give the
  same records.

Responses are a **projection**: computed on demand and never written to the
store. Every record is labeled synthetic with assumed parameters. Health is not
here: it is a derived composite (``health``), never a survey draw.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib.resources import files

from sose.examples.subscription_saas.experience import (
    ENDED,
    PlanChangeExperience,
    SubscriptionExperience,
    subscription_experiences,
)
from sose.examples.subscription_saas.health import (
    HealthModel,
    HealthResult,
    health,
    load_health_model,
)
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

CSAT_MODEL = "saas-plan-change-csat-v1.model.json"
NPS_MODEL = "saas-relationship-nps-v1.model.json"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class AccountExperience:
    """One customer account's current (not ended) subscriptions; the first is the case."""

    customer_id: str
    subscriptions: tuple[SubscriptionExperience, ...]
    observed_until: datetime

    @property
    def case_id(self) -> str:
        return self.subscriptions[0].subscription_id


def _worst_provisioning(account: AccountExperience) -> float | None:
    changes = [c for s in account.subscriptions for c in s.plan_changes if c.applied_at is not None]
    hours = [change.provisioning_hours for change in changes]
    known = [value for value in hours if value is not None]
    return None if len(known) < len(hours) else max(known, default=0.0)


# Signal name -> its value from the persisted experience; ``None`` = not known for this unit.
CSAT_SIGNALS: dict[str, Callable[[PlanChangeExperience], float | None]] = {
    "provisioning_hours": lambda change: change.provisioning_hours,
}
NPS_SIGNALS: dict[str, Callable[[AccountExperience], float | None]] = {
    "provisioning_hours": _worst_provisioning,
    "tenure_days": lambda account: max(s.tenure_days for s in account.subscriptions),
}


def load_model(name: str) -> BehavioralResponseModel:
    """One of the packaged model documents, validated by the contract."""
    return parse_model(files(__package__).joinpath("survey_models", name).read_text(encoding="utf-8"))


def signals_for(model: BehavioralResponseModel, table: Mapping[str, Callable], unit) -> dict[str, float] | None:
    """Exactly the model's declared signals, or ``None`` if one is not known for ``unit``."""
    unknown = sorted({s.name for s in model.signals} - table.keys())
    if unknown:
        raise SurveyContractError(f"the Subscription SaaS domain does not persist signals {unknown}")
    values = {signal.name: table[signal.name](unit) for signal in model.signals}
    if any(value is None for value in values.values()):
        return None
    return {name: float(value) for name, value in values.items() if value is not None}


@dataclass(frozen=True, slots=True)
class SurveyCoverage:
    """Who could answer and who did. ``excluded`` counts units outside the population
    by reason; ``response_rate`` is over the records drawn."""

    units: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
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
    """One instrument's synthetic responses and headline metric over one observation.

    ``metric`` (CSAT: share of 4 and 5; NPS: % 9-10 minus % 0-6) is over respondents
    only and ``None`` when nobody responded or the coverage is not exact.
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


def _draw(model, root_seed: int, eligible, excluded: dict[str, int], units: int) -> SurveyResult:
    """``eligible``: ``(respondent, case_id, observed_at, unit)``; one record each, unless unavailable."""
    population, responses, unavailable = model.instrument.population, [], 0
    for respondent, case_id, at, unit in eligible:
        signals = signals_for(model, model_table(model), unit)
        if signals is None:
            unavailable += 1
            continue
        subject = Subject(respondent_id=respondent, domain=population.domain,
                          entity_type=population.entity_type, case_id=case_id, wave=0)
        responses.append(respond(model, root_seed=root_seed, subject=subject, signals=signals,
                                 observed_at_us=_observed_at_us(at)))
    responded = sum(1 for response in responses if response.score is not None)
    coverage = SurveyCoverage(units=units, excluded=excluded, eligible=len(eligible),
                              unavailable=unavailable, responded=responded,
                              non_response=len(responses) - responded)
    return SurveyResult(model_id=model.model_id, model_version=model.model_version,
                        parameters_hash=model.parameters_hash, root_seed=root_seed,
                        responses=tuple(responses), coverage=coverage,
                        summary=summarize(responses) if responses else None)


def model_table(model: BehavioralResponseModel) -> Mapping[str, Callable]:
    """The signal table of the model's population entity type."""
    entity_type = model.instrument.population.entity_type
    if entity_type == "saas_change_request":
        return CSAT_SIGNALS
    if entity_type == "saas_subscription":
        return NPS_SIGNALS
    raise SurveyContractError(f"no Subscription SaaS survey population over {entity_type!r}")


def _change_status(change: PlanChangeExperience) -> str | None:
    """Why a change is outside the CSAT population, or ``None`` if it is in."""
    if change.cancelled_at is not None:
        return "cancelled"
    return None if change.provisioned else "pending"


def csat(model: BehavioralResponseModel, experiences, *, root_seed: int) -> SurveyResult:
    """One record per provisioned plan change of a subscription with a customer account."""
    excluded, eligible, units = dict.fromkeys(("pending", "cancelled", "without_customer"), 0), [], 0
    for subscription in experiences:
        for change in subscription.plan_changes:
            units += 1
            reason = _change_status(change) or (None if subscription.customer_id else "without_customer")
            if reason is not None:
                excluded[reason] += 1
            else:
                eligible.append((subscription.customer_id, change.change_id, change.provisioned_at, change))
    return _draw(model, root_seed, eligible, excluded, units)


def accounts(experiences) -> tuple[tuple[AccountExperience, ...], dict[str, int]]:
    """Customer accounts with a current subscription, and subscriptions outside the NPS population."""
    excluded: dict[str, int] = dict.fromkeys(("without_customer", "churned", "merged"), 0)
    current: dict[str, list[SubscriptionExperience]] = {}
    for subscription in experiences:
        if subscription.customer_id is None:
            excluded["without_customer"] += 1
        elif subscription.state == ENDED:
            excluded["churned"] += 1
        else:
            current.setdefault(subscription.customer_id, []).append(subscription)
    excluded["merged"] = sum(len(subs) - 1 for subs in current.values())
    found = tuple(AccountExperience(customer_id=customer, subscriptions=tuple(subs),
                                    observed_until=subs[0].observed_until)
                  for customer, subs in sorted(current.items(), key=lambda item: item[1][0].term_start_at))
    return found, excluded


def nps(model: BehavioralResponseModel, experiences, *, root_seed: int) -> SurveyResult:
    """One record per customer account with a current subscription, at the window end."""
    found, excluded = accounts(experiences)
    eligible = [(a.customer_id, a.case_id, a.observed_until, a) for a in found]
    return _draw(model, root_seed, eligible, excluded, len(experiences))


@dataclass(frozen=True, slots=True)
class SaaSExperienceMetrics:
    window_start: datetime
    window_end: datetime
    csat: SurveyResult
    nps: SurveyResult
    health: HealthResult

    @property
    def csat_top_two_box(self) -> float | None:
        return self.csat.metric

    @property
    def nps_score(self) -> float | None:
        return self.nps.metric


def experience_metrics(persistence, *, start_at: datetime, observed_until: datetime, root_seed: int,
                       csat_model: BehavioralResponseModel | None = None,
                       nps_model: BehavioralResponseModel | None = None,
                       health_model: HealthModel | None = None) -> SaaSExperienceMetrics:
    """CSAT, NPS and lifecycle health of the store as of ``observed_until``."""
    if root_seed < 0:
        raise SurveyContractError("survey draws need a non-negative run seed")
    experiences = subscription_experiences(persistence, observed_until=observed_until)
    return SaaSExperienceMetrics(
        window_start=start_at, window_end=observed_until,
        csat=csat(csat_model or load_model(CSAT_MODEL), experiences, root_seed=root_seed),
        nps=nps(nps_model or load_model(NPS_MODEL), experiences, root_seed=root_seed),
        health=health(health_model or load_health_model(), experiences),
    )


def job_experience_metrics(job, **models) -> SaaSExperienceMetrics:
    """Metrics of a Subscription SaaS job at its last completed tick, seeded by its ``random_seed``."""
    state = job.state()
    if state is None:
        raise SurveyContractError(f"job {job.job_id} is not initialized")
    config = job.definition.config_model.model_validate_json(state.config_json)
    return experience_metrics(job.domain_persistence, start_at=config.start_at,
                              observed_until=state.logical_time, root_seed=config.random_seed, **models)
