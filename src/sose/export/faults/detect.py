"""Row-level detection: which output row or cell each metric flags (TRD-0009, section 5).

``measure`` counts defects; ``detect`` locates them, by the same rules, so each
flagged row of a faulted copy can be matched to the ledger record that explains
it. ``detect`` reads rows only; ``expected_findings`` reads the ledger only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ..manifest import value_matches
from ..schema import DatasetSchema
from .score import DETECTS, _late, _nonconforming

if TYPE_CHECKING:
    from .inject import FaultRecord
    from .profile import FaultProfile

# Faults whose finding names a cell; the others flag a whole row.
_CELL_FAULTS = frozenset({"missing_value", "invalid_value"})
_METRIC_OF = {fault: metric for metric, fault in DETECTS.items()}


@dataclass(frozen=True, order=True)
class Finding:
    """One defect a metric counts: a row (``column`` is ``None``) or one cell."""

    metric: str
    output_index: int
    column: str | None = None

    def to_dict(self) -> dict:
        return {"metric": self.metric, "output_index": self.output_index, "column": self.column}


def detect(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping], *,
           logical_time: str | None = None) -> tuple[Finding, ...]:
    """Every defect in ``rows``, sorted. Counting them per metric gives ``measure``'s
    numerators; freshness is only checked with ``logical_time`` and an ingestion column.
    """
    ingestion = profile.ingestion_column if logical_time is not None else None
    allowed = set(schema.by_name()) | ({ingestion} if ingestion is not None else set())
    found = [*_incomplete(schema, rows), *_invalid(profile, schema, rows),
             *_repeated(schema, rows)]
    if ingestion is not None and logical_time is not None:
        cut = datetime.fromisoformat(logical_time)
        found += [Finding("freshness", index) for index, row in enumerate(rows)
                  if _late(row.get(ingestion), cut)]
    found += [Finding("conformance", index) for index, row in enumerate(rows)
              if _nonconforming(schema, allowed, row)]
    return tuple(sorted(found))


def _incomplete(schema: DatasetSchema, rows: Sequence[Mapping]) -> Iterator[Finding]:
    required = [column.name for column in schema.columns if not column.nullable]
    for index, row in enumerate(rows):
        for name in required:
            if row.get(name) is None:
                yield Finding("completeness", index, name)


def _invalid(profile: FaultProfile, schema: DatasetSchema,
             rows: Sequence[Mapping]) -> Iterator[Finding]:
    columns = schema.by_name()
    for name, constraint in profile.constraints.get(schema.name, {}).items():
        for index, row in enumerate(rows):
            value = row.get(name)
            if value is not None and value_matches(columns[name], value) and (
                not constraint.holds(value)
            ):
                yield Finding("validity", index, name)


def _repeated(schema: DatasetSchema, rows: Sequence[Mapping]) -> Iterator[Finding]:
    """Every row after the first with the same row key."""
    seen: set[str] = set()
    for index, row in enumerate(rows):
        key = json.dumps([row.get(name) for name in schema.row_key], sort_keys=True)
        if key in seen:
            yield Finding("uniqueness", index)
        seen.add(key)


def expected_findings(ledger: Sequence[FaultRecord]) -> tuple[Finding, ...]:
    """The defects the ledger says were injected, by the rule of section 5.

    Two schema violations on one row are one conformance finding: conformance
    counts rows.
    """
    found = {Finding(_METRIC_OF[record.fault], record.output_index,
                     record.column if record.fault in _CELL_FAULTS else None)
             for record in ledger}
    return tuple(sorted(found))
