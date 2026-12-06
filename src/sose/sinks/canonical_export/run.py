"""Select one run's records by owner-qualified evidence (contract sections 2, 6, 12).

A run is the history of one job, identified by its owner. Entities carry no
owner, so an entity belongs to the run only when an ``entity.state_transition``
event written by the run's owner names it. Nothing is read as "every entity in
the store". Entity types prefixed ``sose.`` are runtime-internal and skipped.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Protocol

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.export import ExportContractError
from sose.export.schema import RESERVED_ENTITY_TYPE_PREFIX
from sose.jobs.model import SimulationJobState

TRANSITION = "entity.state_transition"


class EntityReader(Protocol):
    def entity(self, entity_type: str, entity_id: str) -> Entity | None: ...


@dataclass(frozen=True, slots=True)
class RunRecords:
    """The owner's transitions and the entities they name, at the job's cut."""

    owner_id: str
    # The owner's transitions in (tick, event log) order, with their log positions.
    transitions: tuple[tuple[int, DomainEvent], ...]
    # Exported entities by entity type, each tuple sorted by entity id.
    entities: dict[str, tuple[Entity, ...]]

    @property
    def source_event_offsets(self) -> dict[str, int]:
        """The ``{from, to}`` log range holding the owner's transitions (provenance)."""
        if not self.transitions:
            return {"from": 0, "to": 0}
        positions = [position for position, _ in self.transitions]
        return {"from": min(positions), "to": max(positions) + 1}

    def transitions_of(self, entity_type: str) -> tuple[DomainEvent, ...]:
        return tuple(event for _, event in self.transitions if event.entity_type == entity_type)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def require_committed_cut(state: SimulationJobState | None) -> SimulationJobState:
    """The job must rest between triggers, so ``next_tick`` names a committed cut."""
    if state is None:
        raise ExportContractError("job is not initialized; there is no cut to export")
    active = (state.active_trigger_id, state.active_batch_trigger_id)
    if state.phase != "idle" or any(trigger is not None for trigger in active):
        raise ExportContractError(
            f"job {state.job_id} has an unfinished trigger; export a committed cut only"
        )
    return state


def _exported(event: DomainEvent) -> bool:
    return event.name == TRANSITION and not event.entity_type.startswith(RESERVED_ENTITY_TYPE_PREFIX)


def _owner_transitions(events, owner_id: str) -> list[tuple[int, DomainEvent]]:
    owned = [(position, event) for position, event in enumerate(events)
             if event.owner_id == owner_id and _exported(event)]
    for _, event in owned:
        if event.tick is None:
            raise ExportContractError(f"transition {event.event_id} has no tick")
    return sorted(owned, key=lambda item: (item[1].tick, item[0]))


def _refuse_shared_entities(events, owner_id: str, refs: set[tuple[str, str]]) -> None:
    """An entity another owner also transitioned cannot be attributed to this run."""
    for event in events:
        if event.owner_id != owner_id and _exported(event) and (
            (event.entity_type, event.entity_id) in refs
        ):
            raise ExportContractError(
                f"entity {event.entity_type}/{event.entity_id} has transitions of another "
                f"owner ({event.owner_id!r}); it cannot be attributed to run owner {owner_id!r}"
            )


def _load_entities(reader: EntityReader, refs: set[tuple[str, str]]) -> dict[str, tuple[Entity, ...]]:
    by_type: dict[str, list[Entity]] = defaultdict(list)
    for entity_type, entity_id in sorted(refs):
        entity = reader.entity(entity_type, entity_id)
        if entity is None:
            raise ExportContractError(f"transition names a missing entity {entity_type}/{entity_id}")
        by_type[entity_type].append(entity)
    return {entity_type: tuple(entities) for entity_type, entities in sorted(by_type.items())}


def select_run(events, reader: EntityReader, *, owner_id: str) -> RunRecords:
    """The records of the run written by ``owner_id``."""
    events = tuple(events)
    transitions = _owner_transitions(events, owner_id)
    refs = {(event.entity_type, event.entity_id) for _, event in transitions}
    _refuse_shared_entities(events, owner_id, refs)
    return RunRecords(owner_id=owner_id, transitions=tuple(transitions),
                      entities=_load_entities(reader, refs))
