"""Hard invariants of a Security Operations run, checked against the store (#736).

``check_invariants`` returns one message per violation, each starting with the
code documented in ``docs/examples/security-operations/specification.md``,
section 7; an empty tuple means every invariant holds. The same checks serve
canonical runs (threats of type ``secops_threat``) and workload runs (threats of
type ``secops_workload_threat``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from sose.core.entity_reads import entity_reads_of

from . import identity
from . import vocabulary as v
from .config import SecurityOperationsConfig
from .history import SecurityFacts, read_facts
from .workload_chart import CASE_TYPE

# Incident state -> the state its threat must be in.
THREAT_STATE_OF = {"investigating": "active", "contained": "contained",
                   "eradicated": "eradicated", "closed": "eradicated"}


class Run:
    """What the checks read: the store, the facts and the records of one owner."""

    def __init__(self, store: Any, owner: str, config: SecurityOperationsConfig,
                 threat_type: str) -> None:
        store = entity_reads_of(store)
        self.store, self.config, self.threat_type = store, config, threat_type
        self.facts: SecurityFacts = read_facts(store, owner)
        self.records = {e.id: e for e in store.entities()
                        if e.attributes.get("owner_id") == owner}
        self.requests = {item.request_id for item in store.resource_reservations()}
        self.demands = {item.request_id for item in store.resource_demands()}


def _detected_after_onset(run: Run) -> Iterator[str]:
    for item in run.facts.detections:
        onset = None if item.threat_id is None else run.facts.onsets.get(item.threat_id)
        if item.threat_id is not None and (onset is None or item.detected_at <= onset):
            yield f"SECOPS-R1: detection {item.id} is observed before its threat's onset"


def _confirmed_iff_incident(run: Run) -> Iterator[str]:
    for item in run.facts.detections:
        incident = run.records.get(identity.incident_id(item.id))
        confirmed = run.records[item.id].state == "confirmed"
        if confirmed != (incident is not None) or (confirmed and (
                run.records[item.id].attributes.get("incident_id") != incident.id
                or incident.attributes["detection_id"] != item.id)):
            state, opened = run.records[item.id].state, incident is not None
            yield f"SECOPS-R2: detection {item.id} is {state} with incident opened={opened}"


def _threat_follows_incident(run: Run) -> Iterator[str]:
    for item in run.facts.incidents:
        if item.threat_id is None:
            continue
        threat = run.store.entity(run.threat_type, item.threat_id)
        expected = THREAT_STATE_OF[run.records[item.id].state]
        if threat is None or threat.state != expected:
            yield f"SECOPS-R3: incident {item.id} is {run.records[item.id].state} but its threat is not {expected}"


def _capacity(run: Run) -> Iterator[str]:
    held = sum(1 for item in run.store.resource_reservations()
               if item.resource_name == v.ANALYST_RESOURCE)
    capacity = next((item.capacity for item in run.store.resource_definitions()
                     if item.name == v.ANALYST_RESOURCE), 0)
    if held > capacity:
        yield f"SECOPS-R4: {held} analysts are reserved, more than the {capacity} in the pool"


def _holds_analyst(run: Run, detection: Any) -> bool | None:
    """Whether the detection must hold an analyst now; ``None`` while it may wait for one."""
    if detection.state == "new":
        return None
    if detection.state != "confirmed":
        return detection.state == "triaging"
    incident = run.records.get(identity.incident_id(detection.id))
    return incident is not None and incident.state == "investigating"


def _analyst_held_while_working(run: Run) -> Iterator[str]:
    for item in run.facts.detections:
        request = identity.analyst_request_id(item.id)
        must = _holds_analyst(run, run.records[item.id])
        if must is None:
            if request not in run.requests | run.demands:
                yield f"SECOPS-R5: new detection {item.id} has not asked for an analyst"
        elif must != (request in run.requests) or (not must and request in run.demands):
            yield f"SECOPS-R5: detection {item.id} holds an analyst={not must}, expected {must}"


def _one_live_detection(run: Run) -> Iterator[str]:
    by_threat: dict[str, list[Any]] = defaultdict(list)
    for item in run.facts.detections:
        if item.threat_id is not None:
            by_threat[item.threat_id].append(run.records[item.id])
    for threat_id, detections in by_threat.items():
        ordered = sorted(detections, key=lambda e: e.attributes["ordinal"])
        if any(e.state != "dismissed" for e in ordered[:-1]) or [
                e.attributes["ordinal"] for e in ordered] != list(range(len(ordered))):
            yield f"SECOPS-R6: threat {threat_id} has a detection after a live one"


def _sla_policy(run: Run) -> Iterator[str]:
    for item in run.facts.vulnerabilities:
        if item.sla_due_at != item.discovered_at + run.config.sla.due(item.severity):
            yield f"SECOPS-R7: vulnerability {item.id} has a due date off its severity's SLA"


def _tests_on_schedule(run: Run) -> Iterator[str]:
    for item in run.facts.control_tests:
        scheduled = datetime.fromisoformat(run.records[item.id].attributes["scheduled_at"])
        if item.completion is not None and item.completion.at < scheduled:
            yield f"SECOPS-R8: control test {item.id} completed before it was scheduled"


def _gaps(transitions, created_at: datetime) -> Iterator[tuple[str, Any]]:
    previous = created_at
    for item in transitions:
        yield item.trigger, item.at - previous
        previous = item.at


_DETECTION_DELAYS = {"confirm": "triage", "dismiss": "triage"}
_INCIDENT_DELAYS = {"contain": "contain", "eradicate": "eradicate", "close": "close"}


def _delays_respected(run: Run) -> Iterator[str]:
    delays = run.config.delays
    for record in run.facts.detections:
        for trigger, gap in _gaps(record.transitions, record.detected_at):
            if trigger in _DETECTION_DELAYS and gap < getattr(delays, _DETECTION_DELAYS[trigger]):
                yield f"SECOPS-R9: detection {record.id} took {trigger} before its delay"
    for incident in run.facts.incidents:
        for trigger, gap in _gaps(incident.transitions, incident.opened_at):
            if gap < getattr(delays, _INCIDENT_DELAYS[trigger]):
                yield f"SECOPS-R9: incident {incident.id} took {trigger} before its delay"


CHECKS: tuple[Callable[[Run], Iterator[str]], ...] = (
    _detected_after_onset, _confirmed_iff_incident, _threat_follows_incident, _capacity,
    _analyst_held_while_working, _one_live_detection, _sla_policy, _tests_on_schedule,
    _delays_respected,
)


def check_invariants(store: Any, owner: str, config: SecurityOperationsConfig,
                     threat_type: str = v.THREAT) -> tuple[str, ...]:
    """Every violation of the run owned by ``owner``; empty when all invariants hold."""
    run = Run(store, owner, config, threat_type)
    return tuple(message for check in CHECKS for message in check(run))


def violated_codes(violations: tuple[str, ...]) -> Counter:
    return Counter(message.split(":", 1)[0] for message in violations)


def check_job(job) -> tuple[str, ...]:
    """Every invariant of one job, canonical or workload, at its last completed tick."""
    state = job.state()
    config = job.definition.config_model.model_validate_json(state.config_json)
    threat_type = v.THREAT if state.workload_json is None else CASE_TYPE
    return check_invariants(job.domain_persistence, job.job_id, config, threat_type)
