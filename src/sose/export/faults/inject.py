"""Apply a fault profile to a copy of exported rows and record a fault ledger.

``apply_faults`` never mutates its input rows and never touches persistence or
canonical files: it returns new rows and one ledger record per injected fault
(ADR-0015, TRD-0009).
"""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple

from sose.core.identity import deterministic_id
from sose.core.randomness import CounterRandomSource

from ..manifest import encode_rows
from ..schema import DatasetSchema
from .profile import FaultProfile, FaultProfileError, FaultRule
from .score import expected_counts, measure

LEDGER = "sose.fault_ledger"
LEDGER_VERSION = "1.0"


@dataclass(frozen=True)
class FaultRecord:
    """Ground truth for one injected fault, linked to the original row."""

    fault_id: str
    fault: str
    variant: str
    rule_id: str
    profile_id: str
    profile_sha256: str
    seed: int
    dataset: str
    next_tick: int
    logical_time: str
    row_key: Mapping[str, object]
    ordinal: int
    output_index: int
    column: str | None
    before: object
    after: object

    def to_dict(self) -> dict:
        return {
            "fault_id": self.fault_id, "fault": self.fault, "variant": self.variant,
            "rule_id": self.rule_id, "profile_id": self.profile_id,
            "profile_sha256": self.profile_sha256, "seed": self.seed, "dataset": self.dataset,
            "next_tick": self.next_tick, "logical_time": self.logical_time,
            "row_key": dict(self.row_key), "ordinal": self.ordinal,
            "output_index": self.output_index, "column": self.column,
            "before": copy.deepcopy(self.before), "after": copy.deepcopy(self.after),
        }


class FaultResult(NamedTuple):
    rows: tuple[dict, ...]
    ledger: tuple[FaultRecord, ...]


@dataclass(frozen=True)
class _Context:
    profile: FaultProfile
    schema: DatasetSchema
    next_tick: int
    logical_time: str
    source: CounterRandomSource

    def selected(self, rule: FaultRule, key: tuple[object, ...]) -> bool:
        """One order-independent draw per (rule, dataset, cut, row key)."""
        return self.source.bernoulli(
            rule.rate, stream=f"sose.fault.{rule.rule_id}",
            entity_id=(self.schema.name, self.next_tick, key), mechanism=rule.fault,
        )

    def record(self, rule: FaultRule, row_key: Mapping[str, object], *, output_index: int,
               ordinal: int = 0, column: str | None = None, before: object = None,
               after: object = None) -> FaultRecord:
        profile = self.profile
        fault_id = deterministic_id("sose.fault", profile.profile_id, rule.rule_id,
                                    self.schema.name, self.next_tick,
                                    tuple(row_key.values()), ordinal)
        return FaultRecord(
            fault_id=fault_id, fault=rule.fault, variant=rule.variant, rule_id=rule.rule_id,
            profile_id=profile.profile_id, profile_sha256=profile.sha256, seed=profile.seed,
            dataset=self.schema.name, next_tick=self.next_tick, logical_time=self.logical_time,
            row_key=dict(row_key), ordinal=ordinal, output_index=output_index, column=column,
            before=copy.deepcopy(before), after=copy.deepcopy(after),
        )

    def stamp(self, row: dict, delay_seconds: int = 0) -> None:
        if self.profile.ingestion_column is not None:
            at = datetime.fromisoformat(self.logical_time) + timedelta(seconds=delay_seconds)
            row[self.profile.ingestion_column] = (
                self.logical_time if delay_seconds == 0 else at.isoformat()
            )


def _set_null(row: dict, rule: FaultRule) -> tuple[object, object]:
    before, row[rule.column] = row[rule.column], None
    return before, None


def _drop(row: dict, rule: FaultRule) -> tuple[object, object]:
    return row.pop(rule.column), None


def _replace(row: dict, rule: FaultRule) -> tuple[object, object]:
    before, row[rule.column] = row.get(rule.column), copy.deepcopy(rule.value)
    return before, rule.value


_COLUMN_EDITS: Mapping[str, Callable[[dict, FaultRule], tuple[object, object]]] = {
    "null": _set_null,
    "absent": _drop,
    "constraint": _replace,
    "type_mismatch": _replace,
    "unexpected_column": _replace,
}


def apply_faults(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping], *,
                 next_tick: int, logical_time: str, control: bool = False) -> FaultResult:
    """Return a faulted copy of ``rows`` and the ledger of every injected fault.

    ``rows`` are one dataset's rows under the canonical export contract. They must
    be clean (complete, typed, unique, inside the declared constraints), so each
    measured violation in the output is explained by exactly one ledger record.
    With ``control=True`` no rule fires: the output differs from the input only by
    the ingestion stamp, which makes it the comparable baseline.
    """
    _check_inputs(profile, schema, rows, next_tick, logical_time)
    context = _Context(profile, schema, next_tick, logical_time,
                       CounterRandomSource(profile.seed))
    rules = () if control else profile.rules_for(schema.name)
    out: list[dict] = []
    ledger: list[FaultRecord] = []
    for row in rows:
        _fault_row(context, rules, row, out, ledger)
    return FaultResult(tuple(out), tuple(ledger))


def _check_inputs(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping],
                  next_tick: int, logical_time: str) -> None:
    profile.check(schema)
    if isinstance(next_tick, bool) or not isinstance(next_tick, int) or next_tick < 0:
        raise FaultProfileError("next_tick must be an integer >= 0")
    try:
        aware = datetime.fromisoformat(logical_time).tzinfo is not None
    except (TypeError, ValueError):
        aware = False
    if not aware:
        raise FaultProfileError("logical_time must be a timezone-aware ISO timestamp")
    columns = set(schema.by_name())
    counts = measure(profile, schema, rows)
    if any(set(row) != columns for row in rows) or counts.violations():
        raise FaultProfileError(f"{schema.name}: source rows are not clean, so faults "
                                "could not be told apart from existing defects")


def _fault_row(context: _Context, rules: Sequence[FaultRule], source: Mapping,
               out: list[dict], ledger: list[FaultRecord]) -> None:
    key_names = context.schema.row_key
    row_key = {name: source[name] for name in key_names}
    key = tuple(row_key.values())
    chosen = [rule for rule in rules if context.selected(rule, key)]
    row = copy.deepcopy(dict(source))
    index = len(out)
    context.stamp(row)
    for rule in chosen:
        if rule.fault == "late_arrival":
            before = row[context.profile.ingestion_column]
            context.stamp(row, rule.delay_seconds)
            after = row[context.profile.ingestion_column]
            ledger.append(context.record(rule, row_key, output_index=index,
                                         column=context.profile.ingestion_column,
                                         before=before, after=after))
        elif rule.fault != "duplicate":
            before, after = _COLUMN_EDITS[rule.variant](row, rule)
            ledger.append(context.record(rule, row_key, output_index=index, column=rule.column,
                                         before=before, after=after))
    out.append(row)
    for rule in chosen:
        if rule.fault == "duplicate":
            _duplicate(context, rule, source, row_key, out, ledger)


def _duplicate(context: _Context, rule: FaultRule, source: Mapping,
               row_key: Mapping[str, object], out: list[dict],
               ledger: list[FaultRecord]) -> None:
    """Append clean, on-time copies of the original row (re-delivery)."""
    for ordinal in range(1, rule.copies + 1):
        copy_row = copy.deepcopy(dict(source))
        context.stamp(copy_row)
        ledger.append(context.record(rule, row_key, output_index=len(out), ordinal=ordinal))
        out.append(copy_row)


def ledger_rows(ledger: Sequence[FaultRecord]) -> list[dict]:
    """The ledger as JSON-ready rows, in injection order."""
    return [record.to_dict() for record in ledger]


def _sha256(rows: Sequence[Mapping]) -> str:
    return hashlib.sha256(encode_rows(rows)).hexdigest()


def ledger_header(profile: FaultProfile, schema: DatasetSchema, rows: Sequence[Mapping],
                  result: FaultResult, *, next_tick: int, logical_time: str,
                  control: bool = False) -> dict:
    """The ledger envelope: lineage, hashes and the expected count of each metric.

    ``ledger_batch_id`` depends only on the profile, the dataset, the cut and the
    source content, so a retried injection of the same cut has the same identity
    and must have the same hashes (contract section 8 applied to the fault copy).
    """
    source_sha256 = _sha256(rows)
    return {
        "ledger": LEDGER, "ledger_version": LEDGER_VERSION,
        "ledger_batch_id": deterministic_id("sose.fault.ledger", profile.profile_id,
                                            profile.sha256, schema.name, next_tick,
                                            source_sha256, control),
        "profile_id": profile.profile_id, "profile_name": profile.name,
        "profile_revision": profile.revision, "profile_sha256": profile.sha256,
        "seed": profile.seed, "control": control, "dataset": schema.name,
        "next_tick": next_tick, "logical_time": logical_time,
        "ingestion_column": profile.ingestion_column,
        "source_rows": len(rows), "source_sha256": source_sha256,
        "output_rows": len(result.rows), "output_sha256": _sha256(result.rows),
        "fault_count": len(result.ledger),
        "ledger_sha256": _sha256(ledger_rows(result.ledger)),
        "expected": expected_counts(result.ledger),
    }
