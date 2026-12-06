"""Constants, identities, runtime construction and seeding of workforce recruiting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.engine import Engine
from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource
from sose.core.runtime import ResourceDefinition
from sose.core.scheduler import Scheduler
from sose.domain.registry import DomainRegistry, EntityType
from sose.persistence.base import Persistence

from .entities import (
    ABSENCE,
    APPLICATION,
    EMPLOYEE,
    OFFER,
    REQUISITION,
    SEPARATION,
    JobRequisition,
)
from .statecharts import (
    AbsenceChart,
    ApplicationChart,
    EmployeeChart,
    JobRequisitionChart,
    OfferChart,
    SeparationChart,
)

# Monday 2026-01-05 09:00 UTC: an assumed start of a working week.
ORIGIN = datetime(2026, 1, 5, 9, tzinfo=UTC)
SCOPE = "workforce-reference"
RECRUITER = "recruiter"
INTERVIEWER = "interviewer"

REGISTERED_ENTITY_TYPES = (
    EntityType(REQUISITION, JobRequisitionChart),
    EntityType(APPLICATION, ApplicationChart),
    EntityType(OFFER, OfferChart),
    EntityType(EMPLOYEE, EmployeeChart),
    EntityType(ABSENCE, AbsenceChart),
    EntityType(SEPARATION, SeparationChart),
)


@dataclass(frozen=True, slots=True)
class WorkforceEntities:
    """Bootstrap state: the requisition and the identities of its applications."""

    requisition_id: str
    application_ids: tuple[str, ...]


def requisition_id() -> str:
    return deterministic_id("entity", REQUISITION, SCOPE, "requisition", 1)


def application_id(ordinal: int) -> str:
    return deterministic_id("entity", APPLICATION, SCOPE, "application", ordinal)


def offer_id(application_id_value: str) -> str:
    return deterministic_id("entity", OFFER, SCOPE, application_id_value, "offer")


def employee_id(application_id_value: str) -> str:
    return deterministic_id("entity", EMPLOYEE, SCOPE, application_id_value, "employee")


def absence_id(employee_id_value: str, ordinal: int) -> str:
    return deterministic_id("entity", ABSENCE, SCOPE, employee_id_value, "absence", ordinal)


def separation_id(employee_id_value: str) -> str:
    return deterministic_id("entity", SEPARATION, SCOPE, employee_id_value, "separation")


def recruiter_request_id(application_id_value: str) -> str:
    return f"{RECRUITER}:{application_id_value}"


def interviewer_request_id(application_id_value: str) -> str:
    return f"{INTERVIEWER}:{application_id_value}"


def flow_correlation_id(requisition_id_value: str) -> str:
    return deterministic_id("workforce-flow", requisition_id_value)


def build_registry() -> DomainRegistry:
    registry = DomainRegistry()
    for entity_type in REGISTERED_ENTITY_TYPES:
        registry.register(entity_type)
    return registry


def build_runtime(
    persistence: Persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    tick: int = 0,
    scenarios=(),
    step: timedelta = timedelta(days=1),
    random_seed: int = 734,
) -> tuple[SimulationContext, Engine]:
    context = SimulationContext(
        clock=SimulationClock(now=now, step=step, tick=tick),
        random=CounterRandomSource(root_seed=random_seed),
        scheduler=Scheduler(),
    )
    return context, Engine(
        context=context,
        registry=build_registry(),
        owner_id=owner_id,
        persistence=persistence,
        scenarios=scenarios,
    )


def seed_reference(
    persistence: Persistence,
    *,
    owner_id: str,
    now: datetime = ORIGIN,
    candidate_count: int = 3,
    role: str = "analyst",
    department: str = "operations",
    recruiter_capacity: int = 1,
    interviewer_capacity: int = 1,
) -> WorkforceEntities:
    """Persist the approved requisition and the finite recruiting capacity."""
    if candidate_count < 1:
        raise ValueError("candidate_count must be >= 1")
    context, _ = build_runtime(persistence, owner_id=owner_id, now=now)
    requisition = context.entities.create(
        JobRequisition,
        key=(SCOPE, "requisition", 1),
        state="open",
        attributes={"role": role, "department": department, "openings": 1},
    )
    with persistence.transaction() as uow:
        uow.save_entity(requisition)
        uow.save_resource_definition(ResourceDefinition(RECRUITER, capacity=recruiter_capacity))
        uow.save_resource_definition(
            ResourceDefinition(INTERVIEWER, capacity=interviewer_capacity)
        )
    return WorkforceEntities(
        requisition_id=requisition.id,
        application_ids=tuple(application_id(ordinal) for ordinal in range(1, candidate_count + 1)),
    )


def entity_or_error(persistence: Persistence, entity_type: str, entity_id: str):
    entity = persistence.entity(entity_type, entity_id)
    if entity is None:
        raise RuntimeError(f"{entity_type} was not persisted: {entity_id}")
    return entity


def save(persistence: Persistence, *entities) -> None:
    with persistence.transaction() as uow:
        for entity in entities:
            uow.save_entity(entity)


def dispatch(engine: Engine, entity, event: str, *, correlation_id: str,
             occurrence: object = 0) -> None:
    """Send one lifecycle event now, at most once per (entity, event, occurrence).

    The command identity is the step's identity, so a tick retried after a crash
    re-sends the same command and the engine skips it if it was already applied.
    """
    command = engine.context.commands.create(
        event,
        target=entity,
        correlation_id=correlation_id,
        key=(SCOPE, entity.entity_type, entity.id, event, occurrence),
    )
    engine.dispatch(command, once=True)


def at(value: object) -> datetime:
    return datetime.fromisoformat(str(value))
