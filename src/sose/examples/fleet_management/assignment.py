"""Assignment records and their temporal history (#764).

An assignment authorizes one driver to operate one vehicle during the half-open
interval ``[valid_from, valid_to)`` (specification, sections 4.5 and 8.2). It is a
``fleet_assignment`` entity whose lifecycle is ``statecharts.AssignmentChart``; this
module holds the typed entity, its validation, the interval rules and the read side.
Changes go through ``assignment_lifecycle``, never through this module.

Two time axes are kept apart (``assignment-history.md``, section 3):

- **effective time:** ``valid_from`` (configured at creation) and ``valid_to`` (set
  once, by the ``end`` transition);
- **recording time:** the logical instant the assignment was recorded
  (``created_at``) and the ``occurred_at`` of each of its ``entity.state_transition``
  events.

Nothing is overwritten: ``valid_to`` goes from ``null`` to a value once, and a
terminal state is never left. ``history(..., known_at=r)`` therefore rebuilds what
was known at any recording instant ``r``, and ``effective_at`` what was in force at
any effective instant, as known then.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, ClassVar

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from . import identity
from .entities import _OWNED, Check, FleetEntity, FleetEntityError, _check_attributes, _identifier
from .statecharts import ASSIGNMENT_STATES

ASSIGNMENT_TYPE = "fleet_assignment"
TRANSITION_EVENT = "entity.state_transition"
# States whose interval is occupied: everything but a cancelled assignment, which
# never took effect. Exclusivity (FLEET-X1, FLEET-X2) is checked over these.
STANDING_STATES = frozenset({"scheduled", "active", "ended"})
# The chart is acyclic: the furthest state reached is the current one.
_RANK = {"scheduled": 0, "active": 1, "ended": 2, "cancelled": 2}


class FleetAssignmentError(FleetEntityError):
    """An assignment is invalid, conflicts with another one, or cannot change now."""


def parse_instant(value: object) -> datetime | None:
    """A timezone-aware ISO-8601 instant, or ``None`` when ``value`` is not one."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _instant(value: object) -> bool:
    return parse_instant(value) is not None


def _open_or_instant(value: object) -> bool:
    return value is None or _instant(value)


@dataclass(frozen=True, slots=True)
class Interval:
    """A half-open interval ``[start, end)``; ``end is None`` means open."""

    start: datetime
    end: datetime | None = None

    def overlaps(self, other: Interval) -> bool:
        """Whether some instant is in both. Coincident boundaries do not overlap."""
        return ((other.end is None or self.start < other.end)
                and (self.end is None or other.start < self.end))

    def contains(self, at: datetime) -> bool:
        return self.start <= at and (self.end is None or at < self.end)


@dataclass(slots=True)
class FleetAssignment(FleetEntity):
    """One driver on one vehicle for an interval (specification 4.5)."""

    entity_type: str = ASSIGNMENT_TYPE
    SCHEMA: ClassVar[Mapping[str, Check]] = {
        **_OWNED, "vehicle_id": _identifier, "driver_id": _identifier,
        "valid_from": _instant, "valid_to": _open_or_instant, "transferred_from": _identifier,
    }
    OPTIONAL: ClassVar[frozenset[str]] = frozenset({"transferred_from"})

    @property
    def vehicle_id(self) -> str:
        return self.attributes["vehicle_id"]

    @property
    def driver_id(self) -> str:
        return self.attributes["driver_id"]

    @property
    def valid_from(self) -> datetime:
        return datetime.fromisoformat(self.attributes["valid_from"])

    @property
    def valid_to(self) -> datetime | None:
        value = self.attributes["valid_to"]
        return None if value is None else datetime.fromisoformat(value)

    @property
    def transferred_from(self) -> str | None:
        return self.attributes.get("transferred_from")

    @property
    def interval(self) -> Interval:
        return Interval(self.valid_from, self.valid_to)


def as_assignment(entity: Entity) -> FleetAssignment:
    """The typed assignment of ``entity``, as stored by any persistence adapter."""
    if entity.entity_type != ASSIGNMENT_TYPE:
        raise FleetAssignmentError(f"{entity.entity_type!r} is not {ASSIGNMENT_TYPE}")
    if type(entity) is FleetAssignment:
        return entity
    return FleetAssignment(**{field.name: getattr(entity, field.name) for field in fields(Entity)})


def validate_assignment(entity: Entity) -> FleetAssignment:
    """Check attributes, state, identity and FLEET-T1 of one assignment; return it typed."""
    typed = as_assignment(entity)
    try:
        _check_attributes(typed)
    except FleetEntityError as exc:
        raise FleetAssignmentError(str(exc)) from exc
    name = f"{ASSIGNMENT_TYPE} {typed.id}"
    if typed.state not in ASSIGNMENT_STATES:
        raise FleetAssignmentError(f"{name}: {typed.state!r} is not an assignment state")
    if typed.id != identity.assignment_id(typed.tenant_id, typed.ordinal):
        raise FleetAssignmentError(f"{name}: id does not recompute from its tenant and ordinal")
    if (typed.valid_to is not None) != (typed.state == "ended"):
        raise FleetAssignmentError(f"{name}: valid_to is set exactly when the assignment ended")
    if typed.valid_to is not None and not typed.valid_from < typed.valid_to:
        raise FleetAssignmentError(f"{name}: valid_from must be before valid_to (FLEET-T1)")
    return typed


# --- read side ----------------------------------------------------------------------


def assignments(persistence: Any, tenant: str, *, vehicle_id: str | None = None,
                driver_id: str | None = None) -> tuple[FleetAssignment, ...]:
    """The current records of a tenant's assignments, by ``(valid_from, ordinal)``."""
    persistence = entity_reads_of(persistence)
    found = (as_assignment(entity) for entity in persistence.entities()
             if entity.entity_type == ASSIGNMENT_TYPE
             and entity.attributes.get("tenant_id") == tenant)
    return tuple(sorted(
        (item for item in found
         if vehicle_id in (None, item.vehicle_id) and driver_id in (None, item.driver_id)),
        key=lambda item: (item.valid_from, item.ordinal),
    ))


def conflicts(persistence: Any, candidate: FleetAssignment) -> tuple[FleetAssignment, ...]:
    """Standing assignments that share the vehicle (FLEET-X1) or the driver (FLEET-X2)
    of ``candidate`` and overlap its interval."""
    return tuple(
        other for other in assignments(persistence, candidate.tenant_id)
        if other.id != candidate.id and other.state in STANDING_STATES
        and (other.vehicle_id == candidate.vehicle_id or other.driver_id == candidate.driver_id)
        and other.interval.overlaps(candidate.interval)
    )


def active_assignment(persistence: Any, vehicle: Entity) -> FleetAssignment | None:
    """The active assignment of ``vehicle``, if any (at most one, FLEET-X1)."""
    active = [item for item in assignments(persistence, vehicle.attributes["tenant_id"],
                                           vehicle_id=vehicle.id) if item.state == "active"]
    return active[0] if active else None


def assignment_open(persistence: Any, vehicle: Entity) -> bool:
    """The ``assignment_open`` guard input of every vehicle event (#765 seam)."""
    return active_assignment(persistence, vehicle) is not None


@dataclass(frozen=True, slots=True)
class AssignmentFact:
    """One assignment as it was known at a recording instant.

    ``valid_from`` / ``valid_to`` are effective time; ``recorded_at`` (creation),
    ``activated_at`` and ``closed_at`` (end or cancellation) are recording time, the
    ``occurred_at`` of the record and of its transitions. ``None`` means not known yet.
    """

    assignment_id: str
    tenant_id: str
    vehicle_id: str
    driver_id: str
    state: str
    valid_from: datetime
    valid_to: datetime | None
    recorded_at: datetime
    activated_at: datetime | None
    closed_at: datetime | None
    transferred_from: str | None

    @property
    def interval(self) -> Interval:
        return Interval(self.valid_from, self.valid_to)


def history(persistence: Any, tenant: str, *, known_at: datetime | None = None,
            vehicle_id: str | None = None, driver_id: str | None = None
            ) -> tuple[AssignmentFact, ...]:
    """A tenant's assignments as known at recording instant ``known_at`` (default: now).

    Rebuilt from the stored records and their transition events only: an assignment
    recorded after ``known_at`` is absent, and a transition recorded after it has not
    happened yet. Ordered by ``(valid_from, assignment_id)``.
    """
    recorded = _transitions(persistence)
    facts = (
        _fact(item, recorded.get(item.id, ()), known_at)
        for item in assignments(persistence, tenant, vehicle_id=vehicle_id, driver_id=driver_id)
        if known_at is None or item.created_at <= known_at
    )
    return tuple(sorted(facts, key=lambda fact: (fact.valid_from, fact.assignment_id)))


def effective_at(persistence: Any, tenant: str, at: datetime, *,
                 known_at: datetime | None = None, vehicle_id: str | None = None,
                 driver_id: str | None = None) -> tuple[AssignmentFact, ...]:
    """The assignments in force at effective instant ``at``, as known at ``known_at``.

    Only assignments that were activated count: a scheduled one has not taken effect
    and a cancelled one never did.
    """
    return tuple(
        fact for fact in history(persistence, tenant, known_at=known_at,
                                 vehicle_id=vehicle_id, driver_id=driver_id)
        if fact.state in {"active", "ended"} and fact.interval.contains(at)
    )


def _transitions(persistence: Any) -> dict[str, list[tuple[datetime, str]]]:
    recorded: dict[str, list[tuple[datetime, str]]] = {}
    for event in persistence.events():
        if event.name == TRANSITION_EVENT and event.entity_type == ASSIGNMENT_TYPE:
            recorded.setdefault(event.entity_id, []).append(
                (event.occurred_at, event.payload["to_state"]))
    return recorded


def _fact(item: FleetAssignment, transitions: Iterable[tuple[datetime, str]],
          known_at: datetime | None) -> AssignmentFact:
    known = {state: at for at, state in transitions if known_at is None or at <= known_at}
    state = max(known, key=_RANK.__getitem__, default="scheduled")
    closed = known.get("ended", known.get("cancelled"))
    return AssignmentFact(
        assignment_id=item.id, tenant_id=item.tenant_id, vehicle_id=item.vehicle_id,
        driver_id=item.driver_id, state=state, valid_from=item.valid_from,
        valid_to=item.valid_to if state == "ended" else None,
        recorded_at=item.created_at, activated_at=known.get("active"), closed_at=closed,
        transferred_from=item.transferred_from,
    )
