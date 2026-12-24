"""Workload mode of the Product usage domain (#731, ADR-0012): a population of signups.

Each workload case is one user, of its own entity type and chart, so the
canonical ``product_user`` chart and the canonical bytes stay unchanged. A case:

- signs up (``pending -> active``) at its configured arrival time;
- at the next planning boundary gets its trial, onboarding and activation
  records and starts its first session (day 0), as in canonical mode;
- at the start of each later product day ``n`` takes the ``engagement``
  decision: ``return_visit`` (one session that day), ``stay_away`` or
  ``abandon`` (the user never comes back; a latent state no metric may read);
- before each session, while still on the trial or on the free tier, takes the
  ``purchase`` decision: ``buy`` (the trial's ``purchase`` happens at the end of
  that session) or ``defer_purchase``.

Feature choice and session start time are seeded draws keyed by the case, day
and use ordinal (ADR-0012 §3), never by tick or worker. Decisions are keyed by
the day (their visit), so a retried tick or a ``tick_step`` change replays them;
each decision command is consumed at most once.

The weights below are assumed model parameters (EvidenceClass ``assumed``).
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta
from itertools import accumulate

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.entity_reads import entity_reads_of
from sose.workload.arrivals import draw
from sose.workload.decisions import DecisionPoint, decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadSupport

from .foundation import DAY, day_index, seed_features
from .journey import (
    SessionPlan,
    can_purchase,
    enroll,
    ensure_first_session,
    first_day,
    plan_session,
)
from .progress import settle

CASE_TYPE = "product_usage_workload_user"


@probabilistic_transitions(
    {"return_visit": 0.4, "stay_away": 0.5, "abandon": 0.1, "buy": 0.05, "defer_purchase": 0.95},
    excluded_events={"sign_up"},
)
class ProductUsageWorkloadUserChart(StateChart):
    pending = State(initial=True)
    active = State()
    abandoned = State(final=True)

    sign_up = pending.to(active)
    return_visit = active.to.itself()
    stay_away = active.to.itself()
    abandon = active.to(abandoned)
    buy = active.to.itself()
    defer_purchase = active.to.itself()


ENGAGEMENT = DecisionPoint("engagement", frozenset({"return_visit", "stay_away", "abandon"}),
                           always_enabled=True)
PURCHASE = DecisionPoint("purchase", frozenset({"buy", "defer_purchase"}), always_enabled=True)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(
        Entity, key=key, entity_type=CASE_TYPE, state="pending",
        attributes={**attributes, "signed_up_at": arrived_at.isoformat()},
    )


def seed(persistence, config, *, owner_id: str) -> None:
    seed_features(persistence, owner_id=owner_id, now=config.start_at, features=config.features)


def _decide(engine, case, run, point: DecisionPoint, visit: int) -> str:
    """Take one sampled decision; its command is consumed at most once per visit."""
    chosen = decide(engine, case, point=point, spec=run.spec, domain=run.domain, visit=visit)
    command = engine.context.commands.create(
        chosen.event, target=case, correlation_id=case.id,
        key=("sose.workload.decision", case.id, point.name, visit),
    )
    engine.dispatch(command, once=True)
    return chosen.event


def _features(config, run, index: int, day: int) -> tuple[str, ...]:
    weighted = [feature for feature in config.features if feature.weight > 0]
    cumulative = list(accumulate(feature.weight for feature in weighted))
    chosen = []
    for ordinal in range(config.uses_per_session):
        u = draw(run.spec, domain=run.domain, index=index, mechanism=f"feature:{day}:{ordinal}")
        position = min(bisect_right(cumulative, u * cumulative[-1]), len(weighted) - 1)
        chosen.append(weighted[position].key)
    return tuple(chosen)


def session_duration(case, config) -> timedelta:
    duration = timedelta(minutes=float(case.attributes.get("session_minutes", config.session_minutes)))
    if not timedelta(0) < duration < DAY:
        raise ValueError(f"session_minutes of case {case.id} must be > 0 and shorter than a day")
    return duration


def _session(persistence, engine, config, case, run, day: int, start_at: datetime) -> None:
    index = int(case.attributes["workload_index"])
    purchase = can_purchase(persistence, case.id) and _decide(engine, case, run, PURCHASE, day) == "buy"
    plan = SessionPlan(day, start_at, session_duration(case, config), _features(config, run, index, day),
                       purchase)
    plan_session(persistence, engine, config, case.id, plan)


def _start_day(persistence, engine, config, case, run, day: int) -> None:
    """The ``engagement`` decision of day ``day`` and, on a return, that day's session."""
    if _decide(engine, case, run, ENGAGEMENT, day) != "return_visit":
        return
    duration = session_duration(case, config)
    u = draw(run.spec, domain=run.domain, index=int(case.attributes["workload_index"]),
             mechanism=f"session_start:{day}")
    offset = timedelta(microseconds=int(u * ((DAY - duration) // timedelta(microseconds=1))))
    _session(persistence, engine, config, case, run, day, engine.context.clock.now + offset)


def _advance(persistence, engine, config, case, run) -> None:
    persistence = entity_reads_of(persistence)
    now = engine.context.clock.now
    enroll(persistence, engine, config, case)
    ensure_first_session(persistence, engine, case.id,
                         lambda: _session(persistence, engine, config, case, run, 0, now))
    settle(persistence, engine, config, case.id)
    if (now - config.start_at) % DAY:
        return
    day = day_index(config.start_at, now) - first_day(persistence, case.id)
    if day >= 1 and persistence.entity(CASE_TYPE, case.id).state == "active":
        _start_day(persistence, engine, config, case, run, day)


def _cases(persistence, engine, run):
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else int(cursor.attributes["next_index"])
    for index in range(created):
        case = persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                              run.support, index))
        if case is not None and case.state != "pending":
            yield case


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every signed-up user, in arrival order, at this planning boundary."""
    for case in list(_cases(persistence, engine, run)):
        _advance(persistence, engine, config, case, run)



workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, ProductUsageWorkloadUserChart),
    arrival_command="sign_up",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "session_minutes": frozenset({"uniform", "constant"}),
        # A label carried for attribution joins (#741, #733); it changes no behaviour.
        "acquisition_channel": frozenset({"categorical", "constant"}),
    },
    seed=seed,
    decision_points={ENGAGEMENT.name: ENGAGEMENT, PURCHASE.name: PURCHASE},
)
