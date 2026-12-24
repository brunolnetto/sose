"""Workload mode of the Security Operations domain (#736, ADR-0012): a population of threats.

Opt-in: a job without ``[domain.workload]`` runs the canonical reference
unchanged. Workload threats use their own entity type and chart
(``workload_chart``); their detections and incidents are canonical records. The
workload seed defines the analyst pool, as the canonical seed does, but records
no configured threat, vulnerability or control. Every threat:

- begins (``pending -> active``) at its arrival time: the arrival is its true onset;
- at the next planning boundary takes the ``alerting`` decision: an alert is owed
  ``delays.alert`` after the onset, or the activity evades alerting;
- while nothing is owed or open about it, takes the ``hunt`` decision at each
  sweep strictly after its onset (and after the dismissal of its last detection):
  a ``found`` sweep owes a detection at the sweep;
- has each owed detection recorded once it is due, at the first planning
  boundary at or after it (steps are quantized by ``tick_step``, TRD-0007 §3.4);
- has each detection triaged by an analyst from the finite pool (``response.py``),
  with the ``triage`` decision as the verdict, and its incident handled as in the
  canonical run, with the case's ``containment_action``.

Each decision is keyed by the case's version when it is taken and recorded by the
transition it dispatches, so a retried or restarted tick never takes it twice.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sose.api import Entity, EntityType
from sose.core.entity_reads import entity_reads_of
from sose.workload.decisions import DecisionPoint, decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadRun, WorkloadSupport

from . import identity, lifecycle
from . import vocabulary as v
from .config import SecurityOperationsConfig
from .reconcile import define_analysts
from .response import Response, advance_detections
from .workload_chart import (
    ALERTING,
    CASE_TYPE,
    DECISION_POINTS,
    HUNT,
    TRIAGE,
    SecurityWorkloadThreatChart,
)

# Values a threat takes when the workload spec does not draw the attribute.
DEFAULTS: dict[str, object] = {"asset": "workstation", "technique": "malware",
                               "containment_action": "isolate_host"}
_LABEL = frozenset({"categorical", "constant"})
ATTRIBUTES = {"asset": _LABEL, "technique": _LABEL, "containment_action": _LABEL}


def threat_attributes(attributes: dict[str, object]) -> dict[str, object]:
    """The drawn attributes, completed with ``DEFAULTS`` and checked, plus the progress record."""
    values = {**DEFAULTS, **attributes}
    for name in ("asset", "technique"):
        if not isinstance(values[name], str) or not values[name]:
            raise ValueError(f"workload attribute {name!r} is a label, not {values[name]!r}")
    if values["containment_action"] not in v.CONTAINMENT_ACTIONS:
        raise ValueError(f"workload attribute 'containment_action' is "
                         f"{values['containment_action']!r}, not one of {v.CONTAINMENT_ACTIONS}")
    return {**{name: values[name] for name in DEFAULTS}, "owed_detections": 0,
            "detection_due_at": None, "last_sweep": 0, "triaged": 0}


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes=threat_attributes(attributes))


def seed(persistence, config: SecurityOperationsConfig, *, owner_id: str) -> None:
    """Define the analyst pool; workload mode records no configured case."""
    with persistence.transaction() as uow:
        define_analysts(uow, config)


class ThreatRun:
    """One reconciliation of the workload: decisions, detections and the response."""

    def __init__(self, engine: Any, config: SecurityOperationsConfig, run: WorkloadRun) -> None:
        self.engine, self.config, self.run = engine, config, run
        self.store = engine.persistence

    def decide(self, case: Entity, point: DecisionPoint, **kwargs: object) -> str:
        """Take one sampled decision at the case's version; its command is consumed once."""
        visit = case.version
        chosen = decide(self.engine, case, point=point, spec=self.run.spec,
                        domain=self.run.domain, visit=visit, event_kwargs=kwargs)
        command = self.engine.context.commands.create(
            chosen.event, target=case, correlation_id=case.id, payload=kwargs,
            key=("sose.workload.decision", case.id, point.name, visit))
        self.engine.dispatch(command, once=True)
        return chosen.event

    # --- the Responder of response.py -------------------------------------------------

    def verdict(self, detection: Entity) -> tuple[str, str | None]:
        case = self.store.entity(CASE_TYPE, detection.attributes["threat_id"])
        if case.attributes["triaged"] <= detection.attributes["ordinal"]:
            self.decide(case, TRIAGE)
            case = self.store.entity(CASE_TYPE, case.id)
        if case.attributes["last_verdict"] == "escalate":
            return "confirm", None
        return "dismiss", "benign_activity"

    def containment_action(self, incident: Entity) -> str:
        return self.store.entity(CASE_TYPE, incident.attributes["threat_id"]).attributes[
            "containment_action"]


def detections_of(store: Any, case: Entity) -> list[Entity]:
    store = entity_reads_of(store)
    found = []
    for ordinal in range(case.attributes["owed_detections"]):
        detection = store.entity(v.DETECTION, identity.detection_id(case.id, ordinal))
        if detection is None:
            break
        found.append(detection)
    return found


def _sweep(config: SecurityOperationsConfig, now: datetime) -> int | None:
    """The index of the hunt sweep running at ``now``, if one does."""
    elapsed = now - config.start_at
    if elapsed <= timedelta(0) or elapsed % config.delays.hunt_interval:
        return None
    return elapsed // config.delays.hunt_interval


def _huntable(case: Entity, detections: list[Entity], now: datetime) -> bool:
    """Nothing is owed or open about the threat, and its last detection was dismissed before now."""
    if "alerting" not in case.attributes or case.attributes["owed_detections"] > len(detections):
        return False
    if datetime.fromisoformat(case.attributes["arrived_at"]) >= now:
        return False
    return not detections or (detections[-1].state == "dismissed"
                              and detections[-1].updated_at < now)


def _observe(threats: ThreatRun, case: Entity) -> list[Entity]:
    """Take the alerting and hunt decisions due now, then record an owed detection when due."""
    now = lifecycle.now(threats.engine)
    if "alerting" not in case.attributes:
        due = datetime.fromisoformat(case.attributes["arrived_at"]) + threats.config.delays.alert
        threats.decide(case, ALERTING, due_at=due.isoformat())
        case = threats.store.entity(CASE_TYPE, case.id)
    detections = detections_of(threats.store, case)
    sweep = _sweep(threats.config, now)
    if sweep is not None and case.attributes["last_sweep"] < sweep and _huntable(
            case, detections, now):
        threats.decide(case, HUNT, sweep=sweep, due_at=now.isoformat())
        case = threats.store.entity(CASE_TYPE, case.id)
    owed = case.attributes["owed_detections"]
    if owed > len(detections) and datetime.fromisoformat(case.attributes["detection_due_at"]) <= now:
        n = len(detections)
        source = "alert" if n == 0 and case.attributes["alerting"] == "alert" else "hunt"
        detections.append(lifecycle.record_detection(
            threats.engine, identity.detection_id(case.id, n), ordinal=n, source=source,
            asset=case.attributes["asset"], signal=f"{source}:{case.attributes['technique']}",
            threat_id=case.id))
    return detections


def arrived_cases(persistence: Any, engine: Any, run: WorkloadRun) -> list[Entity]:
    """Every created threat, in arrival order.

    The driver schedules each arrival within the tick that creates the case, so a
    case is past its onset by the time the tick reconciles.
    """
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else cursor.attributes["next_index"]
    return [persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                           run.support, index))
            for index in range(created)]


def is_settled(store: Any, case: Entity) -> bool:
    """An eradicated threat whose incident is closed owes no further step."""
    store = entity_reads_of(store)
    return case.state == "eradicated" and store.entity(
        v.INCIDENT, case.attributes["incident_id"]).state == "closed"


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Observe every active threat, then advance every detection and incident."""
    threats = ThreatRun(engine, config, run)
    detections: list[Entity] = []
    for case in arrived_cases(persistence, engine, run):
        if case.state == "active":
            detections += _observe(threats, case)
        elif not is_settled(persistence, case):
            detections += detections_of(persistence, case)
    advance_detections(Response(engine, backend, config, threats, CASE_TYPE), detections)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, SecurityWorkloadThreatChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes=ATTRIBUTES,
    seed=seed,
    decision_points=DECISION_POINTS,
)
