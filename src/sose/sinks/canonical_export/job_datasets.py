"""``job_trigger`` dataset of one run (#752; contract section 6).

One row per ``SimulationJobState.completed_batch_triggers`` record, copied
without change. These are the job's authoritative trigger records, not domain
facts. A retried trigger finds its record by ``trigger_id`` and adds none, so a
retry or restart never adds a row. The job writes these records under its own
``job_id``, which is the run's owner, so no other owner's triggers can appear.

Not exported, by decision (#838, TRD-0008 section 3.4 gap 6): the trigger's
wall-clock time (never in a row), its scheduled time (the scheduled paths derive
``trigger_id`` from it), a failed attempt (identities exclude attempts), an
active trigger (never at an exported cut), and a record per tick run with
``run_tick`` outside a trigger (the uncovered ``[start_tick, end_tick)`` ranges
count them).
"""

from __future__ import annotations

from collections.abc import Iterator

from sose.export import Column, DatasetSchema

from .attributes import export_value
from .source import BATCH_ID, RUN_ID, SCHEMA_VERSION, BuiltDataset, ExportSource

KIND = "job_trigger"
SOURCE = "job.completed_batch_triggers"


def _column(name: str, column_type: str, *, role: str = "authoritative") -> Column:
    return Column(name=name, type=column_type, nullable=False, role=role, source=SOURCE)


COLUMNS = (
    RUN_ID,
    _column("trigger_id", "string", role="identity"),
    _column("requested_ticks", "integer"),
    _column("start_tick", "integer"),
    _column("end_tick", "integer"),
    _column("config_revision", "integer"),
    _column("logical_time", "timestamp"),
    _column("run_count", "integer"),
    BATCH_ID,
)
_FIELDS = tuple(column.name for column in COLUMNS[1:-1])


def _row(record) -> dict[str, object]:
    return {name: export_value(f"{KIND}[{record.trigger_id}].{name}", column,
                               getattr(record, name))
            for name, column in zip(_FIELDS, COLUMNS[1:-1], strict=True)}


def job_trigger_datasets(source: ExportSource) -> Iterator[BuiltDataset]:
    """The run's completed triggers; the dataset exists, possibly empty, at every cut."""
    schema = DatasetSchema(name=KIND, kind=KIND, entity_type=None,
                           schema_version=SCHEMA_VERSION, row_key=("run_id", "trigger_id"),
                           columns=COLUMNS)
    yield BuiltDataset(schema, tuple(_row(record)
                                     for record in source.state.completed_batch_triggers))
