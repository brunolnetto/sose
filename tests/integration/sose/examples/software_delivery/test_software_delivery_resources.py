"""#735: the three finite resources bind, and remediation is served before routine work.

- ``ci_runner``: a build waits for a free runner;
- ``production_deploy_lock``: one rollout and bake window at a time per slot,
  and a rollback overtakes a routine deployment that queued earlier;
- ``on_call_responder``: a second incident waits until the first is restored.
"""
from __future__ import annotations

from datetime import timedelta

from sose.examples.software_delivery.config import ORIGIN
from sose.examples.software_delivery.identity import (
    change_id,
    deployment_id,
    incident_id,
    release_id,
    rollback_deployment_id,
    run_id,
)
from sose.persistence.memory import MemoryPersistence
from tests.support.software_delivery import run, transitions

M = timedelta(minutes=1)


def _first(store, entity_id, event):
    return dict(reversed(transitions(store, entity_id)))[event]


def _deployment(key):
    return deployment_id(release_id(change_id(key)), 0)


def test_a_build_waits_only_while_every_runner_is_busy():
    for runners, second_start in ((1, ORIGIN + 285 * M), (2, ORIGIN + 255 * M)):
        store = MemoryPersistence()
        run(store, ticks=40, check=True, config={"ci_runners": runners})
        assert _first(store, run_id(change_id("search-filters"), 0), "start") == second_start


def test_deployments_share_the_production_lock_slot_by_slot():
    for slots, second_begin in ((1, ORIGIN + 435 * M), (2, ORIGIN + 285 * M)):
        store = MemoryPersistence()
        run(store, ticks=48, check=True, config={"deploy_slots": slots, "ci_runners": 2})
        assert _first(store, _deployment("search-filters"), "begin") == second_begin


def test_a_rollback_overtakes_a_routine_deployment_that_queued_before_it():
    store = MemoryPersistence()
    changes = [{"key": "a", "bake": "fail"}, {"key": "b"}, {"key": "c"}]
    run(store, ticks=60, check=True, config={"ci_runners": 3, "changes": changes})
    rollback = rollback_deployment_id(incident_id(_deployment("a")))
    queued = {key: _first(store, _deployment(key), "begin") for key in "bc"}
    assert queued["b"] == ORIGIN + 435 * M  # b had the lock queued when a's bake window failed
    assert _first(store, rollback, "begin") == ORIGIN + 585 * M  # granted when b's ended
    assert queued["c"] == ORIGIN + 600 * M  # c queued at 13:45, the rollback at 16:15


def test_a_second_incident_waits_for_the_on_call_responder():
    store = MemoryPersistence()
    changes = [{"key": "a", "bake": "fail"}, {"key": "b", "bake": "fail"}]
    run(store, ticks=48, check=True, config={"ci_runners": 2, "deploy_slots": 2, "changes": changes})
    first, second = (incident_id(_deployment(key)) for key in "ab")
    assert _first(store, first, "engage") == ORIGIN + 435 * M
    assert _first(store, first, "restore") == ORIGIN + 445 * M
    assert _first(store, second, "engage") == ORIGIN + 450 * M
