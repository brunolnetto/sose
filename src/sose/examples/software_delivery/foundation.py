"""Runtime construction and durable helpers of the Software delivery domain (#735)."""

from __future__ import annotations

from datetime import datetime, timedelta

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.entity_reads import entity_reads_of
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.core.runtime import ResourceDefinition
from sose.core.scheduler import Scheduler
from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from .config import ORIGIN
from .identity import (
    CHANGE,
    CI_RUNNER,
    DEPLOY_LOCK,
    DEPLOYMENT,
    INCIDENT,
    NAMESPACE,
    PIPELINE_RUN,
    RELEASE,
    RESPONDER,
    request_id,
)
from .statecharts import ChangeChart, DeploymentChart, IncidentChart, PipelineRunChart, ReleaseChart

REGISTERED_ENTITY_TYPES = (
    EntityType(CHANGE, ChangeChart),
    EntityType(PIPELINE_RUN, PipelineRunChart),
    EntityType(RELEASE, ReleaseChart),
    EntityType(DEPLOYMENT, DeploymentChart),
    EntityType(INCIDENT, IncidentChart),
)
# Remediation work (rollbacks, hotfix builds and deployments) is served first.
URGENT, ROUTINE = 10, 100


def build_runtime(persistence, *, owner_id: str, now: datetime = ORIGIN, tick: int = 0,
                  step: timedelta = timedelta(minutes=15),
                  random_seed: int = 7351) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=step, tick=tick),
        random=CounterRandomSource(root_seed=random_seed),
        scheduler=Scheduler(),
    )
    registry = DomainRegistry()
    for entity_type in REGISTERED_ENTITY_TYPES:
        registry.register(entity_type)
    return context, Engine(context=context, registry=registry, persistence=persistence,
                           owner_id=owner_id)


def seed_resources(persistence, config) -> None:
    """Define the three finite resources once (specification section 1)."""
    with persistence.transaction() as uow:
        for name, capacity in ((CI_RUNNER, config.ci_runners), (DEPLOY_LOCK, config.deploy_slots),
                               (RESPONDER, config.responders)):
            uow.save_resource_definition(ResourceDefinition(name, capacity=capacity))


def parse_time(value: object) -> datetime:
    return datetime.fromisoformat(str(value))


def require(persistence, entity_type: str, entity_id: str) -> Entity:
    persistence = entity_reads_of(persistence)
    entity = persistence.entity(entity_type, entity_id)
    if entity is None:
        raise RuntimeError(f"{entity_type} was not persisted: {entity_id}")
    return entity


def save_once(persistence, engine, entity: Entity) -> Entity:
    """Save a newly created record unless a retried step already saved it."""
    with persistence.transaction(owner_id=engine.owner_id) as uow:
        if uow.get_entity(entity.entity_type, entity.id) is None:
            uow.save_entity(entity)
    return require(persistence, entity.entity_type, entity.id)


def create(engine: Engine, cls, key: tuple, state: str, attributes: dict) -> Entity:
    return engine.context.entities.create(cls, key=(NAMESPACE, *key), state=state,
                                          attributes=attributes)


def _command(engine: Engine, target: Entity, event: str, payload: dict, due_at=None):
    # The version makes the key unique per visit of a state (review rounds, retries).
    return engine.context.commands.create(
        event, target=target, due_at=due_at, payload=payload,
        correlation_id=target.attributes["flow_id"],
        key=(NAMESPACE, target.id, target.version, event),
    )


def dispatch(engine: Engine, target: Entity, event: str, **payload: object) -> Entity:
    engine.dispatch(_command(engine, target, event, payload), once=True)
    return require(engine.persistence, target.entity_type, target.id)


def schedule_once(engine: Engine, target: Entity, event: str, due_at: datetime,
                  **payload: object) -> None:
    """Schedule ``event`` on ``target`` at ``due_at`` unless it is already scheduled.

    The command key holds the target's version, so the same visit of a state
    schedules the same command, and a consumed one is never scheduled again
    (the transition moved the version). A due time already reached dispatches now.
    """
    if due_at <= engine.context.clock.now:
        dispatch(engine, target, event, **payload)
        return
    scheduled = _command(engine, target, event, payload, due_at=due_at)
    if engine.persistence.command(scheduled.command_id) is None:
        engine.context.schedules.at(due_at, command=scheduled)


def planned(engine: Engine, target: Entity, *events: str) -> bool:
    """Whether one of ``events`` is already scheduled for this visit of ``target``'s state.

    Lets a planning step skip re-deciding an outcome it already scheduled.
    """
    return any(
        engine.persistence.command(deterministic_id(
            "command", engine.owner_id, NAMESPACE, target.id, target.version, event)) is not None
        for event in events
    )


def acquire(engine: Engine, backend, resource: str, holder: Entity, priority: int):
    """Request one unit of ``resource`` for ``holder`` (once); the reservation once granted."""
    return engine.resources.ensure_requested(
        backend, resource_name=resource, request_id=request_id(resource, holder.id),
        requested_at=engine.context.clock.now, priority=priority,
    )


def release(engine: Engine, backend, resource: str, holder: Entity) -> None:
    """Return ``holder``'s unit of ``resource``; a retried release does nothing."""
    engine.resources.withdraw(backend, request_id(resource, holder.id))
