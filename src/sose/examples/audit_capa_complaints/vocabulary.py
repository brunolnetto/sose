"""Vocabulary of the Audit, CAPA and complaints domain (#738).

The names below are the contract shared by the StateCharts, the entities, the
reconcilers, the history reader and the metric derivations. They are documented
in ``docs/examples/audit-capa-complaints/specification.md``.
"""

from __future__ import annotations

DOMAIN_NAME = "audit_capa_complaints"

# Entity types; each has a lifecycle.
AUDIT = "acc_audit"
FINDING = "acc_finding"
COMPLAINT = "acc_complaint"
CAPA = "acc_capa"
ENTITY_TYPES = (AUDIT, FINDING, COMPLAINT, CAPA)

# Internal audit: planned, fieldwork, report, closure once every nonconformity is resolved.
AUDIT_STATES = ("planned", "fieldwork", "reported", "closed", "cancelled")
AUDIT_EVENTS = ("start", "report", "close", "cancel")
AUDIT_CANCEL_REASONS = ("scope_change", "auditee_unavailable")

# Audit finding: raised in fieldwork, graded at the report, then resolved.
FINDING_STATES = ("raised", "nonconformity", "observation", "withdrawn", "closed")
FINDING_EVENTS = ("confirm", "note", "withdraw", "close")
GRADES = ("major", "minor")
WITHDRAWAL_REASONS = ("evidence_misread", "requirement_not_applicable")

# Customer complaint: screened, investigated by one engineer, upheld or rejected, closed.
COMPLAINT_STATES = ("received", "merged", "investigating", "substantiated", "unsubstantiated",
                    "closed")
COMPLAINT_EVENTS = ("merge", "assign", "substantiate", "dismiss", "close")
COMPLAINT_DISMISSAL_REASONS = ("no_defect_found", "misuse", "outside_warranty")
RESOLUTIONS = ("response_sent", "corrected", "capa_closed", "capa_cancelled")

# CAPA: root-cause investigation and plan, implementation, effectiveness verification.
CAPA_STATES = ("investigating", "implementing", "verifying", "closed", "cancelled")
CAPA_EVENTS = ("approve_plan", "submit", "confirm_effective", "reopen", "cancel")
CAPA_CANCEL_REASONS = ("finding_withdrawn", "superseded")
# What a CAPA answers; its due date is its opening plus the allowance of its basis.
CAPA_BASES = ("major", "minor", "complaint")

# Quality engineers are one pooled, durable resource: a complaint holds one engineer
# from the start of its investigation until its verdict.
ENGINEER_RESOURCE = "acc_quality_engineers"
