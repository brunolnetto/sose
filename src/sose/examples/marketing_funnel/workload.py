"""Workload mode of the Marketing funnel domain (#733, ADR-0012): a population of visitors.

Each workload case is one visitor, of its own entity type and chart, so the
canonical ``marketing_visitor`` chart and the canonical bytes stay unchanged. A case:

- arrives (``pending -> anonymous``) at its configured arrival time, brought by
  its ``source`` attribute (a campaign key, or ``direct``);
- at the next planning boundary starts its first session (day 0);
- before each session takes the ``conversion`` decision: ``convert_lead`` (a
  lead form in the middle of the session), ``convert_signup`` (a product signup
  there) or ``leave``;
- at the start of each later day ``n`` while still anonymous takes the
  ``engagement`` decision: ``return_visit`` (one direct session that day),
  ``stay_away`` or ``abandon`` (it never comes back: a latent state no metric reads);
- once identified as a lead, takes the ``email_response`` decision for each
  nurture email (``ignore_email``, ``open_email``, ``click_email``,
  ``unsubscribe_email`` or ``bounce_email``) and, once an MQL is due for
  review, the ``sales_review`` decision (``accept_lead`` or ``reject_lead``).

Session start times are seeded draws keyed by the case and day (ADR-0012 §3),
never by tick or worker. Decisions are keyed by their visit (the day, the email
ordinal, or 0 for the review), so a retried tick replays them; each decision
command is consumed at most once. The weights below are assumed model
parameters (EvidenceClass ``assumed``).
"""

from __future__ import annotations

from datetime import timedelta

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.entity_reads import entity_reads_of
from sose.workload.arrivals import draw
from sose.workload.decisions import DecisionPoint, decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadSupport

from .foundation import DAY, DIRECT, LEAD, day_index, dispatch, lead_id, seed_campaigns
from .journey import SessionPlan, first_day, recorded_conversion, sync_campaigns
from .progress import advance

CASE_TYPE = "marketing_funnel_workload_visitor"

WEIGHTS = {
    "return_visit": 0.3, "stay_away": 0.5, "abandon": 0.2,
    "convert_lead": 0.1, "convert_signup": 0.05, "leave": 0.85,
    "ignore_email": 0.55, "open_email": 0.22, "click_email": 0.12, "unsubscribe_email": 0.03,
    "bounce_email": 0.08,
    "accept_lead": 0.6, "reject_lead": 0.4,
}


@probabilistic_transitions(WEIGHTS, excluded_events={"arrive", "identify", "complete"})
class MarketingFunnelWorkloadVisitorChart(StateChart):
    pending = State(initial=True)
    anonymous = State()
    identified = State()
    abandoned = State(final=True)
    completed = State(final=True)

    arrive = pending.to(anonymous)
    identify = anonymous.to(identified)
    complete = identified.to(completed)
    return_visit = anonymous.to.itself()
    stay_away = anonymous.to.itself()
    abandon = anonymous.to(abandoned)
    convert_lead = anonymous.to.itself()
    convert_signup = anonymous.to.itself()
    leave = anonymous.to.itself()
    ignore_email = identified.to.itself()
    open_email = identified.to.itself()
    click_email = identified.to.itself()
    unsubscribe_email = identified.to.itself()
    bounce_email = identified.to.itself()
    accept_lead = identified.to.itself()
    reject_lead = identified.to.itself()


def _point(name: str, *events: str) -> DecisionPoint:
    return DecisionPoint(name, frozenset(events), always_enabled=True)


ENGAGEMENT = _point("engagement", "return_visit", "stay_away", "abandon")
CONVERSION = _point("conversion", "convert_lead", "convert_signup", "leave")
EMAIL_RESPONSE = _point("email_response", "ignore_email", "open_email", "click_email",
                        "unsubscribe_email", "bounce_email")
SALES_REVIEW = _point("sales_review", "accept_lead", "reject_lead")
POINTS = (ENGAGEMENT, CONVERSION, EMAIL_RESPONSE, SALES_REVIEW)
_CONVERSIONS = {"convert_lead": "lead", "convert_signup": "signup", "leave": None}


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes=dict(attributes))


def seed(persistence, config, *, owner_id: str) -> None:
    seed_campaigns(persistence, owner_id=owner_id, now=config.start_at, campaigns=config.campaigns)


def session_duration(case, config) -> timedelta:
    duration = timedelta(minutes=float(case.attributes.get("session_minutes", config.session_minutes)))
    if not timedelta(0) < duration < DAY:
        raise ValueError(f"session_minutes of case {case.id} must be > 0 and shorter than a day")
    return duration


def case_source(case, config) -> str:
    source = str(case.attributes.get("source", DIRECT))
    if source != DIRECT and source not in config.campaign_keys():
        raise ValueError(f"source of case {case.id} names an unknown campaign: {source!r}")
    return source


class SampledJourney:
    """One workload visitor's journey: every choice is a seeded decision."""

    def __init__(self, engine, config, case, run) -> None:
        self.engine, self.config, self.case, self.run = engine, config, case, run
        self.index = int(case.attributes["workload_index"])

    def _decide(self, point: DecisionPoint, visit: int) -> str:
        """Take one sampled decision; its command is consumed at most once per visit."""
        # Reload: an earlier step of this boundary may have identified the visitor.
        self.case = self.engine.persistence.entity(CASE_TYPE, self.case.id)
        chosen = decide(self.engine, self.case, point=point, spec=self.run.spec,
                        domain=self.run.domain, visit=visit)
        command = self.engine.context.commands.create(
            chosen.event, target=self.case, correlation_id=self.case.id,
            key=("sose.workload.decision", self.case.id, point.name, visit),
        )
        self.engine.dispatch(command, once=True)
        return chosen.event

    def _plan(self, day: int, start_at, source: str) -> SessionPlan:
        conversion = _CONVERSIONS[self._decide(CONVERSION, day)]
        return SessionPlan(day, start_at, session_duration(self.case, self.config), source, conversion)

    def first_session(self, now) -> SessionPlan:
        return self._plan(0, now, case_source(self.case, self.config))

    def later_session(self, day: int, now) -> SessionPlan | None:
        if self._decide(ENGAGEMENT, day) != "return_visit":
            return None
        duration = session_duration(self.case, self.config)
        u = draw(self.run.spec, domain=self.run.domain, index=self.index, mechanism=f"session_start:{day}")
        offset = timedelta(microseconds=int(u * ((DAY - duration) // timedelta(microseconds=1))))
        return self._plan(day, now + offset, DIRECT)

    def email_response(self, lead, ordinal: int) -> str:
        return self._decide(EMAIL_RESPONSE, ordinal).removesuffix("_email")

    def sales_decision(self, lead) -> str:
        return self._decide(SALES_REVIEW, 0).removesuffix("_lead")


def _cases(persistence, engine, run):
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else int(cursor.attributes["next_index"])
    for index in range(created):
        case = persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                              run.support, index))
        if case is not None and case.state in {"anonymous", "identified"}:
            yield case


def _funnel_over(persistence, engine, config, case) -> bool:
    """A signup, or a lead in a final state, owes no further decision."""
    persistence = entity_reads_of(persistence)
    today = day_index(config.start_at, engine.context.clock.now) - first_day(persistence, case.id)
    conversion = recorded_conversion(persistence, case.id, today)
    if conversion.attributes["kind"] == "signup":
        return True
    lead = persistence.entity(LEAD, lead_id(case.id))
    return lead is not None and lead.state in {"sql", "rejected", "recycled"}


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Campaigns first, then every arrived visitor in arrival order."""
    persistence = entity_reads_of(persistence)
    sync_campaigns(persistence, engine, config)
    for case in list(_cases(persistence, engine, run)):
        advance(persistence, engine, config, case, SampledJourney(engine, config, case, run))
        case = persistence.entity(CASE_TYPE, case.id)
        if case.state == "identified" and _funnel_over(persistence, engine, config, case):
            dispatch(engine, case, "complete", flow=case.id)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, MarketingFunnelWorkloadVisitorChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "session_minutes": frozenset({"uniform", "constant"}),
        "source": frozenset({"categorical", "constant"}),
    },
    seed=seed,
    decision_points={point.name: point for point in POINTS},
)
