"""Hard invariants of an Audit, CAPA and complaints run, checked against the store (#738).

``check_invariants`` returns one message per violation, each starting with the
code documented in ``docs/examples/audit-capa-complaints/specification.md``,
section 7; an empty tuple means every invariant holds. The same checks serve
canonical runs and workload runs (complaints of type ``acc_workload_complaint``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

from sose.core.entity_reads import entity_reads_of

from . import identity
from . import vocabulary as v
from .config import AuditCapaComplaintsConfig
from .history import COMPLAINT_TYPES, Transition, owned, transitions_by_entity

RELEASED = frozenset({"merged", "substantiated", "unsubstantiated", "closed"})
CLOSED_BY_CAPA = {"capa_closed": "closed", "capa_cancelled": "cancelled"}


class Run:
    """What the checks read: the store, the transition log and the records of one owner."""

    def __init__(self, store: Any, owner: str, config: AuditCapaComplaintsConfig) -> None:
        store = entity_reads_of(store)
        self.store, self.config = store, config
        self.log = transitions_by_entity(store)
        self.records = {e.id: e for e in store.entities() if e.attributes.get("owner_id") == owner}
        self.audits = owned(store, owner, v.AUDIT)
        self.findings = owned(store, owner, v.FINDING)
        self.complaints = owned(store, owner, *COMPLAINT_TYPES)
        self.capas = owned(store, owner, v.CAPA)
        self.requests = {item.request_id for item in store.resource_reservations()}
        self.demands = {item.request_id for item in store.resource_demands()}

    def at(self, entity_id: str, trigger: str):
        return next((item.at for item in self.log[entity_id] if item.trigger == trigger), None)


def _raised_in_fieldwork(run: Run) -> Iterator[str]:
    for finding in run.findings:
        audit_id = finding.attributes["audit_id"]
        started, reported = run.at(audit_id, "start"), run.at(audit_id, "report")
        if started is None or finding.created_at < started or (
                reported is not None and finding.created_at > reported):
            yield f"ACC-R1: finding {finding.id} is raised outside its audit's fieldwork"


def _nonconformity_iff_capa(run: Run) -> Iterator[str]:
    for finding in run.findings:
        capa = run.records.get(identity.capa_id(finding.id))
        graded = finding.state in {"nonconformity", "withdrawn", "closed"}
        if graded != (capa is not None) or (graded and (
                finding.attributes.get("capa_id") != capa.id
                or capa.attributes["source_id"] != finding.id
                or capa.attributes["basis"] != finding.attributes["grade"])):
            yield f"ACC-R2: finding {finding.id} is {finding.state} with CAPA opened={capa is not None}"


def _due_by_policy(run: Run) -> Iterator[str]:
    for capa in run.capas:
        due = capa.created_at + run.config.allowance.due(capa.attributes["basis"])
        if capa.attributes["due_at"] != due.isoformat():
            yield f"ACC-R3: CAPA {capa.id} has a due date off the allowance of its basis"


def _capacity(run: Run) -> Iterator[str]:
    held = sum(1 for item in run.store.resource_reservations()
               if item.resource_name == v.ENGINEER_RESOURCE)
    capacity = next((item.capacity for item in run.store.resource_definitions()
                     if item.name == v.ENGINEER_RESOURCE), 0)
    if held > capacity:
        yield f"ACC-R4: {held} engineers are reserved, more than the {capacity} in the pool"


def _engineer_held_while_investigating(run: Run) -> Iterator[str]:
    for complaint in run.complaints:
        request = identity.engineer_request_id(complaint.id)
        holds = request in run.requests
        if complaint.state == "investigating" and not holds:
            yield f"ACC-R5: complaint {complaint.id} is investigated without an engineer"
        if complaint.state in RELEASED and (holds or request in run.demands):
            yield f"ACC-R5: complaint {complaint.id} is {complaint.state} and still holds an engineer"


def _withdrawn_iff_cancelled(run: Run) -> Iterator[str]:
    for capa in run.capas:
        source = run.records.get(capa.attributes["source_id"])
        withdrawn = source is not None and source.state == "withdrawn"
        if withdrawn != (capa.state == "cancelled"):
            yield f"ACC-R6: CAPA {capa.id} is {capa.state} but its source is not withdrawn"


def _closed_findings(run: Run) -> Iterator[str]:
    for finding in run.findings:
        capa = run.records.get(identity.capa_id(finding.id))
        if finding.state == "closed" and (capa is None or capa.state != "closed"):
            yield f"ACC-R7: finding {finding.id} is closed before its CAPA"


def _closed_audits(run: Run) -> Iterator[str]:
    for audit in run.audits:
        open_ones = [f for f in run.findings if f.attributes["audit_id"] == audit.id
                     and f.state in {"raised", "nonconformity"}]
        if audit.state == "closed" and open_ones:
            yield f"ACC-R7: audit {audit.id} is closed with {len(open_ones)} open finding(s)"


def _closed_complaints(run: Run) -> Iterator[str]:
    for complaint in run.complaints:
        expected = CLOSED_BY_CAPA.get(complaint.attributes.get("resolution"))
        capa_id = complaint.attributes.get("capa_id")
        if expected is not None and (capa_id is None or run.records[capa_id].state != expected):
            yield f"ACC-R7: complaint {complaint.id} is closed before its CAPA"


def _closure_follows_its_cause(run: Run) -> Iterator[str]:
    yield from _closed_findings(run)
    yield from _closed_audits(run)
    yield from _closed_complaints(run)


def _gaps(transitions: list[Transition], since) -> Iterator[tuple[str, timedelta]]:
    """Each state-changing trigger with the time since the state change before it.

    Workload decisions are self-loops (from_state == to_state); they change no state
    and are skipped.
    """
    previous = since
    for item in transitions:
        if item.from_state == item.to_state:
            continue
        yield item.trigger, item.at - previous
        previous = item.at


_CAPA_DELAYS = {"approve_plan": "plan", "submit": "implement", "confirm_effective": "verify",
                "reopen": "verify"}
_COMPLAINT_DELAYS = {"assign": "screen", "merge": "screen", "substantiate": "investigate",
                     "dismiss": "investigate"}


def _early(run: Run, record_id: str, transitions: list[Transition], since,
           delays: dict[str, str], kind: str) -> Iterator[str]:
    for trigger, gap in _gaps(transitions, since):
        if trigger in delays and gap < getattr(run.config.delays, delays[trigger]):
            yield f"ACC-R8: {kind} {record_id} took {trigger} before its delay"


def _delays_respected(run: Run) -> Iterator[str]:
    for capa in run.capas:
        yield from _early(run, capa.id, run.log[capa.id], capa.created_at, _CAPA_DELAYS, "CAPA")
    for complaint in run.complaints:
        transitions = [t for t in run.log[complaint.id] if t.trigger != "arrive"]
        received = run.at(complaint.id, "arrive") or complaint.created_at
        yield from _early(run, complaint.id, transitions, received, _COMPLAINT_DELAYS, "complaint")


CHECKS: tuple[Callable[[Run], Iterator[str]], ...] = (
    _raised_in_fieldwork, _nonconformity_iff_capa, _due_by_policy, _capacity,
    _engineer_held_while_investigating, _withdrawn_iff_cancelled, _closure_follows_its_cause,
    _delays_respected,
)


def check_invariants(store: Any, owner: str, config: AuditCapaComplaintsConfig) -> tuple[str, ...]:
    """Every violation of the run owned by ``owner``; empty when all invariants hold."""
    run = Run(store, owner, config)
    return tuple(message for check in CHECKS for message in check(run))


def violated_codes(violations: tuple[str, ...]) -> Counter:
    return Counter(message.split(":", 1)[0] for message in violations)


def check_job(job) -> tuple[str, ...]:
    """Every invariant of one job, canonical or workload, at its last completed tick."""
    state = job.state()
    config = job.definition.config_model.model_validate_json(state.config_json)
    return check_invariants(job.domain_persistence, job.job_id, config)
