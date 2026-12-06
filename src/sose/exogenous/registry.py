"""Durable, immutable series versions (contract section 4).

A series version is stored as a ``sose.exogenous_series`` entity in the owner's
unit of work. Its identity is ``deterministic_id`` over owner, series name,
contract major and version, so:

- recording the same version again with the same content is a no-op (retry and
  restart safe); other content under that version is a conflict, never an
  overwrite: a configured target or market value cannot change retroactively;
- version ``n > 1`` needs version ``n - 1`` recorded first, with the same kind,
  unit, granularity and dimensions, and an ``ingested_on`` no earlier than its
  predecessor's. Earlier versions stay readable, so a result keeps the version
  it was computed from.

``sose.``-prefixed entity types are runtime bookkeeping and are not exported by
the canonical export v1 (ADR-0013 §7); the consumer reads series through the
``sose.exogenous_inputs`` document.
"""

from __future__ import annotations

from datetime import datetime

from statemachine import State, StateChart

from sose.core.identity import deterministic_id
from sose.domain.entity import Entity
from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

from .contract import CONTRACT_MAJOR, InputSeries
from .errors import ExogenousConflictError

SERIES_TYPE = "sose.exogenous_series"


@probabilistic_transitions({}, excluded_events={"close"})
class ExogenousSeriesChart(StateChart):
    """Bookkeeping only: a recorded series version never transitions after it is written."""

    recorded = State(initial=True)
    closed = State(final=True)
    close = recorded.to(closed)


def register_exogenous_types(registry) -> None:
    entity_type = EntityType(SERIES_TYPE, ExogenousSeriesChart)
    if not registry.supports(entity_type.name):
        registry.register(entity_type)


def version_id(owner_id: str, name: str, version: int) -> str:
    return deterministic_id("sose.exogenous.series_version", owner_id, name, CONTRACT_MAJOR,
                            version)


def _identity(series: InputSeries) -> tuple:
    return series.kind, series.unit, series.granularity, dict(series.dimensions)


def _check_successor(previous: InputSeries, series: InputSeries) -> None:
    if _identity(previous) != _identity(series):
        raise ExogenousConflictError(
            f"{series.name} v{series.version} changes kind, unit, granularity or dimensions of "
            f"v{previous.version}; declare a new series instead")
    if series.provenance.ingested_on < previous.provenance.ingested_on:
        raise ExogenousConflictError(
            f"{series.name} v{series.version} was ingested before v{previous.version}")


def record(uow, series: InputSeries, *, owner_id: str, at: datetime) -> InputSeries:
    """Store one series version inside the caller's owner transaction."""
    if not owner_id.strip():
        raise ExogenousConflictError("owner_id is required")
    attributes = {"owner_id": owner_id, "series": series.to_dict()}
    entity_id = version_id(owner_id, series.name, series.version)
    existing = uow.get_entity(SERIES_TYPE, entity_id)
    if existing is not None:
        if existing.attributes != attributes:
            raise ExogenousConflictError(
                f"{series.name} v{series.version} is recorded with other content; "
                "publish a new version instead")
        return series
    if series.version > 1:
        previous = get(uow, owner_id=owner_id, name=series.name, version=series.version - 1)
        if previous is None:
            raise ExogenousConflictError(
                f"{series.name} v{series.version - 1} must be recorded before v{series.version}")
        _check_successor(previous, series)
    uow.save_entity(Entity(id=entity_id, entity_type=SERIES_TYPE, state="recorded",
                           attributes=attributes, created_at=at, updated_at=at))
    return series


def _read(reader, entity_id: str) -> Entity | None:
    getter = getattr(reader, "get_entity", None) or reader.entity
    return getter(SERIES_TYPE, entity_id)


def get(reader, *, owner_id: str, name: str, version: int) -> InputSeries | None:
    """Read one version from a unit of work or a persistence; validates it on read."""
    entity = _read(reader, version_id(owner_id, name, version))
    return None if entity is None else InputSeries.from_dict(entity.attributes["series"])


def versions(reader, *, owner_id: str, name: str) -> tuple[InputSeries, ...]:
    """Every recorded version of one series of one owner, oldest first."""
    found = [InputSeries.from_dict(entity.attributes["series"]) for entity in reader.entities()
             if entity.entity_type == SERIES_TYPE and entity.attributes["owner_id"] == owner_id
             and entity.attributes["series"]["name"] == name]
    return tuple(sorted(found, key=lambda series: series.version))


def latest(reader, *, owner_id: str, name: str) -> InputSeries | None:
    """The highest recorded version, or ``None``. Results pin the version they used."""
    found = versions(reader, owner_id=owner_id, name=name)
    return found[-1] if found else None
