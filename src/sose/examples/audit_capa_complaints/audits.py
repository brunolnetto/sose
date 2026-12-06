"""The audit and finding lifecycles of the canonical run (#738).

- an audit starts its fieldwork at its scheduled time (or is cancelled then);
- each configured finding is raised ``raised_after`` into the fieldwork;
- ``fieldwork`` after the start, every raised finding is graded, a nonconformity
  after its CAPA is opened, an observation noted, and the audit is reported with
  the number of requirements it examined;
- a disputed nonconformity is withdrawn ``delays.dispute`` after the report and its
  CAPA cancelled; any other is closed once its CAPA is closed;
- the audit is closed once no nonconformity of it is open.

Workload mode records no audit: audits are scheduled by a programme, not arrivals.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sose.domain.entity import Entity

from . import identity, lifecycle
from . import vocabulary as v
from .config import AuditCase, FindingCase
from .flow import Flow

LIVE_CAPA = frozenset({"investigating", "implementing", "verifying"})


def _planned(flow: Flow, case: AuditCase, audit: Entity) -> bool:
    if datetime.fromisoformat(audit.attributes["scheduled_at"]) > lifecycle.now(flow.engine):
        return False
    if case.cancelled:
        lifecycle.dispatch(flow.engine, audit, "cancel", reason="scope_change")
    else:
        lifecycle.dispatch(flow.engine, audit, "start", lead_auditor=case.lead_auditor)
    return True


def _grade(flow: Flow, finding: Entity, case: FindingCase) -> None:
    if case.grade == "observation":
        lifecycle.dispatch(flow.engine, finding, "note", rationale=f"observation:{case.requirement}")
        return
    capa = lifecycle.open_capa(flow.engine, finding, source_type="finding", basis=case.grade,
                               allowance=flow.config.allowance)
    lifecycle.dispatch(flow.engine, finding, "confirm", grade=case.grade, capa_id=capa.id)


def _fieldwork(flow: Flow, case: AuditCase, audit: Entity) -> bool:
    started = audit.updated_at
    for ordinal, item in enumerate(case.findings):
        if flow.due(started, item.raised_after):
            lifecycle.raise_finding(flow.engine, audit, ordinal, item.requirement)
    if not flow.due(started, case.fieldwork):
        return False
    for ordinal, item in enumerate(case.findings):
        finding = flow.store.entity(v.FINDING, identity.finding_id(audit.id, ordinal))
        if finding.state == "raised":
            _grade(flow, finding, item)
    lifecycle.dispatch(flow.engine, audit, "report", requirements_audited=case.requirements)
    return True


def _resolve(flow: Flow, finding: Entity, case: FindingCase) -> str:
    """Withdraw or close one nonconformity when due; cancel a withdrawn one's CAPA."""
    capa = flow.store.entity(v.CAPA, identity.capa_id(finding.id))
    if finding.state == "nonconformity":
        if case.disputed and flow.due(finding.updated_at, flow.config.delays.dispute):
            finding = lifecycle.dispatch(flow.engine, finding, "withdraw", reason="evidence_misread")
        elif capa.state == "closed":
            finding = lifecycle.dispatch(flow.engine, finding, "close",
                                         verification=capa.attributes["verification"])
    if finding.state == "withdrawn" and capa.state in LIVE_CAPA:
        lifecycle.dispatch(flow.engine, capa, "cancel", reason="finding_withdrawn")
    return finding.state


def _reported(flow: Flow, case: AuditCase, audit: Entity) -> bool:
    states = [_resolve(flow, flow.store.entity(v.FINDING, identity.finding_id(audit.id, n)), item)
              for n, item in enumerate(case.findings)]
    if "nonconformity" in states:
        return False
    lifecycle.dispatch(flow.engine, audit, "close", open_nonconformities=0)
    return True


def _settled(flow: Flow, case: AuditCase, audit: Entity) -> bool:
    return False


Step = Callable[[Flow, AuditCase, Entity], bool]
STEPS: dict[str, Step] = {
    "planned": _planned, "fieldwork": _fieldwork, "reported": _reported, "closed": _settled,
    "cancelled": _settled,
}


def advance_audit(flow: Flow, case: AuditCase, audit: Entity) -> None:
    """Take every step of one audit (and of its findings) due at ``now``."""
    while STEPS[audit.state](flow, case, audit):
        audit = flow.reread(audit)
