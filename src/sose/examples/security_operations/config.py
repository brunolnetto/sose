"""Configuration of the canonical Security Operations reference run (#736).

The canonical run is deterministic: each configured threat states how it is
first detected and the verdict of each of its detections, each vulnerability its
outcome and each control test its result; the delays state when each step
happens. Every value is an assumed, synthetic parameter (EvidenceClass
``assumed``), never an empirical frequency or duration. The SLA policy is a
configured input: it sets each vulnerability's due date, it is not an outcome.

Every delay and offset is a whole number of ticks, so each step happens exactly at
its configured instant and no time is quantized in the canonical run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.domain.config import DomainConfig

ORIGIN = datetime(2027, 3, 1, 9, tzinfo=UTC)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

Detection = Literal["alert", "hunt", "undetected"]
Verdict = Literal["confirm", "dismiss"]
Severity = Literal["critical", "high", "medium", "low"]
VulnerabilityOutcome = Literal["remediated", "risk_accepted", "open"]
DismissalReason = Literal["benign_activity", "duplicate", "insufficient_evidence"]
Action = Literal["isolate_host", "disable_account", "block_indicator"]
TestResult = Literal["pass", "fail"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Delays(_Frozen):
    """Time a step takes once it can start (assumed parameters)."""

    alert: timedelta = Field(default=6 * HOUR, gt=timedelta(0))
    hunt_interval: timedelta = Field(default=2 * DAY, gt=timedelta(0))
    triage: timedelta = Field(default=2 * HOUR, gt=timedelta(0))
    contain: timedelta = Field(default=4 * HOUR, gt=timedelta(0))
    eradicate: timedelta = Field(default=DAY, gt=timedelta(0))
    close: timedelta = Field(default=2 * DAY, gt=timedelta(0))


class SlaPolicy(_Frozen):
    """Remediation time allowed per severity (an assumed policy, shortened for a short run)."""

    critical: timedelta = Field(default=2 * DAY, gt=timedelta(0))
    high: timedelta = Field(default=5 * DAY, gt=timedelta(0))
    medium: timedelta = Field(default=10 * DAY, gt=timedelta(0))
    low: timedelta = Field(default=20 * DAY, gt=timedelta(0))

    def due(self, severity: str) -> timedelta:
        return getattr(self, severity)


class ThreatCase(_Frozen):
    """One adversary activity: its true onset, how it is first detected, and each verdict.

    ``detection`` is how the first detection happens: an ``alert`` fires
    ``delays.alert`` after the onset, a ``hunt`` finds it at the first sweep after
    the onset, or it stays ``undetected``. After a dismissed detection the next
    sweep finds it again, until ``verdicts`` is exhausted.
    """

    asset: str = Field(min_length=1)
    technique: str = Field(min_length=1)
    onset_after: timedelta = Field(ge=timedelta(0))
    detection: Detection = "alert"
    verdicts: tuple[Verdict, ...] = ("confirm",)
    containment_action: Action = "isolate_host"

    @model_validator(mode="after")
    def _verdicts(self) -> ThreatCase:
        if self.detection == "undetected" and self.verdicts:
            raise ValueError("an undetected threat has no verdict")
        if self.detection != "undetected" and not self.verdicts:
            raise ValueError("a detected threat needs a verdict per detection")
        if any(verdict == "confirm" for verdict in self.verdicts[:-1]):
            raise ValueError("only the last detection of a threat can be confirmed")
        return self


class BenignAlert(_Frozen):
    """An alert that no threat caused; triage usually dismisses it as a false positive."""

    asset: str = Field(min_length=1)
    signal: str = Field(min_length=1)
    fires_after: timedelta = Field(ge=timedelta(0))
    verdict: Verdict = "dismiss"
    reason: DismissalReason = "benign_activity"
    containment_action: Action = "block_indicator"


class VulnerabilityCase(_Frozen):
    """A weakness a scan discovers, and what becomes of it (times count from discovery)."""

    asset: str = Field(min_length=1)
    severity: Severity
    discovered_after: timedelta = Field(ge=timedelta(0))
    outcome: VulnerabilityOutcome = "remediated"
    start_after: timedelta = Field(default=DAY, gt=timedelta(0))
    fixed_after: timedelta = Field(default=2 * DAY, gt=timedelta(0))

    @model_validator(mode="after")
    def _ordered(self) -> VulnerabilityCase:
        if self.outcome == "remediated" and self.fixed_after <= self.start_after:
            raise ValueError("a fix is verified after its remediation starts")
        return self


class ControlSpec(_Frozen):
    key: str = Field(min_length=1)
    family: str = Field(min_length=1)


class ControlTestCase(_Frozen):
    control: str = Field(min_length=1)
    after: timedelta = Field(gt=timedelta(0))
    result: TestResult = "pass"


DEFAULT_THREATS = (
    ThreatCase(asset="web-01", technique="exploit_public_application", onset_after=3 * HOUR),
    ThreatCase(asset="laptop-07", technique="phishing_payload", onset_after=5 * HOUR,
               containment_action="disable_account"),
    ThreatCase(asset="db-02", technique="credential_access", onset_after=20 * HOUR,
               detection="hunt", verdicts=("dismiss", "confirm")),
    ThreatCase(asset="build-03", technique="persistence", onset_after=30 * HOUR,
               detection="undetected", verdicts=()),
)
DEFAULT_BENIGN = (
    BenignAlert(asset="vpn-gw", signal="impossible_travel", fires_after=10 * HOUR),
)
DEFAULT_VULNERABILITIES = (
    VulnerabilityCase(asset="web-01", severity="critical", discovered_after=12 * HOUR,
                      start_after=12 * HOUR, fixed_after=36 * HOUR),
    VulnerabilityCase(asset="db-02", severity="critical", discovered_after=DAY, outcome="open"),
    VulnerabilityCase(asset="mail-01", severity="high", discovered_after=timedelta(0),
                      start_after=DAY, fixed_after=6 * DAY),
    VulnerabilityCase(asset="intranet", severity="medium", discovered_after=6 * HOUR,
                      outcome="risk_accepted", start_after=2 * DAY),
)
DEFAULT_CONTROLS = (
    ControlSpec(key="mfa_enforcement", family="access_control"),
    ControlSpec(key="edr_coverage", family="endpoint"),
    ControlSpec(key="backup_restore", family="resilience"),
)
DEFAULT_CONTROL_TESTS = (
    ControlTestCase(control="mfa_enforcement", after=DAY),
    ControlTestCase(control="edr_coverage", after=2 * DAY, result="fail"),
    ControlTestCase(control="backup_restore", after=3 * DAY),
    ControlTestCase(control="edr_coverage", after=5 * DAY),
)


class SecurityOperationsConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = HOUR
    random_seed: int = 736
    analysts: int = Field(default=2, gt=0)
    delays: Delays = Delays()
    sla: SlaPolicy = SlaPolicy()
    threats: tuple[ThreatCase, ...] = DEFAULT_THREATS
    benign_alerts: tuple[BenignAlert, ...] = DEFAULT_BENIGN
    vulnerabilities: tuple[VulnerabilityCase, ...] = DEFAULT_VULNERABILITIES
    controls: tuple[ControlSpec, ...] = DEFAULT_CONTROLS
    control_tests: tuple[ControlTestCase, ...] = DEFAULT_CONTROL_TESTS

    @model_validator(mode="after")
    def _consistent(self) -> SecurityOperationsConfig:
        if self.start_at.tzinfo is None:
            raise ValueError("start_at is timezone-aware")
        keys = [control.key for control in self.controls]
        if len(set(keys)) != len(keys):
            raise ValueError("control keys are unique")
        unknown = sorted({test.control for test in self.control_tests} - set(keys))
        if unknown:
            raise ValueError(f"control tests name unknown controls: {unknown}")
        misaligned = sorted(name for name, value in self._durations() if value % self.tick_step)
        if misaligned:
            raise ValueError(f"these times are not whole ticks: {misaligned}")
        return self

    def _durations(self):
        yield from ((f"delays.{name}", value) for name, value in self.delays)
        yield from ((f"sla.{name}", value) for name, value in self.sla)
        for index, threat in enumerate(self.threats):
            yield f"threats[{index}].onset_after", threat.onset_after
        for index, alert in enumerate(self.benign_alerts):
            yield f"benign_alerts[{index}].fires_after", alert.fires_after
        for index, item in enumerate(self.vulnerabilities):
            for name in ("discovered_after", "start_after", "fixed_after"):
                yield f"vulnerabilities[{index}].{name}", getattr(item, name)
        for index, test in enumerate(self.control_tests):
            yield f"control_tests[{index}].after", test.after

    def first_sweep_after(self, at: datetime) -> datetime:
        """The first scheduled hunt sweep strictly after ``at`` (sweeps run every interval)."""
        interval = self.delays.hunt_interval
        return self.start_at + ((at - self.start_at) // interval + 1) * interval
