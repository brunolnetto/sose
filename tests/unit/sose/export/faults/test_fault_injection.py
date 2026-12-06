"""Fault injection on a copy of the canonical export (#707, ADR-0015, TRD-0009)."""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path

import pytest

from sose.export import encode_rows, parse_manifest, validate_dataset_file
from sose.export.faults import (
    DETECTS,
    FAULTS,
    METRICS,
    FaultProfileError,
    FaultRule,
    Ratio,
    apply_faults,
    expected_counts,
    ledger_header,
    ledger_rows,
    measure,
    parse_profile,
)
from tests.support.fault_profiles import ALL_RULES, CUT, SCHEMA
from tests.support.fault_profiles import doc as _doc
from tests.support.fault_profiles import rows as _rows
from tests.support.fault_profiles import rule as _rule

V1 = Path(__file__).resolve().parents[5] / "docs/architecture/examples/canonical-export/v1"


def _apply(profile=None, rows=None, **kwargs):
    profile = profile or parse_profile(_doc())
    rows = _rows() if rows is None else rows
    return apply_faults(profile, SCHEMA, rows, **CUT, **kwargs)


# --- isolation and determinism ------------------------------------------------------


def test_the_source_rows_and_the_canonical_files_are_never_mutated() -> None:
    raw = (V1 / "entity.tutorial_workload_job.jsonl").read_bytes()
    manifest = parse_manifest(json.loads((V1 / "manifest.json").read_text(encoding="utf-8")))
    entry = next(e for e in manifest.datasets if e.schema.name.startswith("entity."))
    rows = validate_dataset_file(entry, raw, run=manifest.run.run_id)
    snapshot = copy.deepcopy(rows)
    doc = _doc([{"rule_id": "null-state", "fault": "missing_value", "dataset": entry.schema.name,
                 "rate": 1.0, "column": "priority"}], constraints={})
    faulted, ledger = apply_faults(parse_profile(doc), entry.schema, rows, **CUT)
    assert rows == snapshot and encode_rows(rows) == raw
    assert (V1 / "entity.tutorial_workload_job.jsonl").read_bytes() == raw
    assert [r["priority"] for r in faulted] == [None, None] and len(ledger) == 2
    assert all(f is not r for f, r in zip(faulted, rows, strict=True))


def test_same_seed_profile_and_cut_give_the_same_faults_and_bytes() -> None:
    first, second = _apply(), _apply()
    assert encode_rows(first.rows) == encode_rows(second.rows)
    assert ledger_rows(first.ledger) == ledger_rows(second.ledger)
    assert {r.fault for r in first.ledger} == set(FAULTS)


def test_selection_does_not_depend_on_row_order() -> None:
    forward = _apply().ledger
    backward = _apply(rows=list(reversed(_rows()))).ledger
    assert {r.fault_id for r in forward} == {r.fault_id for r in backward}


def test_a_different_seed_or_cut_draws_different_faults() -> None:
    base = {r.fault_id for r in _apply().ledger}
    other_seed = {r.fault_id for r in _apply(parse_profile(_doc(seed=8))).ledger}
    other_cut = apply_faults(parse_profile(_doc()), SCHEMA, _rows(), next_tick=4,
                             logical_time=CUT["logical_time"]).ledger
    assert base != other_seed and base != {r.fault_id for r in other_cut}


def test_a_retry_reproduces_the_ledger_envelope() -> None:
    profile, rows = parse_profile(_doc()), _rows()
    headers = [ledger_header(profile, SCHEMA, rows, _apply(profile, rows), **CUT)
               for _ in range(2)]
    assert headers[0] == headers[1]
    header = headers[0]
    assert header["fault_count"] == len(_apply().ledger)
    assert header["source_rows"] == 200 and header["output_rows"] > 200
    assert header["profile_sha256"] == profile.sha256
    control = ledger_header(profile, SCHEMA, rows, _apply(profile, rows, control=True), **CUT,
                            control=True)
    assert control["ledger_batch_id"] != header["ledger_batch_id"]
    assert control["fault_count"] == 0 and control["expected"] == dict.fromkeys(METRICS, 0)


# --- ground truth and measurement ---------------------------------------------------


@pytest.mark.parametrize("seed", range(8))
def test_measured_counts_equal_the_ledger_for_every_metric(seed: int) -> None:
    profile = parse_profile(_doc(seed=seed))
    result = _apply(profile)
    counts = measure(profile, SCHEMA, result.rows, logical_time=CUT["logical_time"])
    expected = expected_counts(result.ledger)
    assert {name: getattr(counts, name).numerator for name in METRICS} == expected
    assert all(expected[name] > 0 for name in METRICS)
    rows = len(result.rows)
    assert counts.uniqueness.denominator == rows == counts.freshness.denominator
    assert counts.conformance.denominator == rows
    assert counts.completeness.denominator == rows * 7  # non-nullable columns


def test_the_control_run_is_clean_and_comparable() -> None:
    profile = parse_profile(_doc())
    control = _apply(profile, control=True)
    assert control.ledger == ()
    assert [{k: v for k, v in r.items() if k != "ingested_at"} for r in control.rows] == _rows()
    assert {r["ingested_at"] for r in control.rows} == {CUT["logical_time"]}
    counts = measure(profile, SCHEMA, control.rows, logical_time=CUT["logical_time"])
    assert counts.violations() == {}
    assert counts.freshness == Ratio(0, 200) and counts.validity.denominator == 600


@pytest.mark.parametrize("rule", ALL_RULES, ids=lambda rule: rule["rule_id"])
def test_each_fault_moves_only_its_own_metric(rule: dict) -> None:
    profile = parse_profile(_doc([{**rule, "rate": 0.5}]))
    result = _apply(profile)
    counts = measure(profile, SCHEMA, result.rows, logical_time=CUT["logical_time"])
    assert set(counts.violations()) == {
        name for name, fault in DETECTS.items() if fault == rule["fault"]
    }
    assert counts.violations() == {k: v for k, v in expected_counts(result.ledger).items() if v}


def test_every_record_explains_its_row() -> None:
    result = _apply()
    for record in result.ledger:
        row = result.rows[record.output_index]
        assert {k: row[k] for k in SCHEMA.row_key} == record.row_key
        assert record.logical_time == CUT["logical_time"] and record.next_tick == 3
        assert record.seed == 7 and record.dataset == "entity.case"
        if record.fault == "duplicate":
            assert record.ordinal >= 1 and record.column is None
        elif record.variant == "absent":
            assert record.column not in row and record.before is not None
        else:
            assert row[record.column] == record.after != record.before
    assert len({r.fault_id for r in result.ledger}) == len(result.ledger)
    dumped = ledger_rows(result.ledger)
    assert json.loads(json.dumps(dumped)) == dumped


def test_duplicates_are_clean_on_time_copies_of_the_original_row() -> None:
    profile = parse_profile(_doc([_rule("dup", "duplicate", 1.0, copies=2),
                                  _rule("null", "missing_value", 1.0, column="priority")]))
    rows, ledger = _apply(profile, rows=_rows(1))
    assert [r["priority"] for r in rows] == [None, "low", "low"]
    assert [(r.fault, r.ordinal, r.output_index) for r in ledger] == [
        ("missing_value", 0, 0), ("duplicate", 1, 1), ("duplicate", 2, 2)]


def test_a_late_row_is_stamped_after_the_cut_without_touching_event_time() -> None:
    profile = parse_profile(_doc([_rule("late", "late_arrival", 1.0, delay_seconds=90)]))
    (row,), (record,) = _apply(profile, rows=_rows(1))
    assert row["ingested_at"] == "2026-01-05T03:01:30+00:00" == record.after
    assert record.before == CUT["logical_time"] and record.column == "ingested_at"
    assert row["arrived_at"] == _rows(1)[0]["arrived_at"]


def test_rate_zero_and_no_ingestion_column_leave_the_rows_unchanged() -> None:
    doc = _doc([{**rule, "rate": 0.0} for rule in ALL_RULES if rule["fault"] != "late_arrival"],
               ingestion_column=None)
    profile = parse_profile(doc)
    rows, ledger = _apply(profile)
    assert list(rows) == _rows() and ledger == ()
    assert measure(profile, SCHEMA, rows, logical_time=CUT["logical_time"]).freshness is None


def test_removing_one_injected_fault_breaks_the_match() -> None:
    """Mutation check: the metrics notice a fault that the ledger claims but the rows lack."""
    profile = parse_profile(_doc())
    rows, ledger = _apply(profile)
    record = next(r for r in ledger if r.fault == "invalid_value")
    repaired = [dict(r) for r in rows]
    repaired[record.output_index][record.column] = record.before
    counts = measure(profile, SCHEMA, repaired, logical_time=CUT["logical_time"])
    assert counts.validity.numerator == expected_counts(ledger)["validity"] - 1


def test_a_missing_ingestion_stamp_is_not_fresh_and_ratios_handle_empty_sets() -> None:
    profile = parse_profile(_doc())
    rows = [dict(r, ingested_at="not a time") for r in _rows(2)] + [_rows(1)[0]]
    assert measure(profile, SCHEMA, rows, logical_time=CUT["logical_time"]).freshness == Ratio(3, 3)
    empty = measure(profile, SCHEMA, [])
    assert empty.uniqueness.rate is None and Ratio(1, 4).rate == 0.25
    assert empty.to_dict()["freshness"] is None
    assert empty.to_dict()["completeness"] == {"numerator": 0, "denominator": 0}


# --- refused inputs -----------------------------------------------------------------


def _dirty(change) -> list[dict]:
    rows = _rows(3)
    change(rows)
    return rows


@pytest.mark.parametrize("rows", [
    _dirty(lambda rows: rows.append(dict(rows[0]))),
    _dirty(lambda rows: rows[0].update(priority=None)),
    _dirty(lambda rows: rows[0].update(effort=99.0)),
    _dirty(lambda rows: rows[0].update(extra=1)),
    _dirty(lambda rows: rows[0].pop("note")),
    _dirty(lambda rows: rows[0].update(arrived_at="soon")),
], ids=["duplicate", "null", "invalid", "extra-column", "missing-nullable", "type"])
def test_a_source_with_existing_defects_is_refused(rows: list[dict]) -> None:
    with pytest.raises(FaultProfileError, match="not clean"):
        _apply(rows=rows)


@pytest.mark.parametrize(("cut", "match"), [
    ({"next_tick": -1, "logical_time": CUT["logical_time"]}, "next_tick"),
    ({"next_tick": True, "logical_time": CUT["logical_time"]}, "next_tick"),
    ({"next_tick": 3, "logical_time": "2026-01-05T03:00:00"}, "timezone-aware"),
    ({"next_tick": 3, "logical_time": "noon"}, "timezone-aware"),
    ({"next_tick": 3, "logical_time": None}, "timezone-aware"),
])
def test_the_cut_must_be_a_logical_tick_and_an_aware_time(cut: dict, match: str) -> None:
    with pytest.raises(FaultProfileError, match=match):
        apply_faults(parse_profile(_doc()), SCHEMA, _rows(1), **cut)


def test_rule_parameters_have_defaults_per_fault() -> None:
    rule = FaultRule(rule_id="d", fault="duplicate", dataset="entity.case", rate=1)
    assert rule.variant == "copy" and rule.copies == 1
    assert dataclasses.replace(rule, rate=0.5).rate == 0.5
