"""Row-level detection of injected faults (#707 PR 2, TRD-0009 section 5)."""

from __future__ import annotations

from collections import Counter

import pytest

from sose.export.faults import (
    METRICS,
    Finding,
    apply_faults,
    detect,
    expected_findings,
    measure,
    parse_profile,
)
from tests.support.fault_profiles import CUT, SCHEMA, doc, rows, rule

TIME = CUT["logical_time"]


@pytest.mark.parametrize("seed", range(8))
def test_the_checks_find_exactly_the_cells_and_rows_the_ledger_names(seed: int) -> None:
    profile = parse_profile(doc(seed=seed))
    result = apply_faults(profile, SCHEMA, rows(), **CUT)
    found = detect(profile, SCHEMA, result.rows, logical_time=TIME)
    assert found == expected_findings(result.ledger)
    counts = measure(profile, SCHEMA, result.rows, logical_time=TIME)
    per_metric = Counter(finding.metric for finding in found)
    assert {name: per_metric[name] for name in METRICS} == {
        name: getattr(counts, name).numerator for name in METRICS}


def test_removing_one_injected_fault_leaves_its_finding_unmatched() -> None:
    """Mutation check: a ledger record whose defect is gone is named, not just counted."""
    profile = parse_profile(doc())
    result = apply_faults(profile, SCHEMA, rows(), **CUT)
    record = next(r for r in result.ledger if r.fault == "missing_value" and r.variant == "null")
    repaired = [dict(row) for row in result.rows]
    repaired[record.output_index][record.column] = record.before
    found = set(detect(profile, SCHEMA, repaired, logical_time=TIME))
    assert set(expected_findings(result.ledger)) - found == {
        Finding("completeness", record.output_index, record.column)}


def test_two_schema_violations_on_one_row_are_one_conformance_finding() -> None:
    profile = parse_profile(doc([
        rule("type", "schema_violation", 1.0, column="arrived_at", variant="type_mismatch",
             value="soon"),
        rule("extra", "schema_violation", 1.0, column="legacy", variant="unexpected_column",
             value=1),
    ]))
    result = apply_faults(profile, SCHEMA, rows(2), **CUT)
    assert len(result.ledger) == 4
    assert expected_findings(result.ledger) == (Finding("conformance", 0),
                                                Finding("conformance", 1))
    assert detect(profile, SCHEMA, result.rows, logical_time=TIME) == expected_findings(
        result.ledger)


def test_freshness_is_only_checked_against_a_cut() -> None:
    profile = parse_profile(doc([rule("late", "late_arrival", 1.0, delay_seconds=60)]))
    result = apply_faults(profile, SCHEMA, rows(1), **CUT)
    assert detect(profile, SCHEMA, result.rows, logical_time=TIME) == (Finding("freshness", 0),)
    unstamped = [{k: v for k, v in row.items() if k != "ingested_at"} for row in result.rows]
    assert detect(profile, SCHEMA, unstamped) == ()
    assert Finding("validity", 3, "effort").to_dict() == {
        "metric": "validity", "output_index": 3, "column": "effort"}
