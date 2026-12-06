"""Record and change Security Operations entities through the real ``Engine`` (#736).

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

SCOPE = "secops"


class SecurityLifecycleError(ValueError):
    """A record was asked to be created twice with different contents."""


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
            raise SecurityLifecycleError(f"{entity.entity_type} {entity.id} is another record")
        return stored
    with engine.persistence.transaction() as uow:
        uow.save_entity(entity)
    return entity


def record_detection(engine: Any, detection_id: str, *, ordinal: int, source: str, asset: str,
                     signal: str, threat_id: str | None) -> Entity:
    """Record a ``new`` detection at the engine's logical ``now``; idempotent."""
    detection = new_entity(v.DETECTION, detection_id, {
        "owner_id": engine.owner_id, "ordinal": ordinal, "source": source, "asset": asset,
        "signal": signal, "threat_id": threat_id,
    }, now(engine))
    return save_once(engine, detection, ("source", "threat_id"))


def open_incident(engine: Any, detection: Entity) -> Entity:
    """Record the ``investigating`` incident a confirmed detection opens; idempotent."""
    if detection.state != "triaging":
        raise SecurityLifecycleError(f"detection {detection.id} is not in triage")
    incident = new_entity(v.INCIDENT, identity.incident_id(detection.id), {
        "owner_id": engine.owner_id, "detection_id": detection.id,
        "threat_id": detection.attributes["threat_id"], "asset": detection.attributes["asset"],
    }, now(engine))
    return save_once(engine, incident, ("detection_id",))


def request_analyst(engine: Any, backend: Any, detection_id: str) -> Any:
    """Ask the analyst pool for one analyst; the reservation, or ``None`` while all are busy."""
    return engine.resources.ensure_requested(
        backend, resource_name=v.ANALYST_RESOURCE,
        request_id=identity.analyst_request_id(detection_id), requested_at=now(engine),
    )


def release_analyst(engine: Any, backend: Any, detection_id: str) -> bool:
    """Give the analyst back once the detection is dismissed or its incident contained."""
    request = identity.analyst_request_id(detection_id)
    if not engine.resources.has_request(request):
        return False
    return engine.resources.withdraw(backend, request)
