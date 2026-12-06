"""#735: review, build, rollout and production failures, and recovery from them.

Each test runs one configured change through the canonical job with every
invariant checked after each boundary, and reads the outcome from the store.
"""
from __future__ import annotations

from sose.examples.software_delivery.deployment import finish_release
from sose.examples.software_delivery.identity import (
    CHANGE,
    DEPLOYMENT,
    INCIDENT,
    PIPELINE_RUN,
    RELEASE,
    change_id,
    deployment_id,
    hotfix_change_id,
    incident_id,
    release_id,
    rollback_deployment_id,
)
from sose.examples.software_delivery.progress import Step
from sose.persistence.memory import MemoryPersistence
from tests.support.software_delivery import data, job, run, states, transitions


def _runtime(store, current):
    from sose.backends.simpy import SimPyBackend

    position = store.simulation_position(owner_id=current.job_id)
    config = current.definition.parse_config({})
    _, engine = current.definition.build_runtime(store, config, position.logical_time,
                                                 position.logical_tick, current.job_id)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    return engine, backend

ROOT = change_id("a")
RELEASE_ID = release_id(ROOT)
FAILED = deployment_id(RELEASE_ID, 0)
INCIDENT_ID = incident_id(FAILED)


def _run(ticks=72, **spec):
    store = MemoryPersistence()
    run(store, ticks=ticks, check=True, config={"changes": [{"key": "a", **spec}]})
    return store


def _events(store, entity_id):
    return [event for event, _ in transitions(store, entity_id)]


def test_requested_changes_and_a_failed_build_send_the_change_back_to_revision():
    store = _run(ticks=112, reviews=["request_changes", "approve"], builds=["fail", "pass"])
    assert _events(store, ROOT) == ["submit", "request_changes", "resubmit", "approve", "reject_build",
                                    "resubmit", "approve", "merge", "deploy"]
    assert states(store, PIPELINE_RUN) == ["failed", "passed"]
    assert store.entity(CHANGE, ROOT).attributes["round"] == 2


def test_an_abandoned_change_never_builds():
    store = _run(reviews=["request_changes", "abandon"])
    assert store.entity(CHANGE, ROOT).state == "abandoned"
    assert states(store, PIPELINE_RUN) == []


def test_an_aborted_rollout_is_retried_and_a_release_out_of_attempts_is_withdrawn():
    retried = _run(rollouts=["abort", "complete"])
    assert states(retried, DEPLOYMENT) == ["aborted", "verified"]
    assert retried.entity(RELEASE, RELEASE_ID).state == "stable"
    withdrawn = _run(rollouts=["abort"])
    assert states(withdrawn, DEPLOYMENT) == ["aborted", "aborted"]
    assert withdrawn.entity(RELEASE, RELEASE_ID).state == "withdrawn"
    assert withdrawn.entity(CHANGE, ROOT).state == "withdrawn"
    assert states(withdrawn, INCIDENT) == []


def test_a_failed_deployment_opens_an_incident_restored_by_a_rollback():
    store = _run(bake="fail", recovery="rollback")
    failed_at = transitions(store, FAILED)[-1]
    assert failed_at[0] == "fail"
    incident = store.entity(INCIDENT, INCIDENT_ID)
    assert incident.state == "restored" and incident.attributes["method"] == "rollback"
    assert incident.attributes["detected_at"] == failed_at[1].isoformat()
    rollback = rollback_deployment_id(INCIDENT_ID)
    go_live = dict(transitions(store, rollback))["go_live"]
    assert dict(transitions(store, INCIDENT_ID))["restore"] == go_live
    assert store.entity(RELEASE, RELEASE_ID).state == "rolled_back"
    assert store.entity(CHANGE, ROOT).state == "reverted"


def test_a_hotfix_restores_service_when_its_deployment_passes_its_bake_window():
    store = _run(bake="fail", recovery="hotfix")
    hotfix = hotfix_change_id(INCIDENT_ID)
    assert _events(store, hotfix) == ["submit", "approve", "merge", "deploy"]
    hotfix_deployment = deployment_id(release_id(hotfix), 0)
    verified_at = dict(transitions(store, hotfix_deployment))["verify"]
    assert dict(transitions(store, INCIDENT_ID))["restore"] == verified_at
    assert store.entity(RELEASE, RELEASE_ID).state == "patched"
    assert store.entity(RELEASE, release_id(hotfix)).state == "stable"
    assert store.entity(CHANGE, ROOT).state == "deployed"
    assert store.entity(DEPLOYMENT, rollback_deployment_id(INCIDENT_ID)) is None
    # Settling the hotfix release again changes nothing (replay idempotence).
    before = data(store)
    current = job(store)
    engine, backend = _runtime(store, current)
    step = Step(store, engine, backend, current.definition.parse_config({}), None)
    finish_release(step, store.entity(RELEASE, release_id(hotfix)))
    assert data(store) == before


def _fell_back(store, hotfix_state: str) -> None:
    incident = store.entity(INCIDENT, INCIDENT_ID)
    assert incident.state == "restored" and incident.attributes["fell_back"]
    assert "fall_back" in _events(store, INCIDENT_ID)
    assert store.entity(DEPLOYMENT, rollback_deployment_id(INCIDENT_ID)).state == "verified"
    assert store.entity(CHANGE, hotfix_change_id(INCIDENT_ID)).state == hotfix_state
    assert store.entity(CHANGE, ROOT).state == "reverted"


def test_a_hotfix_whose_build_fails_falls_back_to_a_rollback():
    _fell_back(_run(bake="fail", recovery="hotfix", hotfix_build="fail"), "abandoned")


def test_a_withdrawn_hotfix_falls_back_to_a_rollback():
    _fell_back(_run(bake="fail", recovery="hotfix", hotfix_rollouts=["abort"]), "withdrawn")


def test_a_hotfix_that_fails_in_production_is_rolled_back_with_the_change():
    store = _run(bake="fail", recovery="hotfix", hotfix_bake="fail")
    _fell_back(store, "reverted")
    hotfix_release = release_id(hotfix_change_id(INCIDENT_ID))
    assert store.entity(RELEASE, hotfix_release).state == "rolled_back"
    assert states(store, INCIDENT) == ["restored"]  # the failed hotfix opens no second incident
