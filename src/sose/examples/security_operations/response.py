"""Triage of a detection and response to its incident, shared by both run modes (#736).

A ``Responder`` supplies the two choices the process leaves open: the analyst's
verdict on a detection, and the containment action of an incident. Canonical
mode reads them from the configuration; workload mode samples the verdict
(``workload.py``). Every other step is fixed:

- a ``new`` detection waits for an analyst, then is ``assign``-ed (triage starts);
- ``delays.triage`` later it is dismissed (the analyst is released) or confirmed:
  the incident is saved first, then ``confirm`` records it;
- ``delays.contain`` after it opens, the incident is contained; then the threat
  that caused it (ground truth, if any) is contained and the analyst released;
- ``delays.eradicate`` later the incident is eradicated, then the threat;
- ``delays.close`` later the incident is closed after its review.

A step is due when the record's last transition (``updated_at``) is at least the
delay before ``now``. A step that touches two records is ordered so that a
retried tick completes it, and every side effect is idempotent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from sose.domain.entity import Entity

from . import identity, lifecycle
from . import vocabulary as v


class Responder(Protocol):
    def verdict(self, detection: Entity) -> tuple[str, str | None]: ...

    def containment_action(self, incident: Entity) -> str: ...


@dataclass(frozen=True, slots=True)
class Response:
    """What one reconciliation of the response needs."""

    engine: Any
    backend: Any
    config: Any
    responder: Responder
    threat_type: str

    @property
    def store(self) -> Any:
        return self.engine.persistence

    def due(self, entity: Entity, delay: timedelta) -> bool:
        return entity.updated_at + delay <= lifecycle.now(self.engine)

    def threat(self, record: Entity) -> Entity | None:
        threat_id = record.attributes["threat_id"]
        return None if threat_id is None else self.store.entity(self.threat_type, threat_id)


def advance_detection(response: Response, detection: Entity) -> None:
    """Take every step of one detection (and of its incident) due at ``now``."""
    while _DETECTION_STEPS[detection.state](response, detection):
        detection = response.store.entity(v.DETECTION, detection.id)


def _assign(response: Response, detection: Entity) -> bool:
    reservation = lifecycle.request_analyst(response.engine, response.backend, detection.id)
    if reservation is None:
        return False
    lifecycle.dispatch(response.engine, detection, "assign",
                       analyst_request=identity.analyst_request_id(detection.id),
                       analyst_reserved=True)
    return True


def _triage(response: Response, detection: Entity) -> bool:
    if not response.due(detection, response.config.delays.triage):
        return False
    verdict, reason = response.responder.verdict(detection)
    if verdict == "confirm":
        incident = lifecycle.open_incident(response.engine, detection)
        lifecycle.dispatch(response.engine, detection, "confirm", incident_id=incident.id)
    else:
        lifecycle.dispatch(response.engine, detection, "dismiss", reason=reason)
    return True


def _dismissed(response: Response, detection: Entity) -> bool:
    lifecycle.release_analyst(response.engine, response.backend, detection.id)
    return False


def _confirmed(response: Response, detection: Entity) -> bool:
    incident = response.store.entity(v.INCIDENT, identity.incident_id(detection.id))
    while _INCIDENT_STEPS[incident.state](response, incident):
        incident = response.store.entity(v.INCIDENT, incident.id)
    return False


def _investigating(response: Response, incident: Entity) -> bool:
    if not response.due(incident, response.config.delays.contain):
        return False
    lifecycle.dispatch(response.engine, incident, "contain",
                       action=response.responder.containment_action(incident))
    return True


def _threat_step(response: Response, incident: Entity, state: str, event: str) -> None:
    threat = response.threat(incident)
    if threat is not None and threat.state == state:
        lifecycle.dispatch(response.engine, threat, event, incident_id=incident.id)


def _contained(response: Response, incident: Entity) -> bool:
    _threat_step(response, incident, "active", "contain")
    lifecycle.release_analyst(response.engine, response.backend, incident.attributes["detection_id"])
    if not response.due(incident, response.config.delays.eradicate):
        return False
    lifecycle.dispatch(response.engine, incident, "eradicate")
    return True


def _eradicated(response: Response, incident: Entity) -> bool:
    _threat_step(response, incident, "contained", "eradicate")
    if not response.due(incident, response.config.delays.close):
        return False
    lifecycle.dispatch(response.engine, incident, "close")
    return True


def _closed(response: Response, incident: Entity) -> bool:
    return False


Step = Callable[[Response, Entity], bool]
_DETECTION_STEPS: dict[str, Step] = {
    "new": _assign, "triaging": _triage, "dismissed": _dismissed, "confirmed": _confirmed,
}
_INCIDENT_STEPS: dict[str, Step] = {
    "investigating": _investigating, "contained": _contained, "eradicated": _eradicated,
    "closed": _closed,
}


def advance_detections(response: Response, detections: list[Entity]) -> None:
    """Advance detections that hold or no longer need an analyst, then those still waiting.

    A dismissal or a containment in the first pass frees an analyst that the
    longest-waiting detection then takes in the same tick.
    """
    waiting = [detection for detection in detections if detection.state == "new"]
    for detection in detections:
        if detection.state != "new":
            advance_detection(response, detection)
    for detection in waiting:
        advance_detection(response, detection)
