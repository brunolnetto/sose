"""Changes and their CI pipeline runs (#735), shared by both run modes.

A change is submitted, reviewed (approved, sent back for changes, or
abandoned) and, once approved, built by one CI pipeline run on a ``ci_runner``.
A passed run merges the change; a failed run sends it back to revision. A
hotfix change is written by the on-call responder, approved by an expedited
review after ``hotfix_time``, and is abandoned when its build fails (the
incident then falls back to a rollback, ``incidents.py``).

Every step is idempotent: identities are deterministic, each command is keyed
by its target's version, and a step only acts while its target is still in the
state the step expects. A runner is released before the change moves on, so a
retried step never leaves a runner held by a finished run.
"""

from __future__ import annotations

from datetime import datetime

from sose.core.entity_reads import entity_reads_of
from sose.domain.entity import Entity

from .entities import DeliveryChange, DeliveryPipelineRun
from .foundation import (
    ROUTINE,
    URGENT,
    acquire,
    create,
    dispatch,
    parse_time,
    planned,
    release,
    require,
    save_once,
    schedule_once,
)
from .identity import CHANGE, CI_RUNNER, HOTFIX, PIPELINE_RUN, run_id

_REVIEW_EVENTS = {"approve": "approve", "request_changes": "request_changes", "abandon": "abandon"}


def open_change(step, *, key: tuple, flow_id: str | None, kind: str, submit_at: datetime,
                incident: str | None = None) -> Entity:
    """Save a ``drafted`` change once; the root change of a flow is its own flow."""
    change = create(step.engine, DeliveryChange, key, "drafted", {
        "kind": kind, "incident_id": incident, "submit_at": submit_at.isoformat(),
        "round": 0, "builds": 0, "deployment_id": None})
    change.attributes["flow_id"] = flow_id or change.id
    return save_once(step.persistence, step.engine, change)


def current_run(persistence, change: Entity) -> Entity | None:
    persistence = entity_reads_of(persistence)
    return persistence.entity(PIPELINE_RUN, run_id(change.id, int(change.attributes["builds"])))


def _ensure_run(step, change: Entity) -> Entity:
    ordinal = int(change.attributes["builds"])
    run = create(step.engine, DeliveryPipelineRun, (change.id, ordinal), "queued", {
        "flow_id": change.attributes["flow_id"], "change_id": change.id, "ordinal": ordinal,
        "kind": change.attributes["kind"], "runner_reservation_id": None})
    return save_once(step.persistence, step.engine, run)


def finish_change(step, change: Entity) -> Entity:
    """Release the runner of a finished run, then merge or revise the change."""
    run = current_run(step.persistence, change) if change.state == "approved" else None
    if run is not None and run.state in {"passed", "failed"}:
        release(step.engine, step.backend, CI_RUNNER, run)
        event = "merge" if run.state == "passed" else "reject_build"
        change = dispatch(step.engine, change, event, pipeline_run_id=run.id, run_state=run.state)
    if change.state == "revising" and change.attributes["kind"] == HOTFIX:
        change = dispatch(step.engine, change, "abandon")
    return change


def start_change(step, change: Entity) -> Entity:
    """Submit a due draft, plan its review or revision, and run its CI build."""
    config, now = step.config, step.engine.context.clock.now
    if change.state == "drafted" and parse_time(change.attributes["submit_at"]) <= now:
        change = dispatch(step.engine, change, "submit")
    if change.state == "in_review":
        _plan_review(step, change)
    elif change.state == "revising":
        schedule_once(step.engine, change, "resubmit", change.updated_at + config.revision_time)
    elif change.state == "approved":
        run = current_run(step.persistence, change) or _ensure_run(step, change)
        _start_run(step, change, run)
    return require(step.persistence, CHANGE, change.id)


def _plan_review(step, change: Entity) -> None:
    if change.attributes["kind"] == HOTFIX:
        schedule_once(step.engine, change, "approve", change.updated_at + step.config.hotfix_time)
        return
    if planned(step.engine, change, *_REVIEW_EVENTS.values()):
        return
    event = _REVIEW_EVENTS[step.script.review(change)]
    schedule_once(step.engine, change, event, change.updated_at + step.config.review_time)


def _start_run(step, change: Entity, run: Entity) -> None:
    if run.state == "queued":
        priority = URGENT if change.attributes["kind"] == HOTFIX else ROUTINE
        reservation = acquire(step.engine, step.backend, CI_RUNNER, run, priority)
        if reservation is None:
            return
        run = dispatch(step.engine, run, "start", reservation_id=reservation.reservation_id)
    if run.state == "running" and not planned(step.engine, run, "succeed", "fail"):
        event = "succeed" if step.script.build(change, run) == "pass" else "fail"
        schedule_once(step.engine, run, event, run.updated_at + step.config.ci_time)
