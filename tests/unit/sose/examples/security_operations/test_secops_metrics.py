"""Security metric derivations: catalog coverage, labels and exact values (#736)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.history import (
    ControlTestFacts,
    SecurityFacts,
    Transition,
    VulnerabilityFacts,
    read_facts,
)
from sose.examples.security_operations.metric_catalog import (
    BY_ID,
    DEFINITIONS,
    Derivability,
    MetricDefinition,
    Unit,
)
from sose.examples.security_operations.metrics import FORMULAS, Status, Window, measure, measure_all
from sose.jobs.runner import SimulationJob
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence

ROOT = Path(__file__).resolve().parents[5]
PLAN = ROOT / "docs/architecture/metric-catalog-derivation.md"
JOB = "secops-metrics"
T0 = datetime(2027, 3, 1, 9, tzinfo=UTC)
H, D = timedelta(hours=1), timedelta(days=1)
ALL = Window(T0, T0 + 8 * D)
EARLY = Window(T0, T0 + 3 * D)


@lru_cache(maxsize=4)
def _facts(benign_verdict: str = "dismiss") -> SecurityFacts:
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({"benign_alerts": [{"asset": "vpn-gw", "signal": "impossible_travel",
                                       "fires_after": "PT10H", "verdict": benign_verdict}]})
    for index in range(192):
        job.run_tick(trigger_id=f"m-{index}")
    return read_facts(store, JOB)


def _value(metric_id: str, window: Window, facts: SecurityFacts | None = None):
    result = measure(_facts() if facts is None else facts, metric_id, window)
    assert result.status is Status.VALUE, result
    return result.value


def test_every_catalog_security_metric_is_declared_once() -> None:
    planned = re.findall(r"^\| `(security\.[a-z_]+)` \|", PLAN.read_text("utf-8"), re.MULTILINE)
    assert sorted(planned) == [item.metric_id for item in DEFINITIONS]
    assert set(FORMULAS) == {item.metric_id for item in DEFINITIONS
                             if item.derivability is Derivability.DERIVABLE}
    for item in DEFINITIONS:
        assert (item.evidence is None) == (item.derivability is Derivability.NOT_DERIVABLE)
        assert item.formula


def test_a_declaration_without_evidence_must_be_not_derivable() -> None:
    with pytest.raises(ValueError, match="evidence class"):
        MetricDefinition("security.x", Derivability.DERIVABLE, None, Unit.COUNT, "f", "t")
    with pytest.raises(ValueError, match="evidence class"):
        MetricDefinition("security.x", Derivability.NOT_DERIVABLE, EvidenceClass.OBSERVED,
                         Unit.COUNT, "f", "t")


def test_the_reference_run_gives_exact_values() -> None:
    assert _value("security.security_incident_count", ALL) == 3
    # web-01 and laptop-07 alert 6 h after onset; db-02 is confirmed by the second hunt, 76 h.
    assert _value("security.mean_time_to_detect", ALL) == Fraction(6 + 6 + 76, 3)
    # laptop-07 waited one hour for an analyst.
    assert _value("security.mean_time_to_contain", ALL) == Fraction(6 + 7 + 6, 3)
    assert _value("security.mean_time_to_remediate", ALL) == Fraction(Fraction(3, 2) + 6, 2)
    # Due in the window: web-01 (met), db-02 (still open: missed), mail-01 (late: missed);
    # the accepted intranet risk is excluded.
    assert _value("security.vulnerability_remediation_sla_rate", ALL) == Fraction(1, 3)
    assert _value("security.critical_vulnerability_count", ALL) == 1
    # The edr_coverage failure was re-tested and passed: its latest test counts.
    assert _value("security.security_control_compliance", ALL) == 1


def test_windows_select_by_their_own_timestamp() -> None:
    assert _value("security.security_incident_count", EARLY) == 2
    assert _value("security.mean_time_to_detect", EARLY) == 6
    assert _value("security.vulnerability_remediation_sla_rate", EARLY) == 1
    assert _value("security.critical_vulnerability_count", EARLY) == 1
    assert _value("security.security_control_compliance", EARLY) == Fraction(1, 2)
    # At 39 h web-01 is being remediated and db-02 is open: both count.
    assert _value("security.critical_vulnerability_count", Window(T0, T0 + 39 * H)) == 2
    # Before the web-01 vulnerability is discovered, no critical vulnerability exists.
    assert _value("security.critical_vulnerability_count", Window(T0, T0 + 11 * H)) == 0


def test_an_empty_population_is_undefined_and_phishing_is_not_derivable() -> None:
    quiet = Window(T0 - 2 * D, T0 - D)
    results = {r.metric_id: r for r in measure_all(_facts(), quiet)}
    assert results["security.security_incident_count"].value == 0
    for metric_id in ("security.mean_time_to_detect", "security.mean_time_to_contain",
                      "security.mean_time_to_remediate", "security.security_control_compliance",
                      "security.vulnerability_remediation_sla_rate"):
        assert (results[metric_id].status, results[metric_id].value) == (Status.UNDEFINED, None)
    phishing = results["security.phishing_failure_rate"]
    assert (phishing.status, phishing.evidence) == (Status.NOT_DERIVABLE, None)
    assert phishing.reason == BY_ID["security.phishing_failure_rate"].note


def test_a_benign_alert_escalated_in_error_is_an_incident_without_onset() -> None:
    facts = _facts("confirm")
    assert _value("security.security_incident_count", ALL, facts) == 4
    # No onset, so the time to detect is unchanged.
    assert _value("security.mean_time_to_detect", ALL, facts) == Fraction(88, 3)


def _vulnerability(due_hours: int, *transitions: tuple[int, str, str]) -> VulnerabilityFacts:
    return VulnerabilityFacts(
        id=f"v{due_hours}{len(transitions)}", severity="high", discovered_at=T0,
        sla_due_at=T0 + due_hours * H,
        transitions=tuple(Transition(T0 + at * H, trigger, "open", to)
                          for at, trigger, to in transitions))


def test_the_sla_rate_judges_each_vulnerability_at_its_due_date() -> None:
    facts = SecurityFacts(onsets={}, detections=(), incidents=(), control_tests=(), vulnerabilities=(
        _vulnerability(10, (10, "remediate", "remediated")),        # met, exactly at due
        _vulnerability(10, (11, "remediate", "remediated")),        # late
        _vulnerability(10, (5, "accept_risk", "risk_accepted")),    # excluded
        _vulnerability(10, (12, "accept_risk", "risk_accepted")),   # accepted after due: missed
        _vulnerability(40, (1, "remediate", "remediated")),         # due after the window
    ))
    window = Window(T0, T0 + D)
    assert _value("security.vulnerability_remediation_sla_rate", window, facts) == Fraction(1, 3)


def test_the_latest_control_test_in_the_window_decides() -> None:
    def test(control: str, hours: int, state: str) -> ControlTestFacts:
        return ControlTestFacts(f"{control}{hours}", control,
                                Transition(T0 + hours * H, "x", "scheduled", state))

    facts = SecurityFacts(onsets={}, detections=(), incidents=(), vulnerabilities=(),
                          control_tests=(test("a", 1, "passed"), test("a", 5, "failed"),
                                         test("b", 2, "failed"), test("b", 3, "passed"),
                                         test("c", 30, "failed"),
                                         test("e", 1, "passed"), test("e", 2, "failed"),
                                         ControlTestFacts("d0", "d", None)))
    # Latest wins: a failed, b passed, e failed. Earliest-wins would give 2/3.
    assert _value("security.security_control_compliance", Window(T0, T0 + D), facts) == Fraction(1, 3)


def test_a_window_is_ordered_and_timezone_aware() -> None:
    with pytest.raises(ValueError, match="window"):
        Window(T0, T0)
    with pytest.raises(ValueError, match="window"):
        Window(datetime(2027, 3, 1), datetime(2027, 3, 2))
    assert not ALL.contains(None)
