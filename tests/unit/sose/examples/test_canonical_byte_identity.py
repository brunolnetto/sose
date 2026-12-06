"""#702: canonical mode stays byte-identical to the approved pre-ADR-0012 baseline.

The baseline fixture was produced by ``tests/support/canonical_identity.py``
run against the recorded source commit (see the fixture's ``source_commit``,
``source_uv_lock_sha256`` and ``approval``). This test recomputes every
domain's canonical persisted data on the current tree and compares it record
collection by record collection. It never rewrites the fixture.

Frozen v1 scientific evidence (ADR-0007) keeps its own, separate gates:
``tests/unit/sose/organizational/test_*freeze*.py`` and
``test_historical_replay_governance.py``. This guard checks the current HEAD only.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sose.examples.catalog import builtin_catalog
from tests.support import canonical_identity
from tests.support.canonical_identity import domain_record, snapshot

BASELINE = Path(__file__).parents[3] / "fixtures" / "canonical_byte_identity" / "baseline.json"
# Domains registered after the baseline commit have no pre-ADR-0012 bytes. Each is
# recorded once, when introduced, and then guarded the same way (#734).
POST_BASELINE = BASELINE.with_name("post_baseline_domains.json")


def _baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def _post_baseline() -> dict:
    return json.loads(POST_BASELINE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def current() -> dict:
    baseline = _baseline()
    return snapshot(triggers=baseline["triggers"])


def _mismatch(name: str, expected: dict, actual: dict) -> str:
    if actual["status"] != "eligible":
        return f"{name}: canonical run failed: {actual['reason']}"
    expected_collections, actual_collections = expected["collections"], actual["collections"]
    changed = sorted(
        key for key in expected_collections.keys() | actual_collections.keys()
        if expected_collections.get(key) != actual_collections.get(key)
    )
    return f"{name}: persisted collections differ from the baseline: {changed}"


def test_the_baseline_is_pinned_to_a_reviewed_source():
    baseline = _baseline()
    assert len(baseline["source_commit"]) == 40
    assert len(baseline["source_uv_lock_sha256"]) == 64
    assert baseline["harness_version"] == canonical_identity.HARNESS_VERSION
    assert baseline["job_id"] == canonical_identity.JOB_ID
    assert "never to make the guard pass" in baseline["approval"]


def test_every_domain_has_a_baseline_or_an_explicit_non_eligibility():
    domains = _baseline()["domains"]
    later = _post_baseline()["domains"]
    assert set(domains).isdisjoint(later)
    assert set(domains) | set(later) == set(builtin_catalog().names())
    for name, record in domains.items():
        assert record["status"] in {"eligible", "not_eligible"}, name
        assert ("digest" in record) == (record["status"] == "eligible"), name


def test_canonical_mode_is_byte_identical_to_the_baseline(current):
    expected = _baseline()["domains"]
    mismatches = [
        _mismatch(name, expected[name], current[name])
        for name in sorted(expected)
        if expected[name]["status"] == "eligible" and current[name] != expected[name]
    ]
    assert not mismatches, "\n".join(mismatches)


def test_post_baseline_records_are_pinned_like_the_baseline():
    document, baseline = _post_baseline(), _baseline()
    assert (document["harness_version"], document["job_id"], document["triggers"]) == (
        baseline["harness_version"], baseline["job_id"], baseline["triggers"])
    assert "never to make the guard pass" in document["approval"]
    for name, record in document["domains"].items():
        assert record["introduced_by"].startswith("#"), name
        assert record["status"] == "eligible" and len(record["digest"]) == 64, name


def test_domains_added_after_the_baseline_keep_their_introduced_bytes(current):
    expected = _post_baseline()["domains"]
    mismatches = [
        _mismatch(name, expected[name], current[name])
        for name in sorted(expected)
        if {key: value for key, value in expected[name].items() if key != "introduced_by"}
        != current[name]
    ]
    assert not mismatches, "\n".join(mismatches)


def test_the_guard_compares_records_not_counts(monkeypatch):
    """A changed attribute with unchanged record counts must be detected."""
    original = canonical_identity.run_domain

    def tampered(name, *, triggers):
        collections = original(name, triggers=triggers)
        collections["entities"] = [line.replace('"tutorial_job"', '"tutorial_job "', 1)
                                   if index == 0 else line
                                   for index, line in enumerate(collections["entities"])]
        return collections

    monkeypatch.setattr(canonical_identity, "run_domain", tampered)
    record = domain_record("tutorial_job", triggers=_baseline()["triggers"])
    expected = _baseline()["domains"]["tutorial_job"]
    assert record["collections"]["entities"]["count"] == expected["collections"]["entities"]["count"]
    assert record["digest"] != expected["digest"]


def test_the_guard_detects_reordered_events(monkeypatch):
    original = canonical_identity.run_domain

    def reordered(name, *, triggers):
        collections = original(name, triggers=triggers)
        collections["events"] = list(reversed(collections["events"]))
        return collections

    monkeypatch.setattr(canonical_identity, "run_domain", reordered)
    record = domain_record("itsm", triggers=_baseline()["triggers"])
    assert record["digest"] != _baseline()["domains"]["itsm"]["digest"]


def test_a_changed_default_configuration_is_detected(monkeypatch):
    definition = builtin_catalog().get("itsm")
    field = definition.config_model.model_fields["severity"]
    monkeypatch.setattr(field, "default", 51)
    definition.config_model.model_rebuild(force=True)
    try:
        record = domain_record("itsm", triggers=_baseline()["triggers"])
    finally:
        monkeypatch.undo()
        definition.config_model.model_rebuild(force=True)
    assert record["digest"] != _baseline()["domains"]["itsm"]["digest"]


def test_a_failing_canonical_run_never_counts_as_identical(monkeypatch):
    def unavailable(name, *, triggers):
        raise RuntimeError("environment unavailable")

    monkeypatch.setattr(canonical_identity, "run_domain", unavailable)
    record = domain_record("mro", triggers=1)
    assert record == {"status": "not_eligible", "reason": "RuntimeError: environment unavailable"}
    assert _mismatch("mro", _baseline()["domains"]["mro"], record).startswith("mro: canonical run failed")


@pytest.mark.parametrize("name", sorted(builtin_catalog().names()))
def test_workload_is_never_the_default(name):
    from sose.jobs.config import DomainSection

    assert DomainSection.model_fields["workload"].default is None
    definition = builtin_catalog().get(name)
    assert "workload" not in definition.config_model.model_fields
