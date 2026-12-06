"""Data-quality counts with declared numerators and denominators (TRD-0009, section 5).

``measure`` reads rows only: it detects defects without looking at the ledger.
``expected_counts`` reads the ledger only. For clean source rows the two agree
exactly, which is what makes a measured data-quality metric informative.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ..manifest import value_matches
from ..schema import DatasetSchema

if TYPE_CHECKING:
    from .inject import FaultRecord
    from .profile import FaultProfile

METRICS = ("completeness", "validity", "uniqueness", "freshness", "conformance")
# Which fault each metric detects (one-to-one by design).
DETECTS: Mapping[str, str] = {
    "completeness": "missing_value",
    "validity": "invalid_value",
    "uniqueness": "duplicate",
    "freshness": "late_arrival",
    "conformance": "schema_violation",
}
# The declared rule of each metric (TRD-0009, section 5), published with every measure.
# All denominators count rows as delivered, before any deduplication.
DENOMINATORS: Mapping[str, str] = {
    "completeness": "delivered rows x non-nullable schema columns",
    "validity": "present, well-typed values of the profile's constrained columns",
    "uniqueness": "delivered rows",
    "freshness": "delivered rows (measured only with an ingestion column)",
    "conformance": "delivered rows",
}


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int

    @property
    def rate(self) -> float | None:
        return None if self.denominator == 0 else self.numerator / self.denominator


@dataclass(frozen=True)
class QualityCounts:
    """Numerator and denominator of each metric; ``freshness`` is ``None`` when unmeasured."""

    completeness: Ratio
    validity: Ratio
    uniqueness: Ratio
    freshness: Ratio | None
    conformance: Ratio

    def violations(self) -> dict[str, int]:
        """Metrics with a non-zero numerator."""
        return {name: ratio.numerator for name in METRICS
                if (ratio := getattr(self, name)) is not None and ratio.numerator}

    def to_dict(self) -> dict:
        return {name: None if (ratio := getattr(self, name)) is None
                else {"numerator": ratio.numerator, "denominator": ratio.denominator}
                for name in METRICS}


def measure(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping], *,
            logical_time: str | None = None) -> QualityCounts:
    """Measure one dataset's rows. All denominators count rows as delivered.

    Without ``logical_time`` the rows are read as an unstamped source: freshness is
    not measured and the ingestion column is not an allowed column.
    """
    ingestion = profile.ingestion_column if logical_time is not None else None
    allowed = set(schema.by_name()) | ({ingestion} if ingestion is not None else set())
    freshness = None
    if ingestion is not None and logical_time is not None:
        freshness = _freshness(ingestion, rows, logical_time)
    return QualityCounts(
        completeness=_completeness(schema, rows),
        validity=_validity(profile, schema, rows),
        uniqueness=_uniqueness(schema, rows),
        freshness=freshness,
        conformance=Ratio(sum(_nonconforming(schema, allowed, row) for row in rows), len(rows)),
    )


def _completeness(schema: DatasetSchema, rows: Sequence[Mapping]) -> Ratio:
    """Cells of non-nullable columns that are null or absent / all such cells."""
    required = [column.name for column in schema.columns if not column.nullable]
    missing = sum(row.get(name) is None for row in rows for name in required)
    return Ratio(missing, len(rows) * len(required))


def _validity(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping]) -> Ratio:
    """Present, well-typed values of constrained columns that break the constraint."""
    columns = schema.by_name()
    checked = invalid = 0
    for name, constraint in profile.constraints.get(schema.name, {}).items():
        values = [row.get(name) for row in rows]
        typed = [v for v in values if v is not None and value_matches(columns[name], v)]
        checked += len(typed)
        invalid += sum(not constraint.holds(value) for value in typed)
    return Ratio(invalid, checked)


def _uniqueness(schema: DatasetSchema, rows: Sequence[Mapping]) -> Ratio:
    """Rows beyond the first with the same row key / all rows (before any dedup)."""
    keys = {json.dumps([row.get(name) for name in schema.row_key], sort_keys=True)
            for row in rows}
    return Ratio(len(rows) - len(keys), len(rows))


def _freshness(ingestion: str, rows: Sequence[Mapping], logical_time: str) -> Ratio:
    """Rows ingested after the cut they belong to (or with no valid stamp) / all rows.

    This is ingestion lateness on the declared ingestion column, not process delay:
    no event-time column is read.
    """
    cut = datetime.fromisoformat(logical_time)
    late = sum(_late(row.get(ingestion), cut) for row in rows)
    return Ratio(late, len(rows))


def _late(value: object, cut: datetime) -> bool:
    try:
        return datetime.fromisoformat(value) > cut  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True


def _nonconforming(schema: DatasetSchema, allowed: set[str], row: Mapping) -> bool:
    """An undeclared column, or a present non-null value of the wrong type.

    Null and absent values are completeness defects, not conformance defects.
    """
    if not set(row) <= allowed:
        return True
    columns = schema.by_name()
    return any(name in columns and value is not None and not value_matches(columns[name], value)
               for name, value in row.items())


def expected_counts(ledger: Sequence[FaultRecord]) -> dict[str, int]:
    """Numerators implied by the ledger alone, per metric."""
    counts = {name: sum(record.fault == DETECTS[name] for record in ledger)
              for name in METRICS}
    counts["conformance"] = len({record.output_index for record in ledger
                                 if record.fault == "schema_violation"})
    return counts
