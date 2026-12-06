"""Record and change Audit, CAPA and complaint entities through the real ``Engine`` (#738).

Every state change is a chart transition run by ``Engine.dispatch(command,
once=True)`` and recorded as an ``entity.state_transition`` event; nothing here
assigns ``entity.state``. Creation saves a validated record in the chart's initial
state. A command id is keyed by the entity, the version it was read at and the
event, so delivering the same observation twice commits it once.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sose.domain.entity import Entity

from . import identity
from . import vocabulary as v
from .entities import new_entity

SCOPE = "acc"


class AccLifecycleError(ValueError):
    """A record was asked to be created twice with different contents, or out of order."""


def dispatch(engine: Any, entity: Entity, event: str, **payload: object) -> Entity:
    """Run one chart event of ``entity`` durably and return the stored result."""
    command = engine.context.commands.create(
        event, target=entity, payload=payload,
        key=(SCOPE, entity.entity_type, entity.id, entity.version, event),
    )
    engine.dispatch(command, once=True)
    return engine.persistence.entity(entity.entity_type, entity.id)


def now(engine: Any) -> datetime:
    return engine.context.clock.now


def save_once(engine: Any, entity: Entity, configured: tuple[str, ...]) -> Entity:
    """Save a new record once; a second save of the same id must carry the same contents."""
    stored = engine.persistence.entity(entity.entity_type, entity.id)
    if stored is not None:
        if any(stored.attributes.get(name) != entity.attributes.get(name) for name in configured):
            raise AccLifecycleError(f"{entity.entity_type} {entity.id} is another record")
        return stored
    with engine.persistence.transaction() as uow:
        uow.save_entity(entity)
    return entity


def record_complaint(engine: Any, complaint_id: str, *, ordinal: int, product: str,
                     channel: str) -> Entity:
    """Record a ``received`` complaint at the engine's logical ``now``; idempotent."""
    complaint = new_entity(v.COMPLAINT, complaint_id, {
        "owner_id": engine.owner_id, "ordinal": ordinal, "product": product, "channel": channel,
    }, now(engine))
    return save_once(engine, complaint, ("ordinal", "product"))


def raise_finding(engine: Any, audit: Entity, ordinal: int, requirement: str) -> Entity:
    """Record a ``raised`` finding of an audit in fieldwork at ``now``; idempotent."""
    if audit.state != "fieldwork":
        raise AccLifecycleError(f"audit {audit.id} is not in fieldwork")
    finding = new_entity(v.FINDING, identity.finding_id(audit.id, ordinal), {
        "owner_id": engine.owner_id, "ordinal": ordinal, "audit_id": audit.id,
        "requirement": requirement,
    }, now(engine))
    return save_once(engine, finding, ("audit_id", "requirement"))


def open_capa(engine: Any, source: Entity, *, source_type: str, basis: str,
              allowance: Any) -> Entity:
    """Record the ``investigating`` CAPA opened for ``source`` at ``now``; idempotent.

    Its ``due_at`` is ``now`` plus the allowance of its basis: a policy deadline.
    """
    at = now(engine)
    capa = new_entity(v.CAPA, identity.capa_id(source.id), {
        "owner_id": engine.owner_id, "source_type": source_type,
        "source_entity_type": source.entity_type, "source_id": source.id, "basis": basis,
        "due_at": (at + allowance.due(basis)).isoformat(), "rounds": 0,
    }, at)
    return save_once(engine, capa, ("source_id", "basis"))


def request_engineer(engine: Any, backend: Any, complaint_id: str) -> Any:
    """Ask the engineer pool for one engineer; the reservation, or ``None`` while all are busy."""
    return engine.resources.ensure_requested(
        backend, resource_name=v.ENGINEER_RESOURCE,
        request_id=identity.engineer_request_id(complaint_id), requested_at=now(engine),
    )


def release_engineer(engine: Any, backend: Any, complaint_id: str) -> bool:
    """Give the engineer back once the complaint's verdict is recorded."""
    request = identity.engineer_request_id(complaint_id)
    if not engine.resources.has_request(request):
        return False
    return engine.resources.withdraw(backend, request)
