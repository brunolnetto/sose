"""What dataset builders read, and what they return (shared by #751 and #752)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from sose.export import AttributeColumn, Column, DatasetSchema
from sose.jobs.model import SimulationJobState

from .run import RunRecords

RUN_ID = Column(name="run_id", type="string", nullable=False, role="identity", source="export.run")
BATCH_ID = Column(name="batch_id", type="string", nullable=False, role="operational",
                  source="export.batch")
SCHEMA_VERSION = "1.0"


@dataclass(frozen=True, slots=True)
class ExportSource:
    """One run at one committed cut, as the dataset builders see it.

    ``persistence`` is the authoritative store; builders that need more than the
    owner's transitions and entities (resources, job triggers) read it, and must
    select the run's records by owner themselves.
    """

    persistence: object
    state: SimulationJobState
    records: RunRecords
    attribute_columns: tuple[AttributeColumn, ...] = ()
    # Charts of accounts of the run's posting entries (#1033): the posting_entry
    # dataset takes each currency's exponent from them. Any object with chart_id,
    # major and currencies (a ``sose.accounting.ChartOfAccounts``).
    charts: tuple = ()


@dataclass(frozen=True, slots=True)
class BuiltDataset:
    """A dataset's schema and its rows, without ``run_id`` and ``batch_id``.

    The producer adds both columns' values, sorts the rows by ``row_key`` and
    checks every row against the schema.
    """

    schema: DatasetSchema
    rows: tuple[Mapping[str, object], ...]


# A builder returns zero or more datasets of one or more kinds for the run.
DatasetBuilder = Callable[[ExportSource], Iterable[BuiltDataset]]
