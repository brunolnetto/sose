"""Recruiting reconciliation: applications, screening, interviews and offers (#734).

Each tick the reconciler observes durable state at the tick boundary and takes
every step whose time has come. Screening holds a ``recruiter`` and an
interview holds an ``interviewer``: when capacity is taken the application
waits as a durable resource demand. The candidate's configured path decides
the branch; it is read from the configuration, never from an entity.

Every step is restartable: attributes are written with ``setdefault`` before
the transition, and each transition is sent at most once (``dispatch``), so a
tick retried after a crash resumes the step instead of repeating it.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.persistence.base import Persistence

from .config import WorkforceRecruitingConfig
from .entities import APPLICATION, OFFER, REQUISITION, Application, Offer
from .foundation import (
    INTERVIEWER,
    RECRUITER,
    SCOPE,
    WorkforceEntities,
    application_id,
    at,
    dispatch,
    entity_or_error,
    flow_correlation_id,
    interviewer_request_id,
    offer_id,
    recruiter_request_id,
    save,
)

OPEN_REQUISITION_STATES = frozenset({"open", "offer_pending"})
# Application states that still compete for the opening.
PENDING_APPLICATION_STATES = frozenset(
    {"applied", "screening", "interview_scheduled", "interviewing", "shortlisted"}
)
OFFER_OUTCOMES = {"accepted": "hire", "declined": "decline_offer", "expired": "expire_offer"}


def arrival_at(config: WorkforceRecruitingConfig, ordinal: int) -> datetime:
    return config.start_at + (ordinal - 1) * config.application_interval


def arrive_applications(
    persistence: Persistence, engine: Engine, config: WorkforceRecruitingConfig,
    entities: WorkforceEntities,
) -> None:
    """Create each application whose arrival time has come, while the posting is open."""
    persistence = entity_reads_of(persistence)
    requisition = entity_or_error(persistence, REQUISITION, entities.requisition_id)
    if requisition.state not in OPEN_REQUISITION_STATES:
        return
    now = engine.context.clock.now
    for ordinal in range(1, len(config.candidate_paths) + 1):
        if arrival_at(config, ordinal) > now:
            return
        if persistence.entity(APPLICATION, application_id(ordinal)) is not None:
            continue
        save(persistence, engine.context.entities.create(
            Application,
            key=(SCOPE, "application", ordinal),
            state="applied",
            attributes={
                "requisition_id": requisition.id,
                "ordinal": ordinal,
                "candidate_id": f"candidate-{ordinal}",
            },
        ))


def applications(persistence: Persistence, config: WorkforceRecruitingConfig):
    """The arrived applications with their configured paths, in arrival order."""
    persistence = entity_reads_of(persistence)
    for ordinal, path in enumerate(config.candidate_paths, start=1):
        application = persistence.entity(APPLICATION, application_id(ordinal))
        if application is not None:
            yield application, path


def _keep(persistence: Persistence, entity, **attributes):
    """Write attributes not yet recorded; a retried step keeps the first values."""
    missing = {name: value for name, value in attributes.items()
               if name not in entity.attributes}
    if missing:
        entity.attributes.update(missing)
        save(persistence, entity)
    return entity


def _requested(engine: Engine, backend, resource: str, request_id: str, now: datetime) -> bool:
    return engine.resources.ensure_requested(
        backend, resource_name=resource, request_id=request_id, requested_at=now,
    ) is not None


def _correlation(application) -> str:
    return flow_correlation_id(application.attributes["requisition_id"])


def _screen(persistence, engine, backend, config, application, path, now) -> None:
    correlation = _correlation(application)
    if application.state == "applied":
        if _requested(engine, backend, RECRUITER, recruiter_request_id(application.id), now):
            _keep(persistence, application, screening_started_at=now.isoformat())
            dispatch(engine, application, "begin_screening", correlation_id=correlation)
        return
    if now < at(application.attributes["screening_started_at"]) + config.screening_duration:
        return
    engine.resources.withdraw(backend, recruiter_request_id(application.id))
    if path == "reject_at_screening":
        _keep(persistence, application, rejection_reason="screening")
        dispatch(engine, application, "reject", correlation_id=correlation)
        return
    _keep(persistence, application, interview_at=(now + config.interview_lead).isoformat())
    dispatch(engine, application, "pass_screening", correlation_id=correlation)


def _interview(persistence, engine, backend, config, application, path, now) -> None:
    correlation = _correlation(application)
    if application.state == "interviewing":
        started = at(application.attributes["interview_started_at"])
        if now >= started + config.interview_duration:
            engine.resources.withdraw(backend, interviewer_request_id(application.id))
            dispatch(engine, application, "complete_interview", correlation_id=correlation)
        return
    if now < at(application.attributes["interview_at"]):
        return
    if path == "withdraw":
        dispatch(engine, application, "withdraw", correlation_id=correlation)
    elif path == "no_show":
        dispatch(engine, application, "record_no_show", correlation_id=correlation)
    elif _requested(engine, backend, INTERVIEWER, interviewer_request_id(application.id), now):
        _keep(persistence, application, interview_started_at=now.isoformat())
        dispatch(engine, application, "begin_interview", correlation_id=correlation)


def advance_applications(
    persistence: Persistence, engine: Engine, backend, config: WorkforceRecruitingConfig,
) -> None:
    """Advance every application one step if its time has come, in arrival order."""
    now = engine.context.clock.now
    for application, path in applications(persistence, config):
        if application.state in {"applied", "screening"}:
            _screen(persistence, engine, backend, config, application, path, now)
        elif application.state in {"interview_scheduled", "interviewing"}:
            _interview(persistence, engine, backend, config, application, path, now)


def _next_offer_candidate(persistence, config):
    """An application already offered but not yet recorded on the requisition (a crash
    between the two steps), else the earliest shortlisted one."""
    persistence = entity_reads_of(persistence)
    ranked = [application for application, _ in applications(persistence, config)]
    offered = [application for application in ranked if application.state == "offered"
               and persistence.entity(OFFER, offer_id(application.id)).state == "extended"]
    shortlisted = [application for application in ranked if application.state == "shortlisted"]
    return next(iter(offered + shortlisted), None)


def _extend_offer(persistence, engine, config, requisition, now) -> None:
    persistence = entity_reads_of(persistence)
    application = _next_offer_candidate(persistence, config)
    if application is None:
        return
    correlation = flow_correlation_id(requisition.id)
    offer = persistence.entity(OFFER, offer_id(application.id))
    if offer is None:
        offer = engine.context.entities.create(
            Offer,
            key=(SCOPE, application.id, "offer"),
            state="extended",
            attributes={
                "application_id": application.id,
                "requisition_id": requisition.id,
                "role": requisition.attributes["role"],
                "expires_at": (now + config.offer_validity).isoformat(),
            },
        )
        save(persistence, offer)
    dispatch(engine, application, "extend_offer", correlation_id=correlation)
    expires_at = at(offer.attributes["expires_at"])
    expire = engine.context.commands.create(
        "expire", target=offer, due_at=expires_at, correlation_id=correlation,
        key=(SCOPE, OFFER, offer.id, "expire"),
    )
    if persistence.command(expire.command_id) is None:
        engine.context.schedules.at(expires_at, command=expire)
    requisition.attributes["offered_application_id"] = application.id
    save(persistence, requisition)
    dispatch(engine, requisition, "extend_offer", correlation_id=correlation,
             occurrence=application.id)


def _respond(engine, config, offer, path, now) -> None:
    """The candidate answers the offer when the response delay has elapsed."""
    if offer.state != "extended" or path not in {"accept_offer", "decline_offer"}:
        return
    if now < offer.created_at + config.offer_response_after:
        return
    engine.scheduler.cancel_pending(entity_type=OFFER, entity_id=offer.id, name="expire")
    event = "accept" if path == "accept_offer" else "decline"
    dispatch(engine, offer, event, correlation_id=flow_correlation_id(
        offer.attributes["requisition_id"]))


def close_competing_applications(persistence, engine, backend, config, requisition) -> None:
    """Once the opening is filled or cancelled, every pending application is rejected."""
    correlation = flow_correlation_id(requisition.id)
    for application, _ in applications(persistence, config):
        if application.state not in PENDING_APPLICATION_STATES:
            continue
        for request_id in (recruiter_request_id(application.id),
                           interviewer_request_id(application.id)):
            engine.resources.withdraw(backend, request_id)
        _keep(persistence, application, rejection_reason=f"requisition_{requisition.state}")
        dispatch(engine, application, "reject", correlation_id=correlation)


def resolve_offer(persistence, engine, config, requisition, now) -> None:
    """Answer or observe the outstanding offer, then propagate a final answer."""
    application = entity_or_error(
        persistence, APPLICATION, requisition.attributes["offered_application_id"])
    offer = entity_or_error(persistence, OFFER, offer_id(application.id))
    path = config.candidate_paths[application.attributes["ordinal"] - 1]
    _respond(engine, config, offer, path, now)
    offer = entity_or_error(persistence, OFFER, offer.id)
    if offer.state == "extended":
        return
    correlation = flow_correlation_id(requisition.id)
    dispatch(engine, application, OFFER_OUTCOMES[offer.state], correlation_id=correlation)
    dispatch(engine, requisition, "fill" if offer.state == "accepted" else "reopen",
             correlation_id=correlation, occurrence=application.id)


def cancel_if_exhausted(persistence, engine, config, entities) -> None:
    """Cancel an open requisition whose every candidate has arrived and ended unhired."""
    requisition = entity_or_error(persistence, REQUISITION, entities.requisition_id)
    if requisition.state != "open" or not config.cancel_when_exhausted:
        return
    arrived = [application for application, _ in applications(persistence, config)]
    if len(arrived) < len(config.candidate_paths):
        return
    if any(application.state in PENDING_APPLICATION_STATES for application in arrived):
        return
    _keep(persistence, requisition, cancellation_reason="candidate_pool_exhausted")
    dispatch(engine, requisition, "cancel", correlation_id=flow_correlation_id(requisition.id))


def reconcile_offers(
    persistence: Persistence, engine: Engine, config: WorkforceRecruitingConfig,
    entities: WorkforceEntities,
) -> None:
    """Resolve the outstanding offer, then extend the next one if the opening is open."""
    now = engine.context.clock.now
    requisition = entity_or_error(persistence, REQUISITION, entities.requisition_id)
    if requisition.state == "offer_pending":
        resolve_offer(persistence, engine, config, requisition, now)
        requisition = entity_or_error(persistence, REQUISITION, requisition.id)
    if requisition.state == "open":
        _extend_offer(persistence, engine, config, requisition, now)
