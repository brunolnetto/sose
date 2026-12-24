"""Production incidents and their recovery (#735), shared by both run modes.

A deployment that fails in its bake window opens one incident at the next
planning boundary; its ``detected_at`` is the time of the deployment's ``fail``
transition. The incident waits for the ``on_call_responder``. Once a responder
is granted, it is ``engage``-d with a recovery method:

- ``rollback``: one rollback deployment, under the deploy lock, removes the
  faulty releases of the flow; the incident is restored when it goes live;
- ``hotfix``: the responder writes a hotfix change, which goes through an
  expedited review, CI, its own release and deployment; the incident is
  restored when the hotfix deployment passes its bake window. A hotfix whose
  build fails, whose rollout is withdrawn or whose deployment fails makes the
  responder ``fall_back`` to a rollback.

The responder is held until the incident is restored.
"""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .delivery import open_change
from .entities import DeliveryDeployment, DeliveryIncident
from .foundation import URGENT, acquire, create, dispatch, release, save_once
from .identity import (
    CHANGE,
    DEPLOYMENT,
    HOTFIX,
    INCIDENT,
    RELEASE,
    RESPONDER,
    ROLLBACK,
    hotfix_change_id,
    incident_id,
    release_id,
    rollback_deployment_id,
)


def open_incident(step, failed: Entity) -> Entity:
    """The incident a failed (non-remediation) deployment opens, once."""
    existing = step.persistence.entity(INCIDENT, incident_id(failed.id))
    if existing is not None:
        return existing
    return save_once(step.persistence, step.engine, create(
        step.engine, DeliveryIncident, (failed.id,), "open", {
            "flow_id": failed.attributes["flow_id"], "deployment_id": failed.id,
            "release_id": failed.attributes["release_id"],
            "detected_at": failed.updated_at.isoformat(), "method": None, "fell_back": False,
            "responder_reservation_id": None, "restored_by": None}))


def _hotfix_failed(persistence, incident: Entity) -> bool:
    persistence = entity_reads_of(persistence)
    change = persistence.entity(CHANGE, hotfix_change_id(incident.id))
    if change is None:
        return False
    if change.state in {"abandoned", "withdrawn"}:
        return True
    hotfix_release = persistence.entity(RELEASE, release_id(change.id))
    return hotfix_release is not None and hotfix_release.state == "faulty"


def finish_incident(step, incident: Entity) -> Entity:
    """Fall back from a failed hotfix; return the responder of a restored incident."""
    if incident.state == "restored":
        release(step.engine, step.backend, RESPONDER, incident)
    elif (incident.state == "mitigating" and incident.attributes["method"] == HOTFIX
          and _hotfix_failed(step.persistence, incident)):
        incident = dispatch(step.engine, incident, "fall_back")
    return incident


def start_incident(step, incident: Entity) -> Entity:
    """Engage a responder, then start the chosen remediation (once)."""
    if incident.state == "open":
        reservation = acquire(step.engine, step.backend, RESPONDER, incident, URGENT)
        if reservation is None:
            return incident
        incident = dispatch(step.engine, incident, "engage", reservation_id=reservation.reservation_id,
                            method=step.script.recovery(incident))
    if incident.state != "mitigating":
        return incident
    if incident.attributes["method"] == ROLLBACK:
        _ensure_rollback(step, incident)
    else:
        open_change(step, key=(HOTFIX, incident.id), flow_id=incident.attributes["flow_id"],
                    kind=HOTFIX, submit_at=step.engine.context.clock.now, incident=incident.id)
    return incident


def _ensure_rollback(step, incident: Entity) -> Entity:
    existing = step.persistence.entity(DEPLOYMENT, rollback_deployment_id(incident.id))
    if existing is not None:
        return existing
    return save_once(step.persistence, step.engine, create(
        step.engine, DeliveryDeployment, (ROLLBACK, incident.id), "queued", {
            "flow_id": incident.attributes["flow_id"], "release_id": None, "change_id": None,
            "kind": ROLLBACK, "incident_id": incident.id, "attempt": 0,
            "lock_reservation_id": None}))
