"""``entity`` and ``state_entry`` datasets of one run (#751; contract sections 5, 6)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Sequence

from sose.core.events import DomainEvent
from sose.domain.entity import Entity
from sose.export import Column, DatasetSchema

from .attributes import attribute_columns, export_value
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource


def _column(name: str, column_type: str, source: str, *, role: str = "authoritative",
            derivation: str | None = None) -> Column:
    return Column(name=name, type=column_type, nullable=False, role=role, source=source,
                  derivation=derivation)


_ENTITY_HEAD = (
    RUN_ID,
    _column("entity_id", "string", "entity.id", role="identity"),
    _column("state", "string", "entity.state"),
    _column("version", "integer", "entity.version"),
    _column("created_at", "timestamp", "entity.created_at"),
    _column("updated_at", "timestamp", "entity.updated_at"),
)

_PRODUCER_COLUMNS = frozenset({RUN_ID.name, BATCH_ID.name})
_SELECTED = "of the selected entity.state_transition event"
_STATE_ENTRY_COLUMNS = (
    RUN_ID,
    _column("entity_id", "string", "event.entity_id", role="identity"),
    _column("state", "string", "event.payload.to_state", role="identity"),
    _column("entry_ordinal", "integer", "event", role="identity",
            derivation="count of earlier entries into the same state by the same entity, "
                       "plus one, in (tick, event log) order"),
    _column("entered_at", "timestamp", "event.occurred_at", role="derived",
            derivation=f"occurred_at {_SELECTED}"),
    _column("entered_tick", "integer", "event.tick", role="derived",
            derivation=f"tick {_SELECTED}"),
    _column("from_state", "string", "event.payload.from_state", role="derived",
            derivation=f"from_state {_SELECTED}"),
    _column("trigger", "string", "event.payload.trigger", role="derived",
            derivation=f"trigger {_SELECTED}"),
    _column("source_event_id", "string", "event.event_id", role="derived",
            derivation=f"event_id {_SELECTED}"),
    BATCH_ID,
)


def _cells(label: str, columns: Sequence[Column], values: dict[str, object]) -> dict[str, object]:
    return {column.name: export_value(f"{label}.{column.name}", column, values.get(column.name))
            for column in columns if column.name not in _PRODUCER_COLUMNS}


def _entity_row(entity: Entity, columns: Sequence[Column]) -> dict[str, object]:
    values = {**entity.attributes, "entity_id": entity.id, "state": entity.state,
              "version": entity.version, "created_at": entity.created_at,
              "updated_at": entity.updated_at}
    return _cells(f"entity.{entity.entity_type}[{entity.id}]", columns, values)


def entity_dataset(entity_type: str, entities: Sequence[Entity],
                   source: ExportSource) -> BuiltDataset:
    """Snapshot of the run's committed entities of one type at the cut."""
    columns = (*_ENTITY_HEAD, *attribute_columns(entity_type, entities, source.attribute_columns),
               BATCH_ID)
    schema = DatasetSchema(name=f"entity.{entity_type}", kind="entity", entity_type=entity_type,
                           schema_version=SCHEMA_VERSION, row_key=("run_id", "entity_id"),
                           columns=columns)
    return BuiltDataset(schema, tuple(_entity_row(entity, columns) for entity in entities))


def _state_entry_rows(transitions: Sequence[DomainEvent]) -> Iterator[dict[str, object]]:
    entries: Counter[tuple[str, object]] = Counter()
    for event in transitions:
        state = event.payload.get("to_state")
        entries[(event.entity_id, state)] += 1
        values = {"entity_id": event.entity_id, "state": state,
                  "entry_ordinal": entries[(event.entity_id, state)],
                  "entered_at": event.occurred_at, "entered_tick": event.tick,
                  "from_state": event.payload.get("from_state"),
                  "trigger": event.payload.get("trigger"), "source_event_id": event.event_id}
        yield _cells(f"state_entry.{event.entity_type}[{event.event_id}]",
                     _STATE_ENTRY_COLUMNS, values)


def state_entry_dataset(entity_type: str, source: ExportSource) -> BuiltDataset:
    """One row per transition into a state; the initial state has no row."""
    schema = DatasetSchema(name=f"state_entry.{entity_type}", kind="state_entry",
                           entity_type=entity_type, schema_version=SCHEMA_VERSION,
                           row_key=("run_id", "entity_id", "state", "entry_ordinal"),
                           columns=_STATE_ENTRY_COLUMNS)
    rows = tuple(_state_entry_rows(source.records.transitions_of(entity_type)))
    return BuiltDataset(schema, rows)


def entity_and_state_entry_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """Both datasets for every entity type the run's transitions name."""
    for entity_type, entities in source.records.entities.items():
        yield entity_dataset(entity_type, entities, source)
        yield state_entry_dataset(entity_type, source)
