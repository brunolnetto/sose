"""Seed and reconcile the canonical Security Operations reference run (#736).

``seed`` records the configured threats (``pending`` until their true onset), the
controls and their scheduled tests, and defines the durable analyst pool.
``reconcile`` runs once per job tick and takes every step due at the engine's
logical ``now``:

- a threat begins (``onset``) at its configured onset;
- its first detection is an alert ``delays.alert`` after the onset, or a hunt
  finding at the first sweep after the onset; after a dismissed detection the
  first sweep after the dismissal finds it again, while verdicts remain;
- a benign alert fires at its configured time, with no threat behind it;
- detections are triaged and incidents handled as ``response.py`` describes,
  with the configured verdict and containment action;
- a vulnerability is discovered with its SLA due date, then remediated (the fix
  verified by a rescan), accepted as a risk, or left open;
- a control test passes or fails at its scheduled time.

All progress is read back from the store, so a restarted job resumes where the
previous one stopped, and a replayed tick changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sose.core.entity_reads import entity_reads_of
from sose.core.runtime import ResourceDefinition
from sose.domain.entity import Entity

from . import identity, lifecycle
from . import vocabulary as v
from .config import BenignAlert, SecurityOperationsConfig, ThreatCase, VulnerabilityCase
from .entities import new_entity
from .response import Response, advance_detections

RISK_ACCEPTANCE = timedelta(days=90)


@dataclass(frozen=True, slots=True)
class SecurityOperationsSeed:
    """The bootstrap state of a canonical run: the job that owns its records."""

    owner_id: str


def define_analysts(uow: Any, config: SecurityOperationsConfig) -> None:
    uow.save_resource_definition(ResourceDefinition(v.ANALYST_RESOURCE, capacity=config.analysts))


def seed(persistence: Any, config: SecurityOperationsConfig, owner_id: str) -> SecurityOperationsSeed:
    """Record threats, controls and control tests, and define the analyst pool."""
    at = config.start_at
    records = [
        *(new_entity(v.THREAT, identity.threat_id(owner_id, ordinal), {
            "owner_id": owner_id, "ordinal": ordinal, "asset": case.asset,
            "technique": case.technique,
            "planned_onset_at": (at + case.onset_after).isoformat(),
        }, at) for ordinal, case in enumerate(config.threats)),
        *(new_entity(v.CONTROL, identity.control_id(owner_id, control.key),
                     {"owner_id": owner_id, "key": control.key, "family": control.family}, at)
          for control in config.controls),
        *(new_entity(v.CONTROL_TEST, identity.control_test_id(owner_id, ordinal), {
            "owner_id": owner_id, "ordinal": ordinal,
            "control_id": identity.control_id(owner_id, test.control),
            "scheduled_at": (at + test.after).isoformat(),
        }, at) for ordinal, test in enumerate(config.control_tests)),
    ]
    with persistence.transaction() as uow:
        for record in records:
            if uow.get_entity(record.entity_type, record.id) is None:
                uow.save_entity(record)
        define_analysts(uow, config)
    return SecurityOperationsSeed(owner_id=owner_id)


class ScriptedResponder:
    """Verdicts and containment actions read from the configuration."""

    def __init__(self, store: Any, config: SecurityOperationsConfig) -> None:
        self.store, self.config = store, config

    def _case(self, record: Entity) -> ThreatCase | BenignAlert:
        threat_id = record.attributes["threat_id"]
        if threat_id is None:
            detection = self.store.entity(v.DETECTION, record.attributes.get("detection_id", record.id))
            return self.config.benign_alerts[detection.attributes["ordinal"]]
        threat = self.store.entity(v.THREAT, threat_id)
        return self.config.threats[threat.attributes["ordinal"]]

    def verdict(self, detection: Entity) -> tuple[str, str | None]:
        case = self._case(detection)
        if isinstance(case, BenignAlert):
            return case.verdict, case.reason
        verdict = case.verdicts[detection.attributes["ordinal"]]
        return verdict, None if verdict == "confirm" else "benign_activity"

    def containment_action(self, incident: Entity) -> str:
        return self._case(incident).containment_action


def _detections(store: Any, threat: Entity) -> list[Entity]:
    store = entity_reads_of(store)
    found, ordinal = [], 0
    while (detection := store.entity(v.DETECTION, identity.detection_id(threat.id, ordinal))):
        found.append(detection)
        ordinal += 1
    return found


def next_detection_at(config: SecurityOperationsConfig, case: ThreatCase, onset: datetime,
                      detections: list[Entity]) -> datetime | None:
    """When the next detection of a threat is observed, or ``None`` if no more is owed."""
    if len(detections) >= len(case.verdicts):
        return None
    if not detections:
        if case.detection == "alert":
            return onset + config.delays.alert
        return config.first_sweep_after(onset)
    last = detections[-1]
    return config.first_sweep_after(last.updated_at) if last.state == "dismissed" else None


def _threat(engine: Any, config: SecurityOperationsConfig, owner: str, ordinal: int,
            case: ThreatCase) -> list[Entity]:
    store, now = engine.persistence, lifecycle.now(engine)
    threat = store.entity(v.THREAT, identity.threat_id(owner, ordinal))
    onset = datetime.fromisoformat(threat.attributes["planned_onset_at"])
    if threat.state == "pending" and onset <= now:
        threat = lifecycle.dispatch(engine, threat, "onset")
    if threat.state == "pending":
        return []
    detections = _detections(store, threat)
    due = next_detection_at(config, case, onset, detections)
    if due is not None and due <= now and threat.state == "active":
        n = len(detections)
        source = "alert" if n == 0 and case.detection == "alert" else "hunt"
        detections.append(lifecycle.record_detection(
            engine, identity.detection_id(threat.id, n), ordinal=n, source=source,
            asset=case.asset, signal=f"{source}:{case.technique}", threat_id=threat.id))
    return detections


def _benign(engine: Any, config: SecurityOperationsConfig, owner: str, ordinal: int,
            alert: BenignAlert) -> list[Entity]:
    detection_id = identity.benign_detection_id(owner, ordinal)
    detection = engine.persistence.entity(v.DETECTION, detection_id)
    if detection is None and config.start_at + alert.fires_after <= lifecycle.now(engine):
        detection = lifecycle.record_detection(
            engine, detection_id, ordinal=ordinal, source="alert", asset=alert.asset,
            signal=f"alert:{alert.signal}", threat_id=None)
    return [] if detection is None else [detection]


def _vulnerability_step(engine: Any, item: Entity, case: VulnerabilityCase) -> bool:
    now = lifecycle.now(engine)
    if item.state == "open" and case.outcome != "open" and item.created_at + case.start_after <= now:
        if case.outcome == "risk_accepted":
            lifecycle.dispatch(engine, item, "accept_risk", approver="ciso",
                               expires_at=(now + RISK_ACCEPTANCE).isoformat())
        else:
            lifecycle.dispatch(engine, item, "start_remediation")
        return True
    if item.state == "remediating" and item.created_at + case.fixed_after <= now:
        lifecycle.dispatch(engine, item, "remediate", scan_id=f"rescan:{item.id}")
        return True
    return False


def _vulnerability(engine: Any, config: SecurityOperationsConfig, owner: str, ordinal: int,
                   case: VulnerabilityCase) -> None:
    now = lifecycle.now(engine)
    vulnerability_id = identity.vulnerability_id(owner, ordinal)
    item = engine.persistence.entity(v.VULNERABILITY, vulnerability_id)
    if item is None:
        if config.start_at + case.discovered_after > now:
            return
        item = lifecycle.save_once(engine, new_entity(v.VULNERABILITY, vulnerability_id, {
            "owner_id": owner, "ordinal": ordinal, "asset": case.asset, "severity": case.severity,
            "sla_due_at": (now + config.sla.due(case.severity)).isoformat(),
        }, now), ("asset", "severity"))
    while _vulnerability_step(engine, item, case):
        item = engine.persistence.entity(v.VULNERABILITY, vulnerability_id)


def _control_test(engine: Any, config: SecurityOperationsConfig, owner: str, ordinal: int) -> None:
    test = engine.persistence.entity(v.CONTROL_TEST, identity.control_test_id(owner, ordinal))
    if test.state != "scheduled" or datetime.fromisoformat(
            test.attributes["scheduled_at"]) > lifecycle.now(engine):
        return
    if config.control_tests[ordinal].result == "pass":
        lifecycle.dispatch(engine, test, "pass_test", evidence=f"evidence:{test.id}")
    else:
        lifecycle.dispatch(engine, test, "fail_test", finding=f"finding:{test.id}")


def reconcile(persistence: Any, engine: Any, backend: Any, config: SecurityOperationsConfig,
              bootstrap: SecurityOperationsSeed) -> None:
    """Take every step of the configured run that is due at the engine's ``now``."""
    owner = bootstrap.owner_id
    detections: list[Entity] = []
    for ordinal, case in enumerate(config.threats):
        detections += _threat(engine, config, owner, ordinal, case)
    for ordinal, alert in enumerate(config.benign_alerts):
        detections += _benign(engine, config, owner, ordinal, alert)
    response = Response(engine, backend, config, ScriptedResponder(persistence, config), v.THREAT)
    advance_detections(response, detections)
    for ordinal, case in enumerate(config.vulnerabilities):
        _vulnerability(engine, config, owner, ordinal, case)
    for ordinal in range(len(config.control_tests)):
        _control_test(engine, config, owner, ordinal)
