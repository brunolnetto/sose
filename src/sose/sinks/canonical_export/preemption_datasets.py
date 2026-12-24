"""``resource_preemption`` datasets of one run (#909; contract sections 6, 9).

The durable preemptive queue deletes a demand at its grant, and deletes a
reservation either at its effective release or when a higher-priority request
preempts it. ``PreemptiveOccupancy`` (``sose.core.preemption_history``) keeps each
owner-stamped grant, and this dataset copies it: one row per grant of the run,
occupying at the cut, released, or preempted.

Rules (issue #909, the #752 and #838 guardrails):

- a record belongs to the run only when its ``owner_id`` is the job's;
- the wait is ``[requested_at, acquired_at)`` and occupancy is ``[interval_start,
  interval_end)``; neither is computed here;
- a release intent is never a release, and a preemption is not a release: the end
  and its reason come only from the record closed in the transaction that deleted
  the reservation;
- a resumed request is a new grant: the row whose previous grant of the same
  reservation identity was preempted names it in ``resumes_occupancy_id``. Its
  ``acquired_at`` is the resume time; nothing is inferred;
- another owner's request is never named: when a run's grant is preempted by a
  different owner, ``preempted_by_request_id`` is null and
  ``preempted_by_other_owner`` is true;
- one row per grant, keyed by ``occupancy_id``: a retry, a rebuild or a restart
  adds no grant, so they add no row;
- the occupancies must agree with the preemptive queue at the cut: an open
  occupancy names a held reservation, and no reservation has two open occupancies.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator

from sose.core.capability import supports
from sose.core.runtime_preemption import PREEMPTED, preemptive_occupancy_id_for
from sose.export import Column, DatasetSchema, ExportContractError
from sose.persistence.base import OccupancyHistoryReads

from .attributes import export_value
from .occupancy_datasets import without_history
from .resource_datasets import capacity_of, resource_file_name
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource

KIND = "resource_preemption"
OCCUPYING = "occupying"
SOURCE = "resource.preemptive_occupancy"


def _column(name: str, column_type: str, *, source: str = SOURCE, role: str = "authoritative",
            nullable: bool = False, derivation: str | None = None) -> Column:
    return Column(name=name, type=column_type, nullable=nullable, role=role, source=source,
                  derivation=derivation)


COLUMNS = (
    RUN_ID,
    _column("occupancy_id", "string", role="identity",
            derivation="deterministic_id('preemptive-resource-occupancy', reservation_id, "
                       "grant_ordinal)"),
    _column("reservation_id", "string"),
    _column("grant_ordinal", "integer"),
    _column("request_id", "string"),
    _column("owner_id", "string"),
    _column("sequence", "integer"),
    _column("capacity", "integer", source="resource.preemptive_definition.capacity"),
    _column("priority", "integer"),
    _column("preempt", "boolean"),
    _column("requested_at", "timestamp"),
    _column("acquired_at", "timestamp"),
    _column("ended_at", "timestamp", nullable=True),
    _column("end_reason", "string", nullable=True),
    _column("preemption_result_id", "string", nullable=True),
    _column("preempted_by_request_id", "string", nullable=True, role="derived",
            derivation="the preempting request, only when it belongs to the run's owner"),
    _column("preempted_by_other_owner", "boolean", nullable=True, role="derived",
            derivation="true when another owner's request preempted the grant, false when the "
                       "run's own request did; null when the grant was not preempted"),
    _column("resumes_occupancy_id", "string", nullable=True, role="derived",
            derivation="the previous grant of the same reservation identity, when that grant "
                       "ended preempted"),
    _column("phase", "string", role="derived",
            derivation="end_reason ('released' or 'preempted') once the grant ended; "
                       "'occupying' while the reservation is held at the cut"),
    _column("interval_start", "timestamp", role="projected",
            derivation="acquired_at: occupancy starts at the grant"),
    _column("interval_end", "timestamp", role="projected", nullable=True,
            derivation="ended_at: occupancy ends at the effective release or at the "
                       "preemption; null while held at the cut"),
    BATCH_ID,
)
_PRODUCED = frozenset({RUN_ID.name, BATCH_ID.name})


def _preemption_columns(occupancy, owner_id: str) -> dict[str, object]:
    if occupancy.end_reason != PREEMPTED:
        return {"preempted_by_request_id": None, "preempted_by_other_owner": None}
    other = occupancy.preempted_by_owner_id != owner_id
    return {"preempted_by_request_id": None if other else occupancy.preempted_by_request_id,
            "preempted_by_other_owner": other}


def _resumes(occupancy, by_id: dict) -> str | None:
    if occupancy.grant_ordinal == 1:
        return None
    previous = by_id.get(preemptive_occupancy_id_for(occupancy.reservation_id,
                                                     occupancy.grant_ordinal - 1))
    return previous.occupancy_id if previous and previous.end_reason == PREEMPTED else None


def _values(occupancy, capacity: int, owner_id: str, by_id: dict) -> dict[str, object]:
    return {"occupancy_id": occupancy.occupancy_id, "grant_ordinal": occupancy.grant_ordinal,
            "reservation_id": occupancy.reservation_id, "request_id": occupancy.request_id,
            "owner_id": occupancy.owner_id, "sequence": occupancy.sequence,
            "capacity": capacity, "priority": occupancy.priority, "preempt": occupancy.preempt,
            "requested_at": occupancy.requested_at, "acquired_at": occupancy.acquired_at,
            "ended_at": occupancy.ended_at, "end_reason": occupancy.end_reason,
            "preemption_result_id": occupancy.preemption_result_id,
            **_preemption_columns(occupancy, owner_id),
            "resumes_occupancy_id": _resumes(occupancy, by_id),
            "phase": occupancy.end_reason or OCCUPYING,
            "interval_start": occupancy.acquired_at, "interval_end": occupancy.ended_at}


def _row(resource: str, values: dict[str, object]) -> dict[str, object]:
    label = f"{KIND}.{resource}[{values['occupancy_id']}]"
    return {column.name: export_value(f"{label}.{column.name}", column,
                                      values.get(column.name))
            for column in COLUMNS if column.name not in _PRODUCED}


def _check_against_queue(persistence, owner_id: str, occupancies) -> None:
    held = {reservation.reservation_id
            for reservation in persistence.preemptive_resource_reservations()
            if reservation.owner_id == owner_id}
    open_ = Counter(occupancy.reservation_id for occupancy in occupancies
                    if occupancy.end_reason is None)
    disagreeing = sorted(reservation for reservation, count in open_.items()
                         if count > 1 or reservation not in held)
    if disagreeing:
        raise ExportContractError(
            f"preemptive occupancies disagree with the queue at the cut: {disagreeing}"
        )


def preemption_rows(persistence, owner_id: str) -> dict[str, list[dict[str, object]]]:
    """The owner's preemptive grants, occupying, released or preempted, by resource."""
    if not supports(persistence, OccupancyHistoryReads):
        return without_history(persistence.preemptive_resource_reservations(), owner_id)
    occupancies = [occupancy for occupancy in persistence.preemptive_occupancies()
                   if occupancy.owner_id == owner_id]
    _check_against_queue(persistence, owner_id, occupancies)
    capacities = {definition.name: definition.capacity
                  for definition in persistence.preemptive_resource_definitions()}
    by_id = {occupancy.occupancy_id: occupancy for occupancy in occupancies}
    rows: dict[str, list[dict[str, object]]] = defaultdict(list)
    for occupancy in occupancies:
        name = resource_file_name(occupancy.resource_name)
        rows[name].append(_row(name, _values(occupancy, capacity_of(capacities, name),
                                             owner_id, by_id)))
    return rows


def resource_preemption_dataset(resource: str, rows) -> BuiltDataset:
    schema = DatasetSchema(name=f"{KIND}.{resource}", kind=KIND, entity_type=resource,
                           schema_version=SCHEMA_VERSION, row_key=("run_id", "occupancy_id"),
                           columns=COLUMNS)
    return BuiltDataset(schema, tuple(rows))


def resource_preemption_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """One dataset per preemptive resource on which the run has a recorded grant."""
    rows = preemption_rows(source.persistence, source.records.owner_id)
    for resource, items in sorted(rows.items()):
        yield resource_preemption_dataset(resource, items)
