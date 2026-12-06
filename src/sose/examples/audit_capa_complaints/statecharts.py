"""Audit, finding, complaint and CAPA lifecycles (#738).

The charts are the legal topology of the process; their states, events, guards and
invariants are documented in ``docs/examples/audit-capa-complaints/specification.md``,
section 5. They are deterministic: the canonical configuration or a workload
decision chooses each path, and the reconciler dispatches the event it takes.

Guards read event keywords, never other aggregates: the caller passes what it
observed (the engineer reservation it holds, the CAPA it opened, the verification
that closed that CAPA), and the Engine hands the same keywords to the guard and to
the executed action. An event the state or a guard does not allow is an error.
"""

from __future__ import annotations

from statemachine import State, StateChart

from .vocabulary import (
    AUDIT_CANCEL_REASONS,
    CAPA_CANCEL_REASONS,
    COMPLAINT_DISMISSAL_REASONS,
    GRADES,
    WITHDRAWAL_REASONS,
)

CLOSING_RESOLUTIONS = ("corrected", "capa_closed", "capa_cancelled")


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


class AuditChart(StateChart):
    """An internal audit: fieldwork led by an auditor, a report, closure once resolved."""

    allow_event_without_transition = False

    planned = State(initial=True)
    fieldwork = State()
    reported = State()
    closed = State(final=True)
    cancelled = State(final=True)

    start = planned.to(fieldwork, cond="has_lead_auditor", on="record_lead_auditor")
    report = fieldwork.to(reported, cond="has_scope", on="record_scope")
    close = reported.to(closed, cond="all_resolved")
    cancel = planned.to(cancelled, cond="has_cancel_reason", on="record_cancellation")

    def has_lead_auditor(self, lead_auditor: object = None, **_kwargs: object) -> bool:
        return _text(lead_auditor)

    def record_lead_auditor(self, lead_auditor: str, **_kwargs: object) -> None:
        self.model.attributes["lead_auditor"] = lead_auditor

    def has_scope(self, requirements_audited: object = None, **_kwargs: object) -> bool:
        return type(requirements_audited) is int and requirements_audited > 0

    def record_scope(self, requirements_audited: int, **_kwargs: object) -> None:
        self.model.attributes["requirements_audited"] = requirements_audited

    def all_resolved(self, open_nonconformities: object = None, **_kwargs: object) -> bool:
        return type(open_nonconformities) is int and open_nonconformities == 0

    def has_cancel_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in AUDIT_CANCEL_REASONS

    def record_cancellation(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["cancel_reason"] = reason


class FindingChart(StateChart):
    """A finding raised in fieldwork: graded at the report, then withdrawn or closed.

    ``confirm`` grades it a nonconformity and needs the CAPA opened for it;
    ``note`` keeps it as an observation (no CAPA); a nonconformity is withdrawn
    after a dispute, or closed once its CAPA is verified effective.
    """

    allow_event_without_transition = False

    raised = State(initial=True)
    nonconformity = State()
    observation = State(final=True)
    withdrawn = State(final=True)
    closed = State(final=True)

    confirm = raised.to(nonconformity, cond="graded_with_capa", on="record_grade")
    note = raised.to(observation, cond="has_rationale", on="record_rationale")
    withdraw = nonconformity.to(withdrawn, cond="has_withdrawal_reason", on="record_withdrawal")
    close = nonconformity.to(closed, cond="has_verification", on="record_verification")

    def graded_with_capa(self, grade: object = None, capa_id: object = None,
                         **_kwargs: object) -> bool:
        return grade in GRADES and _text(capa_id)

    def record_grade(self, grade: str, capa_id: str, **_kwargs: object) -> None:
        self.model.attributes["grade"] = grade
        self.model.attributes["capa_id"] = capa_id

    def has_rationale(self, rationale: object = None, **_kwargs: object) -> bool:
        return _text(rationale)

    def record_rationale(self, rationale: str, **_kwargs: object) -> None:
        self.model.attributes["rationale"] = rationale

    def has_withdrawal_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in WITHDRAWAL_REASONS

    def record_withdrawal(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["withdrawal_reason"] = reason

    def has_verification(self, verification: object = None, **_kwargs: object) -> bool:
        return _text(verification)

    def record_verification(self, verification: str, **_kwargs: object) -> None:
        self.model.attributes["verification"] = verification


class ComplaintFlow:
    """Guards and actions shared by the canonical and the workload complaint charts."""

    def has_duplicate(self, duplicate_of: object = None, **_kwargs: object) -> bool:
        return _text(duplicate_of)

    def record_duplicate(self, duplicate_of: str, **_kwargs: object) -> None:
        self.model.attributes["duplicate_of"] = duplicate_of

    def holds_engineer(self, engineer_request: object = None, engineer_reserved: bool = False,
                       **_kwargs: object) -> bool:
        return engineer_reserved is True and _text(engineer_request)

    def record_engineer(self, engineer_request: str, **_kwargs: object) -> None:
        self.model.attributes["engineer_request"] = engineer_request

    def has_root_cause(self, root_cause: object = None, capa_id: object = None,
                       **_kwargs: object) -> bool:
        return _text(root_cause) and (capa_id is None or _text(capa_id))

    def record_root_cause(self, root_cause: str, capa_id: str | None = None,
                          **_kwargs: object) -> None:
        self.model.attributes["root_cause"] = root_cause
        self.model.attributes["capa_id"] = capa_id

    def has_dismissal_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in COMPLAINT_DISMISSAL_REASONS

    def record_dismissal(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["dismissal_reason"] = reason

    def responded(self, resolution: object = None, **_kwargs: object) -> bool:
        return resolution == "response_sent"

    def resolved(self, resolution: object = None, **_kwargs: object) -> bool:
        return resolution in CLOSING_RESOLUTIONS

    def record_resolution(self, resolution: str, **_kwargs: object) -> None:
        self.model.attributes["resolution"] = resolution


class ComplaintChart(ComplaintFlow, StateChart):
    """A customer complaint: screened (a duplicate is merged), investigated, then closed.

    ``assign`` needs the engineer reservation it holds; ``substantiate`` needs a
    root cause (and names the CAPA it opened, if any); ``dismiss`` needs a reason.
    An unsubstantiated complaint closes with a response; a substantiated one once it
    is corrected or its CAPA is closed or cancelled.
    """

    allow_event_without_transition = False

    received = State(initial=True)
    merged = State(final=True)
    investigating = State()
    substantiated = State()
    unsubstantiated = State()
    closed = State(final=True)

    merge = received.to(merged, cond="has_duplicate", on="record_duplicate")
    assign = received.to(investigating, cond="holds_engineer", on="record_engineer")
    substantiate = investigating.to(substantiated, cond="has_root_cause", on="record_root_cause")
    dismiss = investigating.to(unsubstantiated, cond="has_dismissal_reason", on="record_dismissal")
    close = (
        unsubstantiated.to(closed, cond="responded", on="record_resolution")
        | substantiated.to(closed, cond="resolved", on="record_resolution")
    )


class CapaChart(StateChart):
    """A corrective and preventive action, from root-cause investigation to verified closure.

    ``approve_plan`` needs a root cause and an action plan; ``submit`` needs the
    implementation evidence; ``confirm_effective`` needs the effectiveness
    verification; ``reopen`` (an ineffective check) needs the gap found and sends
    the CAPA back to implementation; ``cancel`` needs a reason.
    """

    allow_event_without_transition = False

    investigating = State(initial=True)
    implementing = State()
    verifying = State()
    closed = State(final=True)
    cancelled = State(final=True)

    approve_plan = investigating.to(implementing, cond="has_plan", on="record_plan")
    submit = implementing.to(verifying, cond="has_evidence", on="record_evidence")
    confirm_effective = verifying.to(closed, cond="has_verification", on="record_verification")
    reopen = verifying.to(implementing, cond="has_gap", on="record_gap")
    cancel = (
        investigating.to(cancelled, cond="has_cancel_reason", on="record_cancellation")
        | implementing.to(cancelled, cond="has_cancel_reason", on="record_cancellation")
        | verifying.to(cancelled, cond="has_cancel_reason", on="record_cancellation")
    )

    def has_plan(self, root_cause: object = None, action_plan: object = None,
                 **_kwargs: object) -> bool:
        return _text(root_cause) and _text(action_plan)

    def record_plan(self, root_cause: str, action_plan: str, **_kwargs: object) -> None:
        self.model.attributes["root_cause"] = root_cause
        self.model.attributes["action_plan"] = action_plan

    def has_evidence(self, evidence: object = None, **_kwargs: object) -> bool:
        return _text(evidence)

    def record_evidence(self, evidence: str, **_kwargs: object) -> None:
        self.model.attributes["evidence"] = evidence

    def has_verification(self, verification: object = None, **_kwargs: object) -> bool:
        return _text(verification)

    def record_verification(self, verification: str, **_kwargs: object) -> None:
        self.model.attributes["verification"] = verification

    def has_gap(self, gap: object = None, **_kwargs: object) -> bool:
        return _text(gap)

    def record_gap(self, gap: str, **_kwargs: object) -> None:
        self.model.attributes["rounds"] = self.model.attributes.get("rounds", 0) + 1
        self.model.attributes["last_gap"] = gap

    def has_cancel_reason(self, reason: object = None, **_kwargs: object) -> bool:
        return reason in CAPA_CANCEL_REASONS

    def record_cancellation(self, reason: str, **_kwargs: object) -> None:
        self.model.attributes["cancel_reason"] = reason
