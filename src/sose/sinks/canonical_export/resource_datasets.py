"""``resource_interval`` datasets of one run (#752; contract sections 5, 6).

The durable resource queue (``sose.core.resources``) keeps current state only: a
``ResourceDemand`` while a request waits, a ``ResourceReservation`` from the grant
until the effective release deletes it, and a ``ResourceReleaseIntent`` between
the release's first commit and that deletion. A cut therefore holds the run's
waiting requests and the reservations it still occupies; released reservations
have no row here. Their closed intervals, and the request time of a granted
request, are in ``resource_occupancy`` (#838, ``occupancy_datasets``).

Rules (issue #752, section 11):

- a record belongs to the run only when its ``owner_id`` is the job's. Records
  with another owner, or none, are never attributed to this run;
- a waiting request is never occupancy: its row has no ``interval_start``;
- the occupancy interval starts at the grant (``acquired_at``). A release intent
  never ends it: ``interval_end`` is the effective release, which the queue does
  not persist, so it is null;
- one row per reservation identity: a retried request or a rebuilt backend
  reuses the same deterministic ``reservation_id`` and adds no row.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator

from sose.core.identity import deterministic_id
from sose.export import Column, DatasetSchema, ExportContractError

from .attributes import export_value
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource

KIND = "resource_interval"
WAITING, OCCUPYING = "waiting", "occupying"


def _column(name: str, column_type: str, source: str, *, role: str = "authoritative",
            nullable: bool = False, derivation: str | None = None) -> Column:
    return Column(name=name, type=column_type, nullable=nullable, role=role, source=source,
                  derivation=derivation)


COLUMNS = (
    RUN_ID,
    _column("reservation_id", "string", "resource.reservation", role="identity",
            derivation="reservation_id of the durable reservation; for a request still "
                       "waiting, the id its grant will carry: deterministic_id("
                       "'resource-reservation', resource_name, request_id)"),
    _column("request_id", "string", "resource.request_id"),
    _column("owner_id", "string", "resource.owner_id"),
    _column("sequence", "integer", "resource.sequence"),
    _column("capacity", "integer", "resource.definition.capacity"),
    _column("priority", "integer", "resource.demand.priority", nullable=True),
    _column("requested_at", "timestamp", "resource.demand.requested_at", nullable=True),
    _column("acquired_at", "timestamp", "resource.reservation.acquired_at", nullable=True),
    _column("release_requested_at", "timestamp", "resource.release_intent.requested_at",
            nullable=True),
    _column("phase", "string", "resource.queue", role="derived",
            derivation="'waiting' when the request is a durable demand, 'occupying' when it "
                       "is a durable reservation, with or without a release intent"),
    _column("interval_start", "timestamp", "resource.reservation.acquired_at",
            role="projected", nullable=True,
            derivation="acquired_at (the grant) of an occupying row; null while waiting: "
                       "a wait is never occupancy"),
    _column("interval_end", "timestamp", "resource.reservation", role="projected",
            nullable=True,
            derivation="the effective release; null because the queue deletes the "
                       "reservation on release and keeps no release time, so a row "
                       "present at the cut is open at the cut. release_requested_at is "
                       "an intent and never ends the interval"),
    BATCH_ID,
)
_PRODUCED = frozenset({RUN_ID.name, BATCH_ID.name})


def reservation_id_for(resource_name: str, request_id: str) -> str:
    """The id ``DurableResourceManager.commit_grant`` gives the request's reservation."""
    return deterministic_id("resource-reservation", resource_name, request_id)


def _row(resource: str, values: dict[str, object]) -> dict[str, object]:
    label = f"{KIND}.{resource}[{values['reservation_id']}]"
    return {column.name: export_value(f"{label}.{column.name}", column,
                                      values.get(column.name))
            for column in COLUMNS if column.name not in _PRODUCED}


def _waiting(demand, capacity: int) -> dict[str, object]:
    return {"reservation_id": reservation_id_for(demand.resource_name, demand.request_id),
            "request_id": demand.request_id, "owner_id": demand.owner_id,
            "sequence": demand.sequence, "capacity": capacity, "priority": demand.priority,
            "requested_at": demand.requested_at, "phase": WAITING}


def _occupying(reservation, capacity: int, intent) -> dict[str, object]:
    return {"reservation_id": reservation.reservation_id,
            "request_id": reservation.request_id, "owner_id": reservation.owner_id,
            "sequence": reservation.sequence, "capacity": capacity,
            "acquired_at": reservation.acquired_at,
            "release_requested_at": None if intent is None else intent.requested_at,
            "phase": OCCUPYING, "interval_start": reservation.acquired_at}


def resource_file_name(name: str) -> str:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ExportContractError(f"resource name {name!r} cannot name a dataset file")
    return name


def capacities_of(persistence) -> dict[str, int]:
    return {definition.name: definition.capacity
            for definition in persistence.resource_definitions()}


def capacity_of(capacities: dict[str, int], name: str) -> int:
    if name not in capacities:
        raise ExportContractError(f"resource {name!r} has records but no definition")
    return capacities[name]


def resource_rows(persistence, owner_id: str) -> dict[str, list[dict[str, object]]]:
    """The owner's waiting and occupying requests, by resource name."""
    capacities = capacities_of(persistence)
    intents = {intent.reservation_id: intent
               for intent in persistence.resource_release_intents()
               if intent.owner_id == owner_id}
    rows: dict[str, list[dict[str, object]]] = defaultdict(list)
    for demand in persistence.resource_demands():
        if demand.owner_id == owner_id:
            name = resource_file_name(demand.resource_name)
            rows[name].append(_row(name, _waiting(demand, capacity_of(capacities, name))))
    for reservation in persistence.resource_reservations():
        if reservation.owner_id == owner_id:
            name = resource_file_name(reservation.resource_name)
            values = _occupying(reservation, capacity_of(capacities, name),
                                intents.get(reservation.reservation_id))
            rows[name].append(_row(name, values))
    return rows


def resource_interval_dataset(resource: str, rows) -> BuiltDataset:
    schema = DatasetSchema(name=f"{KIND}.{resource}", kind=KIND, entity_type=resource,
                           schema_version=SCHEMA_VERSION, row_key=("run_id", "reservation_id"),
                           columns=COLUMNS)
    return BuiltDataset(schema, tuple(rows))


def resource_interval_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """One dataset per resource on which the run has a waiting or occupying request."""
    for resource, rows in sorted(resource_rows(source.persistence, source.records.owner_id).items()):
        yield resource_interval_dataset(resource, rows)
