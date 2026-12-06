"""Typed Security Operations entities and their attribute schema (#736).

Each class is a ``sose.domain.entity.Entity`` with a fixed ``entity_type``. Stored
attributes are configured values (keys, assets, severities), references and the
facts a transition records; lifecycle timestamps are never stored, they are the
``occurred_at`` of recorded transitions. Two attributes are inputs, not outcomes:
a threat's ``planned_onset_at`` (the configured true onset, ground truth) and a
vulnerability's ``sla_due_at`` (its discovery time plus the SLA of its severity).

A detection's ``threat_id`` is simulation provenance: the ground-truth cause of the
observation, ``None`` for a benign alert. No guard and no triage decision reads it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from sose.domain.entity import Entity
from sose.domain.registry import DomainRegistry, EntityType

from . import vocabulary as v
from .statecharts import (
    ControlTestChart,
    DetectionChart,
    IncidentChart,
    ThreatChart,
    VulnerabilityChart,
)

Check = Callable[[object], bool]


class SecurityEntityError(ValueError):
    """A Security Operations entity has an unknown type or a bad attribute."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _optional_text(value: object) -> bool:
    return value is None or _text(value)


def _count(value: object) -> bool:
    return type(value) is int and value >= 0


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
    v.THREAT: {**_OWNER, "ordinal": _count, "asset": _text, "technique": _text,
               "planned_onset_at": _instant},
    v.DETECTION: {**_OWNER, "ordinal": _count, "source": _one_of(v.DETECTION_SOURCES),
                  "asset": _text, "signal": _text, "threat_id": _optional_text},
    v.INCIDENT: {**_OWNER, "detection_id": _text, "threat_id": _optional_text, "asset": _text},
    v.VULNERABILITY: {**_OWNER, "ordinal": _count, "asset": _text,
                      "severity": _one_of(v.SEVERITIES), "sla_due_at": _instant},
    v.CONTROL: {**_OWNER, "key": _text, "family": _text},
    v.CONTROL_TEST: {**_OWNER, "ordinal": _count, "control_id": _text,
                     "scheduled_at": _instant},
}
STATES: Mapping[str, tuple[str, ...]] = {
    v.THREAT: v.THREAT_STATES, v.DETECTION: v.DETECTION_STATES, v.INCIDENT: v.INCIDENT_STATES,
    v.VULNERABILITY: v.VULNERABILITY_STATES, v.CONTROL: ("",),
    v.CONTROL_TEST: v.CONTROL_TEST_STATES,
}
INITIAL_STATES: Mapping[str, str] = {name: states[0] for name, states in STATES.items()}


@dataclass(slots=True)
class SecurityThreat(Entity):
    entity_type: str = v.THREAT


@dataclass(slots=True)
class SecurityDetection(Entity):
    entity_type: str = v.DETECTION


@dataclass(slots=True)
class SecurityIncident(Entity):
    entity_type: str = v.INCIDENT


@dataclass(slots=True)
class SecurityVulnerability(Entity):
    entity_type: str = v.VULNERABILITY


@dataclass(slots=True)
class SecurityControl(Entity):
    entity_type: str = v.CONTROL


@dataclass(slots=True)
class SecurityControlTest(Entity):
    entity_type: str = v.CONTROL_TEST


ENTITY_CLASSES: Mapping[str, type[Entity]] = {
    v.THREAT: SecurityThreat, v.DETECTION: SecurityDetection, v.INCIDENT: SecurityIncident,
    v.VULNERABILITY: SecurityVulnerability, v.CONTROL: SecurityControl,
    v.CONTROL_TEST: SecurityControlTest,
}
CHARTS = {v.THREAT: ThreatChart, v.DETECTION: DetectionChart, v.INCIDENT: IncidentChart,
          v.VULNERABILITY: VulnerabilityChart, v.CONTROL_TEST: ControlTestChart}
ENTITY_TYPES = tuple(EntityType(name, CHARTS[name]) for name in v.LIFECYCLE_TYPES)


def build_registry() -> DomainRegistry:
    """The chart registry of the five lifecycle entity types."""
    registry = DomainRegistry()
    for entity_type in ENTITY_TYPES:
        registry.register(entity_type)
    return registry


def validate_entity(entity: Entity) -> Entity:
    """Check the type, state and attributes of a Security entity; return it unchanged."""
    schema = SCHEMAS.get(entity.entity_type)
    if schema is None:
        raise SecurityEntityError(f"{entity.entity_type!r} is not a Security Operations entity type")
    if entity.state not in STATES[entity.entity_type]:
        raise SecurityEntityError(f"{entity.entity_type} {entity.id} has state {entity.state!r}")
    bad = sorted(name for name, check in schema.items() if not check(entity.attributes.get(name)))
    if bad:
        raise SecurityEntityError(f"{entity.entity_type} {entity.id} has bad attributes {bad}")
    return entity


def new_entity(entity_type: str, entity_id: str, attributes: dict[str, object],
               at: datetime) -> Entity:
    """A validated entity in its initial state, created at logical time ``at``."""
    entity = ENTITY_CLASSES[entity_type](
        id=entity_id, state=INITIAL_STATES[entity_type], attributes=attributes,
        created_at=at, updated_at=at,
    )
    return validate_entity(entity)
