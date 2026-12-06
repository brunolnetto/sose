"""#735: the Software delivery charts refuse every transition their guards forbid."""
from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.examples.catalog import builtin_catalog, metric_domain_catalog
from sose.examples.software_delivery import entities as e
from sose.examples.software_delivery.definition import definition
from sose.examples.software_delivery.foundation import build_runtime, create, dispatch, save_once
from sose.examples.software_delivery.identity import (
    CHANGE,
    DOMAIN,
    HOTFIX,
    ROLLBACK,
    change_id,
    hotfix_change_id,
    release_id,
    rollback_deployment_id,
    run_id,
)
from sose.persistence.memory import MemoryPersistence


@pytest.fixture
def engine():
    _, engine = build_runtime(MemoryPersistence(), owner_id="charts")
    return engine


def _new(engine, cls, key, state, **attributes):
    return save_once(engine.persistence, engine, create(engine, cls, key, state,
                                                        {"flow_id": "flow", **attributes}))


def _change(engine, state="approved"):
    return _new(engine, e.DeliveryChange, ("c",), state, builds=0, round=0, kind="feature")


def test_entity_types_match_their_identities(engine):
    assert _change(engine).id == change_id("c") and _change(engine).entity_type == CHANGE
    assert {t.name for t in definition.registered_entity_types} == {
        "delivery_change", "delivery_pipeline_run", "delivery_release", "delivery_deployment",
        "delivery_incident"}


def test_the_domain_is_admitted_by_the_metric_domain_catalog_only():
    assert DOMAIN in metric_domain_catalog().names()
    assert metric_domain_catalog().get(DOMAIN) is definition
    assert DOMAIN not in builtin_catalog().names()


def test_a_change_merges_only_with_a_passed_run_of_its_current_build(engine):
    change = _change(engine)
    current = run_id(change.id, 0)
    for payload in ({}, {"pipeline_run_id": current, "run_state": "failed"},
                    {"pipeline_run_id": run_id(change.id, 1), "run_state": "passed"}):
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, change, "merge", **payload)
    merged = dispatch(engine, change, "merge", pipeline_run_id=current, run_state="passed")
    assert merged.state == "merged" and merged.attributes["builds"] == 1


def test_a_change_returns_to_revision_only_with_a_failed_run(engine):
    change = _change(engine)
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, change, "reject_build", pipeline_run_id=run_id(change.id, 0), run_state="passed")
    revising = dispatch(engine, change, "reject_build", pipeline_run_id=run_id(change.id, 0),
                        run_state="failed")
    assert revising.state == "revising" and revising.attributes["builds"] == 1
    resubmitted = dispatch(engine, revising, "resubmit")
    assert resubmitted.state == "in_review" and resubmitted.attributes["round"] == 1


def test_a_merged_change_is_deployed_withdrawn_or_reverted_only_with_its_evidence(engine):
    change = dispatch(engine, _change(engine), "merge", pipeline_run_id=run_id(change_id("c"), 0),
                      run_state="passed")
    for event, payload in (("deploy", {}), ("withdraw", {"release_state": "candidate"}),
                           ("revert", {"rollback_id": "r"})):
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, change, event, **payload)
    deployed = dispatch(engine, change, "deploy", deployment_id="d")
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, deployed, "revert")
    assert dispatch(engine, deployed, "revert", rollback_id="r").attributes["reverted_by"] == "r"


def test_ci_starts_only_on_a_runner_and_a_deployment_begins_only_under_the_lock(engine):
    run = _new(engine, e.DeliveryPipelineRun, ("c", 0), "queued")
    deployment = _new(engine, e.DeliveryDeployment, ("r", 0), "queued")
    for target, event in ((run, "start"), (deployment, "begin")):
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, target, event)
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, target, event, reservation_id="")
    assert dispatch(engine, run, "start", reservation_id="r1").attributes["runner_reservation_id"] == "r1"
    assert dispatch(engine, deployment, "begin", reservation_id="r2").attributes["lock_reservation_id"] == "r2"


def test_a_release_moves_only_with_the_deployment_that_moves_it(engine):
    release = _new(engine, e.DeliveryRelease, ("c",), "candidate")
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, release, "promote")
    live = dispatch(engine, release, "promote", deployment_id="d")
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, live, "fault")
    faulty = dispatch(engine, live, "fault", deployment_id="d")
    for event, payload in (("roll_back", {}), ("patch", {}), ("patch", {"hotfix_release_id": faulty.id})):
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, faulty, event, **payload)
    assert dispatch(engine, faulty, "patch", hotfix_release_id="h").state == "patched"


def _incident(engine):
    return _new(engine, e.DeliveryIncident, ("d",), "open", method=None)


def test_an_incident_is_engaged_only_by_a_held_responder_with_a_recovery_method(engine):
    incident = _incident(engine)
    for payload in ({"method": ROLLBACK}, {"reservation_id": "r"},
                    {"reservation_id": "r", "method": "ignore"}):
        with pytest.raises(TransitionNotAllowed):
            dispatch(engine, incident, "engage", **payload)
    engaged = dispatch(engine, incident, "engage", reservation_id="r", method=ROLLBACK)
    assert engaged.state == "mitigating" and engaged.attributes["method"] == ROLLBACK
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, engaged, "fall_back")


def test_an_incident_is_restored_only_by_its_own_remediation(engine):
    rollback = dispatch(engine, _incident(engine), "engage", reservation_id="r", method=ROLLBACK)
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, rollback, "restore", deployment_id="another")
    restored = dispatch(engine, rollback, "restore", deployment_id=rollback_deployment_id(rollback.id))
    assert restored.state == "restored"

    _, other = build_runtime(MemoryPersistence(), owner_id="charts")
    hotfix = dispatch(other, _incident(other), "engage", reservation_id="r", method=HOTFIX)
    with pytest.raises(TransitionNotAllowed):
        dispatch(other, hotfix, "restore", deployment_id="d", release=release_id("someone-else"))
    fixed_by = release_id(hotfix_change_id(hotfix.id))
    assert dispatch(other, hotfix, "restore", deployment_id="d", release=fixed_by).state == "restored"


def test_a_hotfix_incident_falls_back_to_a_rollback_once(engine):
    hotfix = dispatch(engine, _incident(engine), "engage", reservation_id="r", method=HOTFIX)
    fallen = dispatch(engine, hotfix, "fall_back")
    assert fallen.attributes["method"] == ROLLBACK and fallen.attributes["fell_back"]
    with pytest.raises(TransitionNotAllowed):
        dispatch(engine, fallen, "fall_back")
