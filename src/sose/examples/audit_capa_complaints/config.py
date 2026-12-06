"""Configuration of the canonical Audit, CAPA and complaints reference run (#738).

The canonical run is deterministic: each configured audit states its schedule,
its sample of requirements and the findings its fieldwork raises (with their
grade, whether the auditee disputes them and how many effectiveness checks their
CAPA fails); each complaint states when it is received and the screening,
verdict and action it gets. Every value is an assumed, synthetic parameter
(EvidenceClass ``assumed``), never an empirical frequency or duration. The CAPA
allowance is a configured policy: it sets each CAPA's due date, it is not an
outcome. ``delivered_units_per_day`` is an exogenous input (the delivery volume
the complaint rate is normalized by); the domain does not simulate deliveries.

Every delay and offset is a whole number of ticks, so each step happens exactly at
its configured instant and no time is quantized in the canonical run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sose.domain.config import DomainConfig

ORIGIN = datetime(2027, 4, 5, 8, tzinfo=UTC)
DAY = timedelta(days=1)

Grade = Literal["major", "minor", "observation"]
Verdict = Literal["uphold", "reject"]
Action = Literal["raise_capa", "correct"]
DismissalReason = Literal["no_defect_found", "misuse", "outside_warranty"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Delays(_Frozen):
    """Time a step takes once it can start (assumed parameters)."""

    screen: timedelta = Field(default=DAY, gt=timedelta(0))
    investigate: timedelta = Field(default=2 * DAY, gt=timedelta(0))
    respond: timedelta = Field(default=DAY, gt=timedelta(0))
    plan: timedelta = Field(default=3 * DAY, gt=timedelta(0))
    implement: timedelta = Field(default=4 * DAY, gt=timedelta(0))
    verify: timedelta = Field(default=3 * DAY, gt=timedelta(0))
    dispute: timedelta = Field(default=2 * DAY, gt=timedelta(0))


class CapaAllowance(_Frozen):
    """Time allowed to close a CAPA, per basis (an assumed policy, shortened for a short run)."""

    major: timedelta = Field(default=12 * DAY, gt=timedelta(0))
    minor: timedelta = Field(default=20 * DAY, gt=timedelta(0))
    complaint: timedelta = Field(default=15 * DAY, gt=timedelta(0))

    def due(self, basis: str) -> timedelta:
        return getattr(self, basis)


class FindingCase(_Frozen):
    """One finding the fieldwork raises against one requirement, and what becomes of it.

    ``raised_after`` counts from the audit's start. A nonconformity (``major`` or
    ``minor``) opens a CAPA at the report; ``disputed`` withdraws it
    ``delays.dispute`` after the report, which cancels its CAPA;
    ``ineffective_rounds`` is how many effectiveness checks its CAPA fails.
    """

    requirement: str = Field(min_length=1)
    raised_after: timedelta = Field(default=timedelta(0), ge=timedelta(0))
    grade: Grade
    disputed: bool = False
    ineffective_rounds: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> FindingCase:
        if self.grade == "observation" and (self.disputed or self.ineffective_rounds):
            raise ValueError("an observation opens no CAPA and cannot be disputed")
        if self.disputed and self.ineffective_rounds:
            raise ValueError("a disputed finding is withdrawn before its CAPA is verified")
        return self


class AuditCase(_Frozen):
    """One internal audit: its area, schedule, sample of requirements and findings."""

    area: str = Field(min_length=1)
    lead_auditor: str = Field(default="lead-auditor", min_length=1)
    start_after: timedelta = Field(ge=timedelta(0))
    fieldwork: timedelta = Field(default=DAY, gt=timedelta(0))
    requirements: int = Field(gt=0)
    findings: tuple[FindingCase, ...] = ()
    cancelled: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> AuditCase:
        if any(item.raised_after >= self.fieldwork for item in self.findings):
            raise ValueError("a finding is raised during the audit's fieldwork")
        names = [item.requirement for item in self.findings]
        if len(set(names)) != len(names) or len(names) > self.requirements:
            raise ValueError("each finding names a distinct requirement of the audited sample")
        if self.cancelled and self.findings:
            raise ValueError("a cancelled audit raises no finding")
        return self


class ComplaintCase(_Frozen):
    """One customer complaint (times count from the run's start).

    ``duplicate_of`` names an earlier complaint (its index): screening merges the
    duplicate into it. Otherwise ``verdict`` decides the investigation, ``action``
    what an upheld complaint gets, and ``ineffective_rounds`` how many
    effectiveness checks its CAPA fails.
    """

    product: str = Field(min_length=1)
    channel: str = Field(default="email", min_length=1)
    received_after: timedelta = Field(ge=timedelta(0))
    duplicate_of: int | None = Field(default=None, ge=0)
    verdict: Verdict = "uphold"
    reason: DismissalReason = "no_defect_found"
    action: Action = "raise_capa"
    ineffective_rounds: int = Field(default=0, ge=0)


DEFAULT_AUDITS = (
    AuditCase(area="supplier_quality", start_after=DAY, fieldwork=2 * DAY, requirements=20,
              findings=(
                  FindingCase(requirement="8.4.1 supplier evaluation", grade="major",
                              ineffective_rounds=1),
                  FindingCase(requirement="7.1.5 calibration records", raised_after=DAY,
                              grade="minor", ineffective_rounds=1),
                  FindingCase(requirement="7.5.3 record retention", raised_after=DAY,
                              grade="observation"),
              )),
    AuditCase(area="production_floor", start_after=5 * DAY, requirements=10, findings=(
        FindingCase(requirement="8.5.1 work instructions", grade="minor", disputed=True),
        FindingCase(requirement="8.7 nonconforming output", grade="observation"),
    )),
    AuditCase(area="document_control", start_after=8 * DAY, requirements=15),
    AuditCase(area="design_controls", start_after=10 * DAY, requirements=12, cancelled=True),
)
DEFAULT_COMPLAINTS = (
    ComplaintCase(product="valve-a", channel="phone", received_after=2 * DAY),
    ComplaintCase(product="valve-a", received_after=2 * DAY, verdict="reject"),
    ComplaintCase(product="pump-b", channel="portal", received_after=3 * DAY, action="correct"),
    ComplaintCase(product="valve-a", channel="phone", received_after=4 * DAY, duplicate_of=0),
    ComplaintCase(product="pump-b", received_after=6 * DAY, ineffective_rounds=2),
)


class AuditCapaComplaintsConfig(DomainConfig):
    start_at: datetime = ORIGIN
    tick_step: timedelta = DAY
    random_seed: int = 738
    engineers: int = Field(default=2, gt=0)
    delays: Delays = Delays()
    allowance: CapaAllowance = CapaAllowance()
    audits: tuple[AuditCase, ...] = DEFAULT_AUDITS
    complaints: tuple[ComplaintCase, ...] = DEFAULT_COMPLAINTS
    delivered_units_per_day: int | None = Field(default=400, gt=0)

    @model_validator(mode="after")
    def _consistent(self) -> AuditCapaComplaintsConfig:
        if self.start_at.tzinfo is None:
            raise ValueError("start_at is timezone-aware")
        self._check_duplicates()
        delays = self.delays
        if delays.dispute >= delays.plan + delays.implement + delays.verify:
            raise ValueError("a dispute is settled before a CAPA can first be verified")
        misaligned = sorted(name for name, value in self._durations() if value % self.tick_step)
        if misaligned:
            raise ValueError(f"these times are not whole ticks: {misaligned}")
        return self

    def _check_duplicates(self) -> None:
        for index, item in enumerate(self.complaints):
            target = item.duplicate_of
            if target is None:
                continue
            if target >= index or self.complaints[target].duplicate_of is not None:
                raise ValueError("duplicate_of names an earlier complaint that is not a duplicate")
            if self.complaints[target].received_after > item.received_after:
                raise ValueError("a duplicate is received after the complaint it duplicates")

    def _durations(self):
        yield from ((f"delays.{name}", value) for name, value in self.delays)
        yield from ((f"allowance.{name}", value) for name, value in self.allowance)
        for index, audit in enumerate(self.audits):
            yield f"audits[{index}].start_after", audit.start_after
            yield f"audits[{index}].fieldwork", audit.fieldwork
            for number, finding in enumerate(audit.findings):
                yield f"audits[{index}].findings[{number}].raised_after", finding.raised_after
        for index, item in enumerate(self.complaints):
            yield f"complaints[{index}].received_after", item.received_after
