"""Releases and their deployments to production (#735), shared by both run modes.

A merged change becomes one release (a versioned artifact). Each rollout
attempt of a release is one deployment that must hold the
``production_deploy_lock`` from ``begin`` until it ends: its rollout either
completes (``go_live``) or aborts after ``rollout_time``; a live deployment is
then observed for ``bake_time`` and is ``verify``-ed, or ``fail``-s because the
release broke production. An aborted attempt is retried up to
``max_rollout_attempts``, then the release is withdrawn. A failed deployment
opens an incident (``incidents.py``); a rollback deployment, written by the
responder, removes the faulty releases.

The times that metrics read are exact: the reconciler plans a deployment's
next transition from the time it entered its current state, and schedules the
release's ``promote`` and the change's ``deploy`` at the same instant as the
deployment's ``go_live``. A planning step runs only while its target is still
in the expected state, and the lock is released before anything moves on.
"""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .entities import DeliveryDeployment, DeliveryRelease
from .foundation import (
    ROUTINE,
    URGENT,
    acquire,
    create,
    dispatch,
    planned,
    release,
    require,
    save_once,
    schedule_once,
)
from .identity import (
    CHANGE,
    DEPLOY_LOCK,
    DEPLOYMENT,
    HOTFIX,
    INCIDENT,
    RELEASE,
    RELEASE_KIND,
    ROLLBACK,
    deployment_id,
    release_id,
)

FINISHED = frozenset({"aborted", "verified", "failed"})


def ensure_release(step, change: Entity) -> Entity:
    """The release of a merged change and its first deployment attempt (once)."""
    release_entity = step.persistence.entity(RELEASE, release_id(change.id))
    if release_entity is None:
        release_entity = save_once(step.persistence, step.engine, create(
            step.engine, DeliveryRelease, (change.id,), "candidate", {
                "flow_id": change.attributes["flow_id"], "change_id": change.id,
                "kind": change.attributes["kind"], "incident_id": change.attributes["incident_id"],
                "patched_by": None}))
    if step.persistence.entity(DEPLOYMENT, deployment_id(release_entity.id, 0)) is None:
        _ensure_attempt(step, release_entity, 0)
    return release_entity


def _ensure_attempt(step, release_entity: Entity, attempt: int) -> Entity:
    return save_once(step.persistence, step.engine, create(
        step.engine, DeliveryDeployment, (release_entity.id, attempt), "queued", {
            "flow_id": release_entity.attributes["flow_id"], "release_id": release_entity.id,
            "change_id": release_entity.attributes["change_id"], "kind": RELEASE_KIND,
            "incident_id": release_entity.attributes["incident_id"], "attempt": attempt,
            "lock_reservation_id": None}))


def attempts(persistence, release_entity: Entity) -> list[Entity]:
    """Every deployment attempt of a release, in order."""
    persistence = entity_reads_of(persistence)
    found = []
    while (attempt := persistence.entity(DEPLOYMENT, deployment_id(release_entity.id, len(found)))):
        found.append(attempt)
    return found


def start_deployment(step, deployment: Entity) -> None:
    """Take the lock for a queued deployment, then plan its rollout or bake outcome."""
    if deployment.state == "queued":
        priority = ROUTINE if deployment.attributes["incident_id"] is None else URGENT
        reservation = acquire(step.engine, step.backend, DEPLOY_LOCK, deployment, priority)
        if reservation is None:
            return
        deployment = dispatch(step.engine, deployment, "begin", reservation_id=reservation.reservation_id)
    if deployment.state == "rolling_out" and not planned(step.engine, deployment, "go_live", "abort"):
        _plan_rollout(step, deployment)
    elif (deployment.state == "baking" and deployment.attributes["kind"] != ROLLBACK
          and not planned(step.engine, deployment, "verify", "fail")):
        _plan_bake(step, deployment)


def _plan_rollout(step, deployment: Entity) -> None:
    engine, config = step.engine, step.config
    if deployment.attributes["kind"] == ROLLBACK:
        at = deployment.updated_at + config.rollback_time
        incident = require(step.persistence, INCIDENT, deployment.attributes["incident_id"])
        schedule_once(engine, incident, "restore", at, deployment_id=deployment.id, release=None)
        schedule_once(engine, deployment, "go_live", at)
        return
    release_entity = require(step.persistence, RELEASE, deployment.attributes["release_id"])
    at = deployment.updated_at + config.rollout_time
    if step.script.rollout(release_entity, deployment) != "complete":
        schedule_once(engine, deployment, "abort", at)
        return
    # The release stays a candidate and the change merged until this rollout goes live.
    change = require(step.persistence, CHANGE, deployment.attributes["change_id"])
    schedule_once(engine, release_entity, "promote", at, deployment_id=deployment.id)
    schedule_once(engine, change, "deploy", at, deployment_id=deployment.id)
    schedule_once(engine, deployment, "go_live", at)


def _plan_bake(step, deployment: Entity) -> None:
    engine = step.engine
    release_entity = require(step.persistence, RELEASE, deployment.attributes["release_id"])
    at = deployment.updated_at + step.config.bake_time
    if step.script.bake(release_entity, deployment) != "pass":
        schedule_once(engine, deployment, "fail", at)
        return
    if release_entity.attributes["kind"] == HOTFIX:
        # Its incident is mitigating by this hotfix until this deployment verifies.
        incident = require(step.persistence, INCIDENT, release_entity.attributes["incident_id"])
        schedule_once(engine, incident, "restore", at, deployment_id=deployment.id,
                      release=release_entity.id)
    schedule_once(engine, deployment, "verify", at)


def finish_release(step, release_entity: Entity) -> Entity:
    """Settle the release after its current attempt ended; returns the stored release."""
    current = attempts(step.persistence, release_entity)[-1]
    if current.state not in FINISHED:
        return release_entity
    release(step.engine, step.backend, DEPLOY_LOCK, current)
    if current.state == "aborted":
        _after_abort(step, release_entity, current)
    elif current.state == "verified":
        if release_entity.state == "live":
            release_entity = dispatch(step.engine, release_entity, "certify")
        _patch_original(step, release_entity)
    elif current.state == "failed" and release_entity.state == "live":
        release_entity = dispatch(step.engine, release_entity, "fault", deployment_id=current.id)
    return require(step.persistence, RELEASE, release_entity.id)


def _after_abort(step, release_entity: Entity, current: Entity) -> None:
    """Retry while attempts remain; then withdraw the release, then its change."""
    if release_entity.state == "candidate":
        attempt = int(current.attributes["attempt"]) + 1
        if attempt < step.config.max_rollout_attempts:
            _ensure_attempt(step, release_entity, attempt)
            return
        release_entity = dispatch(step.engine, release_entity, "withdraw")
    change = require(step.persistence, CHANGE, release_entity.attributes["change_id"])
    if change.state == "merged":
        dispatch(step.engine, change, "withdraw", release_state=release_entity.state)


def _patch_original(step, hotfix_release: Entity) -> None:
    """A verified hotfix release patches the faulty release of its flow."""
    if hotfix_release.attributes["kind"] != HOTFIX:
        return
    original = require(step.persistence, RELEASE, release_id(hotfix_release.attributes["flow_id"]))
    if original.state == "faulty":
        dispatch(step.engine, original, "patch", hotfix_release_id=hotfix_release.id)


def finish_rollback(step, rollback: Entity, releases: list[Entity]) -> None:
    """Verify a live rollback, release its lock, then roll back the faulty releases.

    A rollback restores a known-good state, so it has no bake window: it is
    verified at the first boundary after it goes live.
    """
    if rollback.state == "baking":
        rollback = dispatch(step.engine, rollback, "verify")
    if rollback.state != "verified":
        return
    release(step.engine, step.backend, DEPLOY_LOCK, rollback)
    for release_entity in releases:
        if release_entity.state == "faulty":
            release_entity = dispatch(step.engine, release_entity, "roll_back", rollback_id=rollback.id)
        change = require(step.persistence, CHANGE, release_entity.attributes["change_id"])
        if release_entity.state == "rolled_back" and change.state == "deployed":
            dispatch(step.engine, change, "revert", rollback_id=rollback.id)
