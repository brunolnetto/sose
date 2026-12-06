"""Typed Audit, CAPA and complaint entities and their attribute schema (#738).

Each class is a ``sose.domain.entity.Entity`` with a fixed ``entity_type``. Stored
attributes are configured values (keys, scopes, products), references and the
facts a transition records; lifecycle timestamps are never stored, they are the
``occurred_at`` of recorded transitions or a record's ``created_at``. Two
attributes are inputs, not outcomes: an audit's ``requirements`` (the configured
sample of requirements it examines) and a CAPA's ``due_at`` (its opening plus the
allowance of its basis, a policy deadline).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from . import vocabulary as v
from .statecharts import AuditChart, CapaChart, ComplaintChart, FindingChart

Check = Callable[[object], bool]
SOURCE_TYPES = ("finding", "complaint")


class AccEntityError(ValueError):
    """An Audit/CAPA/complaint entity has an unknown type or a bad attribute."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def _instant(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _one_of(values: tuple[str, ...]) -> Check:
    return lambda value: value in values


_OWNER: Mapping[str, Check] = {"owner_id": _text}
SCHEMAS: Mapping[str, Mapping[str, Check]] = {
    v.AUDIT: {**_OWNER, "ordinal": _count, "area": _text, "scheduled_at": _instant,
              "requirements": _positive},
    v.FINDING: {**_OWNER, "ordinal": _count, "audit_id": _text, "requirement": _text},
    v.COMPLAINT: {**_OWNER, "ordinal": _count, "product": _text, "channel": _text},
    v.CAPA: {**_OWNER, "source_type": _one_of(SOURCE_TYPES), "source_entity_type": _text,
             "source_id": _text, "basis": _one_of(v.CAPA_BASES), "due_at": _instant,
             "rounds": _count},
}
STATES: Mapping[str, tuple[str, ...]] = {
    v.AUDIT: v.AUDIT_STATES, v.FINDING: v.FINDING_STATES, v.COMPLAINT: v.COMPLAINT_STATES,
    v.CAPA: v.CAPA_STATES,
}
INITIAL_STATES: Mapping[str, str] = {name: states[0] for name, states in STATES.items()}


@dataclass(slots=True)
class Audit(Entity):
    entity_type: str = v.AUDIT


@dataclass(slots=True)
class AuditFinding(Entity):
    entity_type: str = v.FINDING


@dataclass(slots=True)
class Complaint(Entity):
    entity_type: str = v.COMPLAINT


@dataclass(slots=True)
class Capa(Entity):
    entity_type: str = v.CAPA


ENTITY_CLASSES: Mapping[str, type[Entity]] = {
    v.AUDIT: Audit, v.FINDING: AuditFinding, v.COMPLAINT: Complaint, v.CAPA: Capa,
}
CHARTS = {v.AUDIT: AuditChart, v.FINDING: FindingChart, v.COMPLAINT: ComplaintChart,
          v.CAPA: CapaChart}
ENTITY_TYPES = tuple(EntityType(name, CHARTS[name]) for name in v.ENTITY_TYPES)


def build_registry() -> DomainRegistry:
    """The chart registry of the four entity types."""
    registry = DomainRegistry()
    for entity_type in ENTITY_TYPES:
        registry.register(entity_type)
    return registry


def validate_entity(entity: Entity) -> Entity:
    """Check the type, state and attributes of an entity of this domain; return it unchanged."""
    schema = SCHEMAS.get(entity.entity_type)
    if schema is None:
        raise AccEntityError(f"{entity.entity_type!r} is not an Audit/CAPA/complaint entity type")
    if entity.state not in STATES[entity.entity_type]:
        raise AccEntityError(f"{entity.entity_type} {entity.id} has state {entity.state!r}")
    bad = sorted(name for name, check in schema.items() if not check(entity.attributes.get(name)))
    if bad:
        raise AccEntityError(f"{entity.entity_type} {entity.id} has bad attributes {bad}")
    return entity


def new_entity(entity_type: str, entity_id: str, attributes: dict[str, object],
               at: datetime) -> Entity:
    """A validated entity in its initial state, created at logical time ``at``."""
    entity = ENTITY_CLASSES[entity_type](
        id=entity_id, state=INITIAL_STATES[entity_type], attributes=attributes,
        created_at=at, updated_at=at,
    )
    return validate_entity(entity)
