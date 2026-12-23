"""Runtime entry points of the workforce and recruiting reference domain (#734)."""

from __future__ import annotations

from sose.core.engine import Engine
from sose.persistence.base import Persistence

from .config import WorkforceRecruitingConfig
from .employment import advance_employee, ensure_hired
from .entities import APPLICATION, REQUISITION
from .foundation import (
    ORIGIN,
    REGISTERED_ENTITY_TYPES,
    WorkforceEntities,
    build_runtime,
    entity_or_error,
    seed_reference,
)
from .recruiting import (
    advance_applications,
    arrive_applications,
    cancel_if_exhausted,
    close_competing_applications,
    reconcile_offers,
)

__all__ = [
    "ORIGIN",
    "REGISTERED_ENTITY_TYPES",
    "WorkforceEntities",
    "build_runtime",
    "reconcile_workforce",
    "seed_reference",
]


def _settle_filled(persistence, engine, backend, config, requisition) -> None:
    application = entity_or_error(
        persistence, APPLICATION, requisition.attributes["offered_application_id"])
    employee = ensure_hired(persistence, engine, config, application, requisition)
    close_competing_applications(persistence, engine, backend, config, requisition)
    advance_employee(persistence, engine, config, employee)


def reconcile_workforce(
    persistence: Persistence, engine: Engine, backend, config: WorkforceRecruitingConfig,
    entities: WorkforceEntities,
) -> None:
    """One tick: arrivals, screening and interviews, offers, then employment.

    Every step reads durable state first, so a tick retried after a crash
    resumes where the previous attempt stopped.
    """
    arrive_applications(persistence, engine, config, entities)
    advance_applications(persistence, engine, backend, config)
    reconcile_offers(persistence, engine, config, entities)
    cancel_if_exhausted(persistence, engine, config, entities)
    requisition = entity_or_error(persistence, REQUISITION, entities.requisition_id)
    if requisition.state == "cancelled":
        close_competing_applications(persistence, engine, backend, config, requisition)
    elif requisition.state == "filled":
        _settle_filled(persistence, engine, backend, config, requisition)
