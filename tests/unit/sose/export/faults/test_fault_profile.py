"""FaultProfile parsing and validation (#707, ADR-0015, TRD-0009)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from sose.export import Column, DatasetSchema, ExportContractError
from sose.export.faults import (
    VARIANTS,
    ColumnConstraint,
    FaultProfile,
    FaultProfileError,
    FaultRule,
    parse_profile,
)
from tests.support.fault_profiles import ALL_RULES, SCHEMA
from tests.support.fault_profiles import doc as _doc
from tests.support.fault_profiles import rule as _rule


def test_a_profile_round_trips_and_has_a_stable_identity() -> None:
    profile = parse_profile(_doc())
    again = parse_profile(copy.deepcopy(profile.to_dict()))
    assert again == profile and again.sha256 == profile.sha256
    assert profile.profile_id == parse_profile(_doc(seed=9)).profile_id
    assert profile.sha256 != parse_profile(_doc(seed=9)).sha256
    assert profile.profile_id != parse_profile(_doc(revision=2)).profile_id
    assert [r.rule_id for r in profile.rules_for("entity.case")] == [r["rule_id"] for r in ALL_RULES]
    assert profile.rules_for("entity.other") == ()
    assert issubclass(FaultProfileError, ExportContractError)
    profile.check(SCHEMA)


@pytest.mark.parametrize(("doc", "match"), [
    (_doc(profile="other"), "profile must be"),
    ({**_doc(), "extra": 1}, "exactly the keys"),
    (_doc(profile_version="2.0"), "unsupported profile_version"),
    (_doc(profile_version="one"), "MAJOR.MINOR"),
    (_doc(name="Bad Name"), "invalid profile name"),
    (_doc(revision=0), "revision"),
    (_doc(revision=True), "revision"),
    (_doc(seed=-1), "seed"),
    (_doc(ingestion_column=""), "ingestion_column"),
    (_doc(rules=[ALL_RULES[0], ALL_RULES[0]]), "unique"),
    (_doc(rules=[ALL_RULES[0], {**ALL_RULES[0], "rule_id": "dup-2"}]), "same dataset"),
    (_doc(rules=[ALL_RULES[2], {**ALL_RULES[2], "rule_id": "n2", "variant": "absent"}]),
     "same dataset"),
    (_doc(rules=[ALL_RULES[1]], ingestion_column=None), "needs an ingestion_column"),
    (_doc(rules=[_rule("bad", "invalid_value", column="note", value="x")]),
     "needs a declared constraint"),
    (_doc(rules="nope"), "malformed profile"),
    (_doc(rules=[1]), "malformed profile"),
    (_doc(constraints=[]), "malformed profile"),
    (_doc(constraints={"entity.case": {"x": {"enum": ["a"], "max": 1}}}), "exactly one"),
    (_doc(constraints={"entity.case": {"x": {"enum": []}}}), "at least one"),
    (_doc(constraints={"entity.case": {"x": {"min": 2, "max": 1}}}), "min <= max"),
    (_doc(constraints={"entity.case": {"x": {"min": "a"}}}), "min <= max"),
    (_doc(constraints={"entity.case": {"x": {"pattern": "("}}}), "invalid pattern"),
    (_doc(constraints={"entity.case": {"x": {"regex": "a"}}}), "unknown constraint keys"),
])
def test_malformed_profiles_are_refused(doc: dict, match: str) -> None:
    with pytest.raises(ExportContractError, match=match):
        parse_profile(doc)


@pytest.mark.parametrize(("rule", "match"), [
    ({"rule_id": "x", "fault": "explode", "dataset": "d", "rate": 1}, "unknown fault"),
    (_rule("x", "duplicate", column="priority"), "takes"),
    (_rule("x", "missing_value"), "takes"),
    (_rule("Bad", "duplicate"), "invalid rule_id"),
    (_rule("x", "missing_value", column="priority", variant="nan"), "invalid variant"),
    ({**_rule("x", "duplicate"), "dataset": ""}, "dataset is required"),
    (_rule("x", "duplicate", 1.5), r"rate must be in \[0, 1\]"),
    (_rule("x", "duplicate", True), r"rate must be in \[0, 1\]"),
    (_rule("x", "duplicate", copies=0), "copies"),
    (_rule("x", "late_arrival", delay_seconds=0), "delay_seconds"),
    (_rule("x", "late_arrival", delay_seconds=1.5), "delay_seconds"),
    (_rule("x", "invalid_value", column="effort", value=None), "null value"),
    (_rule("x", "schema_violation", column="c", variant="type_mismatch", value=None),
     "null value"),
])
def test_malformed_rules_are_refused(rule: dict, match: str) -> None:
    with pytest.raises(FaultProfileError, match=match):
        FaultRule.from_dict(rule)


def test_a_column_is_required_exactly_for_column_faults() -> None:
    with pytest.raises(FaultProfileError, match="unknown fault"):
        FaultRule(rule_id="x", fault="explode", dataset="d", rate=1)
    with pytest.raises(FaultProfileError, match="column is required"):
        FaultRule(rule_id="x", fault="missing_value", dataset="d", rate=1, column="")
    with pytest.raises(FaultProfileError, match="column is required"):
        FaultRule(rule_id="x", fault="late_arrival", dataset="d", rate=1, column="c",
                  delay_seconds=1)
    assert FaultRule.from_dict(ALL_RULES[0]).to_dict() == {**ALL_RULES[0]}
    assert set(VARIANTS) == {"duplicate", "late_arrival", "missing_value", "invalid_value",
                             "schema_violation"}


def _check(rules: list[dict], **overrides) -> None:
    parse_profile(_doc(rules, **overrides)).check(SCHEMA)


@pytest.mark.parametrize(("rules", "overrides", "match"), [
    ([], {"ingestion_column": "priority"}, "collides"),
    ([], {"constraints": {"entity.case": {"ghost": {"enum": [1]}}}}, "does not fit"),
    ([], {"constraints": {"entity.case": {"priority": {"min": 1}}}}, "does not fit"),
    ([], {"constraints": {"entity.case": {"effort": {"pattern": "x"}}}}, "does not fit"),
    ([_rule("x", "schema_violation", column="priority", variant="unexpected_column", value=1)],
     {}, "already exists"),
    ([_rule("x", "schema_violation", column="ingested_at", variant="unexpected_column",
            value=1)], {}, "already exists"),
    ([_rule("x", "missing_value", column="entity_id")], {}, "non-key column"),
    ([_rule("x", "missing_value", column="batch_id")], {}, "non-key column"),
    ([_rule("x", "missing_value", column="ghost")], {}, "non-key column"),
    ([_rule("x", "missing_value", column="note")], {}, "non-nullable"),
    ([_rule("x", "invalid_value", column="effort", value=5.0)], {}, "break its constraint"),
    ([_rule("x", "invalid_value", column="effort", value="high")], {}, "break its constraint"),
    ([_rule("x", "schema_violation", column="effort", variant="type_mismatch", value=2)], {},
     "must not match"),
])
def test_rules_that_do_not_fit_the_dataset_are_refused(rules, overrides, match) -> None:
    with pytest.raises(FaultProfileError, match=match):
        _check(rules, **overrides)


def test_constraints_check_values_by_kind() -> None:
    enum = ColumnConstraint(enum=("low", 1))
    assert enum.holds("low") and enum.holds(1) and not enum.holds(True) and not enum.holds("x")
    rng = ColumnConstraint(minimum=0)
    assert rng.holds(0) and rng.holds(1e9) and not rng.holds(-1) and not rng.holds("1")
    assert ColumnConstraint(maximum=1).holds(-5) and not ColumnConstraint(maximum=1).holds(2)
    pattern = ColumnConstraint(pattern="a+")
    assert pattern.holds("aa") and not pattern.holds("ab") and not pattern.holds(3)
    assert [c.kind for c in (enum, rng, pattern)] == ["enum", "range", "pattern"]
    assert rng.to_dict() == {"min": 0} and enum.to_dict() == {"enum": ["low", 1]}
    json_col = Column(name="j", type="json", nullable=False, role="authoritative", source="t")
    assert enum.fits(json_col) and not pattern.fits(json_col) and not rng.fits(json_col)
    with pytest.raises(FaultProfileError, match="exactly one"):
        ColumnConstraint()


def test_a_profile_built_in_code_validates_like_a_parsed_one() -> None:
    rule = FaultRule(rule_id="d", fault="duplicate", dataset=SCHEMA.name, rate=0.2)
    profile = FaultProfile(name="p", revision=1, seed=0, rules=(rule,))
    assert profile.ingestion_column is None and profile.constraints == {}
    assert parse_profile(profile.to_dict()) == profile
    with pytest.raises(FaultProfileError, match="unsupported"):
        FaultProfile(name="p", revision=1, seed=0, rules=(), profile_version="2.1")
    assert isinstance(SCHEMA, DatasetSchema)


def test_the_trd_example_profile_is_valid() -> None:
    trd = Path(__file__).resolve().parents[5] / (
        "docs/technical/requirements/trd-0009-export-fault-injection.md")
    example = trd.read_text(encoding="utf-8").split("```json\n", 1)[1].split("```", 1)[0]
    profile = parse_profile(json.loads(example))
    profile.check(SCHEMA)
    assert {rule.fault for rule in profile.rules} == set(VARIANTS)
