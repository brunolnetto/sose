"""Read model over the persisted workforce record (#734): entities and transition times.

Every timestamp here is SOSE logical time read from persisted records: an
entity's ``created_at`` (the arrival of an application, the opening of a
requisition, the hire of an employee, the start of an absence) or the
``occurred_at`` of an ``entity.state_transition`` event. Nothing is read from
configuration, and no attribute that names an outcome is used.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.persistence.base import Persistence

from .entities import ABSENCE, APPLICATION, EMPLOYEE, OFFER, REQUISITION, SEPARATION

TRANSITION = "entity.state_transition"
DOMAIN_TYPES = frozenset({REQUISITION, APPLICATION, OFFER, EMPLOYEE, ABSENCE, SEPARATION})


@dataclass(frozen=True, slots=True)
class Transition:
    occurred_at: datetime
    trigger: str
    from_state: str
    to_state: str


@dataclass(frozen=True, slots=True)
class Record:
    """One entity with its creation time and its ordered transitions."""

    entity_id: str
    entity_type: str
    state: str
    created_at: datetime
    attributes: dict
    transitions: tuple[Transition, ...] = ()

    def first(self, trigger: str) -> datetime | None:
        """Time of the first transition fired by ``trigger``, if any."""
        return next((t.occurred_at for t in self.transitions if t.trigger == trigger), None)

    def entered(self, state: str) -> datetime | None:
        """Time the entity first entered ``state`` by a transition, if it did."""
        return next((t.occurred_at for t in self.transitions if t.to_state == state), None)


@dataclass(frozen=True, slots=True)
class WorkforceHistory:
    records: dict[str, tuple[Record, ...]] = field(default_factory=dict)

    def of(self, entity_type: str) -> tuple[Record, ...]:
        return self.records.get(entity_type, ())


def load_history(persistence: Persistence, *, owner_id: str | None = None) -> WorkforceHistory:
    """Every workforce entity of the store with its transitions, ordered by time."""
    persistence = entity_reads_of(persistence)
    transitions: dict[tuple[str, str], list[Transition]] = defaultdict(list)
    for event in persistence.events():
        if event.name != TRANSITION or event.entity_type not in DOMAIN_TYPES:
            continue
        if owner_id is not None and event.owner_id != owner_id:
            continue
        transitions[(event.entity_type, event.entity_id)].append(Transition(
            event.occurred_at, str(event.payload["trigger"]),
            str(event.payload["from_state"]), str(event.payload["to_state"]),
        ))
    grouped: dict[str, list[Record]] = defaultdict(list)
    for entity in persistence.entities():
        if entity.entity_type not in DOMAIN_TYPES:
            continue
        own = sorted(transitions.get((entity.entity_type, entity.id), ()),
                     key=lambda item: item.occurred_at)
        grouped[entity.entity_type].append(Record(
            entity.id, entity.entity_type, entity.state, entity.created_at,
            dict(entity.attributes), tuple(own),
        ))
    return WorkforceHistory({
        entity_type: tuple(sorted(records, key=lambda record: (record.created_at,
                                                               record.entity_id)))
        for entity_type, records in grouped.items()
    })
