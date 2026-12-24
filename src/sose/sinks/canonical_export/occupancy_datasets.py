"""``resource_occupancy`` datasets of one run (#838; contract sections 6, 9).

``resource_interval`` (#752) shows the queue at the cut: waiting requests and the
reservations still held. The queue deletes a demand at its grant and a
reservation at its effective release, so that dataset cannot close an interval
or give a granted request's wait. ``ResourceOccupancy`` (``sose.core.
resource_history``) keeps both for owner-stamped grants, and this dataset copies
it: one row per grant of the run, still occupying at the cut or released.

Rules (issue #838, the #752 guardrails):

- a record belongs to the run only when its ``owner_id`` is the job's;
- the wait is ``[requested_at, acquired_at)``, occupancy is ``[interval_start,
  interval_end)``; neither is computed here;
- a release intent is never a release: ``released_at`` comes only from the
  record the effective release closed, in the transaction that deleted the
  reservation;
- one row per grant, keyed by ``occupancy_id`` (the reservation identity and
  its grant ordinal): a retry, a rebuild or a restart reuses the reservation
  and adds no grant, so they add no row. A request id requested again after its
  release is a new grant, with the next ordinal;
- the occupancies must agree with the queue at the cut: an open occupancy names
  a held reservation, and no reservation has two open occupancies.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator

from sose.core.capability import supports
from sose.export import Column, DatasetSchema, ExportContractError
from sose.persistence.base import OccupancyHistoryReads

from .attributes import export_value
from .resource_datasets import capacities_of, capacity_of, resource_file_name
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource

KIND = "resource_occupancy"
OCCUPYING, RELEASED = "occupying", "released"
SOURCE = "resource.occupancy"


def _column(name: str, column_type: str, *, source: str = SOURCE, role: str = "authoritative",
            nullable: bool = False, derivation: str | None = None) -> Column:
    return Column(name=name, type=column_type, nullable=nullable, role=role, source=source,
                  derivation=derivation)


COLUMNS = (
    RUN_ID,
    _column("occupancy_id", "string", role="identity",
            derivation="deterministic_id('resource-occupancy', reservation_id, "
                       "grant_ordinal)"),
    _column("reservation_id", "string"),
    _column("grant_ordinal", "integer"),
    _column("request_id", "string"),
    _column("owner_id", "string"),
    _column("sequence", "integer"),
    _column("capacity", "integer", source="resource.definition.capacity"),
    _column("priority", "integer", nullable=True),
    _column("requested_at", "timestamp", nullable=True),
    _column("acquired_at", "timestamp"),
    _column("released_at", "timestamp", nullable=True),
    _column("phase", "string", role="derived",
            derivation="'released' when the effective release closed the occupancy "
                       "(released_at is set), 'occupying' while the reservation is held"),
    _column("interval_start", "timestamp", role="projected",
            derivation="acquired_at: occupancy starts at the grant"),
    _column("interval_end", "timestamp", role="projected", nullable=True,
            derivation="released_at: occupancy ends at the effective release; null while "
                       "the reservation is held at the cut. A release intent never ends it"),
    BATCH_ID,
)
_PRODUCED = frozenset({RUN_ID.name, BATCH_ID.name})


def _values(occupancy, capacity: int) -> dict[str, object]:
    return {"occupancy_id": occupancy.occupancy_id, "grant_ordinal": occupancy.grant_ordinal,
            "reservation_id": occupancy.reservation_id, "request_id": occupancy.request_id,
            "owner_id": occupancy.owner_id, "sequence": occupancy.sequence,
            "capacity": capacity, "priority": occupancy.priority,
            "requested_at": occupancy.requested_at, "acquired_at": occupancy.acquired_at,
            "released_at": occupancy.released_at,
            "phase": OCCUPYING if occupancy.released_at is None else RELEASED,
            "interval_start": occupancy.acquired_at, "interval_end": occupancy.released_at}


def _row(resource: str, values: dict[str, object]) -> dict[str, object]:
    label = f"{KIND}.{resource}[{values['occupancy_id']}]"
    return {column.name: export_value(f"{label}.{column.name}", column,
                                      values.get(column.name))
            for column in COLUMNS if column.name not in _PRODUCED}


def _check_against_queue(persistence, owner_id: str, occupancies) -> None:
    held = {reservation.reservation_id for reservation in persistence.resource_reservations()
            if reservation.owner_id == owner_id}
    open_ = Counter(occupancy.reservation_id for occupancy in occupancies
                    if occupancy.released_at is None)
    disagreeing = sorted(reservation for reservation, count in open_.items()
                         if count > 1 or reservation not in held)
    if disagreeing:
        raise ExportContractError(
            f"resource occupancies disagree with the queue at the cut: {disagreeing}"
        )


def without_history(reservations, owner_id: str) -> dict[str, list[dict[str, object]]]:
    """No ``occupancy_history`` capability (ADR-0022): refuse a run with stamped grants.

    Such a store could not have recorded them (the history writers refuse, #705), so
    a held stamped reservation means the history is missing, not empty.
    """
    held = sorted(r.reservation_id for r in reservations if r.owner_id == owner_id)
    if held:
        raise ExportContractError(
            "persistence lacks the 'occupancy_history' capability, but the run holds "
            f"stamped grants: {held}"
        )
    return {}


def occupancy_rows(persistence, owner_id: str) -> dict[str, list[dict[str, object]]]:
    """The owner's grants, occupying or released, by resource name."""
    if not supports(persistence, OccupancyHistoryReads):
        return without_history(persistence.resource_reservations(), owner_id)
    occupancies = [occupancy for occupancy in persistence.resource_occupancies()
                   if occupancy.owner_id == owner_id]
    _check_against_queue(persistence, owner_id, occupancies)
    capacities = capacities_of(persistence)
    rows: dict[str, list[dict[str, object]]] = defaultdict(list)
    for occupancy in occupancies:
        name = resource_file_name(occupancy.resource_name)
        rows[name].append(_row(name, _values(occupancy, capacity_of(capacities, name))))
    return rows


def resource_occupancy_dataset(resource: str, rows) -> BuiltDataset:
    schema = DatasetSchema(name=f"{KIND}.{resource}", kind=KIND, entity_type=resource,
                           schema_version=SCHEMA_VERSION, row_key=("run_id", "occupancy_id"),
                           columns=COLUMNS)
    return BuiltDataset(schema, tuple(rows))


def resource_occupancy_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """One dataset per resource on which the run has a recorded grant."""
    rows = occupancy_rows(source.persistence, source.records.owner_id)
    for resource, items in sorted(rows.items()):
        yield resource_occupancy_dataset(resource, items)
