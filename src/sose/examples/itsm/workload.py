"""Workload mode of the ITSM domain (#700, ADR-0012): a population of incidents.

Workload incidents use their own entity type and chart, so the canonical
``itsm_incident`` reference and its bytes stay unchanged. Every case:

- arrives (``pending -> opened``) at its configured logical time;
- is triaged and requests a ``support_agent``; agents are a finite resource, so
  cases wait in the resource queue, ordered by ``severity`` as the resource
  priority (the canonical incident queue's convention), then by request;
- once an agent is granted, is assigned and started, and its work ends after its
  ``handle_minutes`` by a scheduled ``work`` transition at that exact time;
- at the ``outcome`` decision, is resolved or escalated. An escalated case
  waits for an ``escalation_manager`` and is resolved ``escalation_minutes``
  after the manager is granted;
- at the ``closure`` decision, is closed or reopened. A reopened case returns to
  triage and queues for an agent again.

Customer contacts (#709, ``contacts``) are modelled for cases whose spec
declares the ``customer`` attribute: the arrival is the first contact, a reopen
is a new contact, and a case still waiting for an agent one tick boundary after
it was queued takes the ``follow_up`` decision once per round: the customer
contacts again (``follow_up``) or waits (``wait``); both move it to ``waiting``.
Cases without a customer identity never take that decision, so runs without the
attribute keep their records.

Released resources leave no reservation record behind, so every release of a
workload reservation first appends one ``itsm_workload.reservation_released``
event about the reservation (correlated to the case): the persisted
reservation's identity and ``acquired_at`` plus the logical release time. Support metrics read utilization from these events and the
reservations still held (``workload_metrics``).

``outcome``, ``closure`` and ``follow_up`` are sampled decisions (#698) with the explicit model
weights below, which ``[domain.workload.decisions]`` may override. Every other
transition is deterministic. Reconciler actions happen at tick boundaries, so
waits and resource holds are quantized by ``tick_step`` (TRD-0007 §3.4).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from statemachine import State, StateChart

from sose.api import Entity, EntityType, probabilistic_transitions
from sose.core.entity_reads import entity_reads_of
from sose.core.events import DomainEvent
from sose.core.identity import deterministic_id
from sose.core.runtime import ResourceDefinition
from sose.examples.itsm.contacts import (
    FOLLOW_UP_CONTACT,
    INITIAL_CONTACT,
    REOPEN_CONTACT,
    models_contacts,
    record_contact,
    record_responses,
)
from sose.workload.decisions import DecisionPoint, decide, decision_command_id
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.service import attribute_service_model
from sose.workload.support import WorkloadSupport

CASE_TYPE = "itsm_workload_incident"
SUPPORT_AGENT = "support_agent"
ESCALATION_MANAGER = "escalation_manager"
DEFAULT_SEVERITY = 50
DEFAULT_HANDLE_MINUTES = 30.0
DEFAULT_ESCALATION_MINUTES = 60.0
REQUEST_PREFIX = "itsm-workload:"
RESERVATION_RELEASED = "itsm_workload.reservation_released"
RESERVATION_TYPE = "itsm_workload_reservation"


@probabilistic_transitions(
    {"resolve": 0.8, "escalate": 0.2, "close": 0.9, "reopen": 0.1, "follow_up": 0.25, "wait": 0.75},
    excluded_events={"arrive", "triage", "assign", "start", "work"},
)
class ITSMWorkloadIncidentChart(StateChart):
    pending = State(initial=True)
    opened = State()
    triaged = State()
    waiting = State()
    assigned = State()
    in_progress = State()
    worked = State()
    escalated = State()
    resolved = State()
    closed = State(final=True)

    arrive = pending.to(opened)
    triage = opened.to(triaged)
    follow_up = triaged.to(waiting)
    wait = triaged.to(waiting)
    assign = triaged.to(assigned) | waiting.to(assigned)
    start = assigned.to(in_progress)
    work = in_progress.to(worked)
    resolve = worked.to(resolved) | escalated.to(resolved)
    escalate = worked.to(escalated)
    close = resolved.to(closed)
    reopen = resolved.to(triaged)


OUTCOME = DecisionPoint("outcome", frozenset({"resolve", "escalate"}), always_enabled=True)
CLOSURE = DecisionPoint("closure", frozenset({"close", "reopen"}), always_enabled=True)
# Taken only by cases with a customer identity, once per round, when still queued one tick later.
FOLLOW_UP = DecisionPoint("follow_up", frozenset({"follow_up", "wait"}), always_enabled=True)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(
        Entity, key=key, entity_type=CASE_TYPE, state="pending", attributes=dict(attributes),
    )


def seed(persistence, config, *, owner_id: str) -> None:
    with persistence.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition(SUPPORT_AGENT, capacity=config.support_agent_capacity))
        uow.save_resource_definition(
            ResourceDefinition(ESCALATION_MANAGER, capacity=config.escalation_manager_capacity)
        )


def agent_request_id(case_id: str) -> str:
    return f"{REQUEST_PREFIX}{SUPPORT_AGENT}:{case_id}"


def manager_request_id(case_id: str) -> str:
    return f"{REQUEST_PREFIX}{ESCALATION_MANAGER}:{case_id}"


def _minutes(case, name: str, default: float) -> timedelta:
    return timedelta(minutes=float(case.attributes.get(name, default)))


def _severity(case) -> int:
    return int(case.attributes.get("severity", DEFAULT_SEVERITY))


def _dispatch(engine, case, event: str) -> None:
    # The version makes the key unique per round of a reopened case.
    command = engine.context.commands.create(
        event, target=case, correlation_id=case.id, key=("itsm-workload", case.id, event, case.version),
    )
    engine.dispatch(command)


def _schedule(engine, case, event: str, due_at: datetime) -> None:
    if engine.scheduler.find_pending(entity_type=CASE_TYPE, entity_id=case.id, name=event):
        return
    command = engine.context.commands.create(
        event, target=case, due_at=due_at, correlation_id=case.id,
        key=("itsm-workload", case.id, event, case.version),
    )
    engine.context.schedules.at(due_at, command=command)


def _open_cases(persistence, engine, run) -> list[Entity]:
    """Every created case that is not closed, in arrival order."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    cases = []
    for index in range(created):
        identity = workload_case_id(engine.owner_id, run.domain, run.spec, run.support, index)
        case = persistence.entity(CASE_TYPE, identity)
        if case is not None and case.state not in {"pending", "closed"}:
            cases.append(case)
    return cases


def _record_release(engine, backend, case, reservation) -> None:
    """Persist the held interval of a reservation that is about to be released.

    Keyed by the reservation and its grant time, so a retried tick finds the
    record and does not write it twice.
    """
    event_id = deterministic_id("event", RESERVATION_RELEASED, reservation.reservation_id,
                                reservation.acquired_at.isoformat())
    with engine.persistence.transaction(owner_id=engine.owner_id) as uow:
        if uow.get_event(event_id) is not None:
            return
        uow.append_event(DomainEvent(
            event_id=event_id, name=RESERVATION_RELEASED, entity_type=RESERVATION_TYPE,
            entity_id=reservation.reservation_id,
            occurred_at=backend.now, tick=engine.context.clock.tick, correlation_id=case.id,
            owner_id=engine.owner_id,
            payload={"reservation_id": reservation.reservation_id, "request_id": reservation.request_id,
                     "resource_name": reservation.resource_name,
                     "acquired_at": reservation.acquired_at.isoformat(),
                     "released_at": backend.now.isoformat()},
        ))


def _withdraw(engine, backend, case, request_id: str) -> None:
    reservation = engine.resources.reservation_for(request_id)
    if reservation is not None:
        _record_release(engine, backend, case, reservation)
    engine.resources.withdraw(backend, request_id)


def _release(engine, backend, case) -> None:
    """Return the resources the case holds once its work or escalation is over."""
    _withdraw(engine, backend, case, agent_request_id(case.id))
    _withdraw(engine, backend, case, manager_request_id(case.id))


def _decide(engine, backend, case, run, point: str, *, contact: tuple[str, str] | None = None) -> None:
    """Take a sampled decision; record the customer contact it brings, if any, first.

    ``contact`` is ``(event, reason)``: when the decision will choose ``event``,
    the contact is recorded before the transition, keyed by the decision visit,
    so a retried tick neither loses nor duplicates it. The peek is the same
    seeded draw the dispatch makes.
    """
    visit = case.version
    if contact is not None and models_contacts(case):
        chosen = decide(engine, case, point=run.support.decision_points[point], spec=run.spec,
                        domain=run.domain, visit=visit)
        event, reason = contact
        if chosen.event == event:
            record_contact(engine, case, reason=reason, cause=f"{point}:{visit}", at=backend.now,
                           causation_id=decision_command_id(engine.owner_id, case.id, point, visit))
    run.decide(engine, case, point, visit=visit)


def _finish_round(persistence, engine, backend, case, run) -> None:
    """Free resources first so that waiting cases can be granted in this tick."""
    persistence = entity_reads_of(persistence)
    if case.state == "worked":
        _withdraw(engine, backend, case, agent_request_id(case.id))
        run.decide(engine, case, OUTCOME.name, visit=case.version)
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "escalated":
        _escalate(engine, backend, case)
    if case.state == "resolved":
        _release(engine, backend, case)
        _decide(engine, backend, case, run, CLOSURE.name, contact=("reopen", REOPEN_CONTACT))


def _escalate(engine, backend, case) -> None:
    granted = engine.resources.ensure_requested(
        backend, resource_name=ESCALATION_MANAGER, request_id=manager_request_id(case.id),
        requested_at=backend.now, priority=_severity(case),
    )
    if granted is not None:
        due_at = engine.context.clock.now + _minutes(case, "escalation_minutes", DEFAULT_ESCALATION_MINUTES)
        _schedule(engine, case, "resolve", due_at)


def _start_round(persistence, engine, backend, case, run) -> None:
    persistence = entity_reads_of(persistence)
    if case.state == "opened":
        record_contact(engine, case, reason=INITIAL_CONTACT, cause="arrival",
                       at=datetime.fromisoformat(case.attributes["arrived_at"]))
        _dispatch(engine, case, "triage")
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state in {"triaged", "waiting"}:
        granted = engine.resources.ensure_requested(
            backend, resource_name=SUPPORT_AGENT, request_id=agent_request_id(case.id),
            requested_at=backend.now, priority=_severity(case),
        )
        if granted is None:
            _await_agent(engine, backend, case, run)
            return
        record_responses(engine, case, at=backend.now)
        _dispatch(engine, case, "assign")
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "assigned":
        _dispatch(engine, case, "start")
        case = persistence.entity(CASE_TYPE, case.id)
    if case.state == "in_progress":
        due_at = engine.context.clock.now + _minutes(case, "handle_minutes", DEFAULT_HANDLE_MINUTES)
        _schedule(engine, case, "work", due_at)


def _await_agent(engine, backend, case, run) -> None:
    """A case queued before this tick boundary and still unanswered may bring a follow-up."""
    if case.state == "triaged" and models_contacts(case) and case.updated_at < backend.now:
        _decide(engine, backend, case, run, FOLLOW_UP.name, contact=("follow_up", FOLLOW_UP_CONTACT))


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every open incident: release, decide, then queue and start."""
    persistence = entity_reads_of(persistence)
    cases = _open_cases(persistence, engine, run)
    for case in cases:
        _finish_round(persistence, engine, backend, case, run)
    for case in cases:
        case = persistence.entity(CASE_TYPE, case.id)
        if case.state != "closed":
            _start_round(persistence, engine, backend, case, run)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, ITSMWorkloadIncidentChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        "severity": frozenset({"categorical", "constant"}),
        "handle_minutes": frozenset({"uniform", "constant"}),
        "escalation_minutes": frozenset({"uniform", "constant"}),
        # Customer identity (#709): declaring it opts the cases into contact records.
        "customer": frozenset({"categorical", "constant"}),
    },
    seed=seed,
    decision_points={OUTCOME.name: OUTCOME, CLOSURE.name: CLOSURE, FOLLOW_UP.name: FOLLOW_UP},
    # First-round agent work per case; E[S] and E[S^2] come from the spec (offered load).
    service_model=attribute_service_model(
        "handle_minutes", unit=timedelta(minutes=1), default=DEFAULT_HANDLE_MINUTES,
    ),
)
