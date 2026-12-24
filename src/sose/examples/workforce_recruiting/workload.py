"""Workload mode of workforce recruiting (#734, ADR-0012, TRD-0007): a population of applications.

Opt-in only: canonical jobs never register the case type, so their chart
registry and bytes are unchanged. Each case is one application arriving from
the configured arrival process. It advances one step per tick, and three
decisions are sampled with declared, assumed weights (never empirical rates):

- ``screening_outcome`` (``pass_screening``, ``reject``, ``withdraw``);
- ``interview_attendance`` (``begin_interview``, ``record_no_show``);
- ``offer_response`` (``accept_offer``, ``decline_offer``, ``expire_offer``).

Every candidate of a point leaves the same state with no guard, so each point
is ``always_enabled`` and its normalized weights are mechanistic ground truth
(ADR-0003, #699). Population offer acceptance is the ``offer_response`` share
of ``accept_offer``. Workload cases have no requisition, no recruiting capacity
and no employment; headcount, turnover, retention and absenteeism are therefore
not derivable from a workload run (they stay canonical-only).
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions
from sose.workload.decisions import DecisionPoint
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadSupport

CASE_TYPE = "workforce_workload_application"

# Assumed, synthetic weights; a workload spec may override them per decision point.
WEIGHTS = {
    "pass_screening": 0.5, "reject": 0.4, "withdraw": 0.1,
    "begin_interview": 0.9, "record_no_show": 0.1,
    "accept_offer": 0.7, "decline_offer": 0.2, "expire_offer": 0.1,
}
DETERMINISTIC = ("arrive", "begin_screening", "extend_offer")


@probabilistic_transitions(WEIGHTS, strict=True, excluded_events=DETERMINISTIC)
class WorkloadApplicationChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    applied = State()
    screening = State()
    interview_scheduled = State()
    interviewed = State()
    offered = State()
    hired = State(final=True)
    rejected = State(final=True)
    withdrawn = State(final=True)
    no_show = State(final=True)
    offer_declined = State(final=True)
    offer_expired = State(final=True)

    arrive = pending.to(applied)
    begin_screening = applied.to(screening)
    pass_screening = screening.to(interview_scheduled)
    reject = screening.to(rejected)
    withdraw = screening.to(withdrawn)
    begin_interview = interview_scheduled.to(interviewed)
    record_no_show = interview_scheduled.to(no_show)
    extend_offer = interviewed.to(offered)
    accept_offer = offered.to(hired)
    decline_offer = offered.to(offer_declined)
    expire_offer = offered.to(offer_expired)


SCREENING = DecisionPoint(
    "screening_outcome", frozenset({"pass_screening", "reject", "withdraw"}), always_enabled=True)
ATTENDANCE = DecisionPoint(
    "interview_attendance", frozenset({"begin_interview", "record_no_show"}), always_enabled=True)
OFFER_RESPONSE = DecisionPoint(
    "offer_response", frozenset({"accept_offer", "decline_offer", "expire_offer"}),
    always_enabled=True)
# State -> the sampled decision taken there, or the deterministic event sent there.
DECISIONS = {"screening": SCREENING, "interview_scheduled": ATTENDANCE, "offered": OFFER_RESPONSE}
STEPS = {"applied": "begin_screening", "interviewed": "extend_offer"}
FINAL_STATES = frozenset(
    {"hired", "rejected", "withdrawn", "no_show", "offer_declined", "offer_expired"})


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(
        Entity, key=key, entity_type=CASE_TYPE, state="pending", attributes=dict(attributes),
    )


def _open_cases(persistence, engine, run) -> list[Entity]:
    """Every arrived application that has not ended, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = []
    for index in range(created):
        identity = workload_case_id(engine.owner_id, run.domain, run.spec, run.support, index)
        case = persistence.entity(CASE_TYPE, identity)
        if case is not None and case.state not in FINAL_STATES | {"pending"}:
            cases.append(case)
    return cases


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open application by exactly one step at this tick boundary."""
    for case in _open_cases(persistence, engine, run):
        point = DECISIONS.get(case.state)
        if point is not None:
            run.decide(engine, case, point.name)
            continue
        command = engine.context.commands.create(
            STEPS[case.state], target=case, correlation_id=case.id,
            key=("workforce-workload", case.id, STEPS[case.state]),
        )
        engine.dispatch(command)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, WorkloadApplicationChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    decision_points={point.name: point for point in (SCREENING, ATTENDANCE, OFFER_RESPONSE)},
)
