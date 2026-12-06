"""#735: the canonical Software delivery job delivers both configured changes.

Two changes are submitted together; the single CI runner and the production
deploy lock make the second one wait. Every transition time is exact and every
invariant holds after each boundary.
"""
from __future__ import annotations

from datetime import timedelta

from sose.examples.software_delivery.config import ORIGIN
from sose.examples.software_delivery.identity import (
    CHANGE,
    DEPLOYMENT,
    INCIDENT,
    PIPELINE_RUN,
    RELEASE,
    change_id,
    deployment_id,
    release_id,
    run_id,
)
from sose.examples.software_delivery.simulation import run_happy_path
from sose.persistence.memory import MemoryPersistence
from tests.support.software_delivery import run, states, transitions

M = timedelta(minutes=1)


def _at(minutes: int):
    return ORIGIN + minutes * M


def test_the_first_change_goes_from_submission_to_a_stable_release():
    store = MemoryPersistence()
    _, entities = run(store, ticks=64, check=True)
    first = change_id("checkout-retry")
    assert entities.change_ids == (first, change_id("search-filters"))
    assert transitions(store, first) == [
        ("submit", _at(15)), ("approve", _at(255)), ("merge", _at(285)), ("deploy", _at(305))]
    assert transitions(store, run_id(first, 0)) == [("start", _at(255)), ("succeed", _at(285))]
    release = release_id(first)
    assert transitions(store, deployment_id(release, 0)) == [
        ("begin", _at(285)), ("go_live", _at(305)), ("verify", _at(425))]
    assert transitions(store, release) == [("promote", _at(305)), ("certify", _at(435))]


def test_the_second_change_waits_for_the_runner_and_for_the_deploy_lock():
    store = MemoryPersistence()
    run(store, ticks=64, check=True)
    second = change_id("search-filters")
    # The runner is freed at the 13:45 boundary after the first build ended there.
    assert transitions(store, run_id(second, 0))[0] == ("start", _at(285))
    # The lock is freed at the 16:15 boundary after the first bake window ended at 16:05.
    begin = transitions(store, deployment_id(release_id(second), 0))[0]
    assert begin == ("begin", _at(435))
    assert transitions(store, second)[-1] == ("deploy", _at(455))


def test_the_flows_end_settled_and_nothing_is_held():
    store, _ = run_happy_path(ticks=64)
    assert states(store, CHANGE) == ["deployed", "deployed"]
    assert states(store, RELEASE) == ["stable", "stable"]
    assert states(store, DEPLOYMENT) == ["verified", "verified"]
    assert states(store, PIPELINE_RUN) == ["passed", "passed"]
    assert states(store, INCIDENT) == []
    assert not store.resource_reservations() and not store.resource_demands()


def test_a_paused_job_takes_no_step():
    store = MemoryPersistence()
    run(store, ticks=8, config={"auto_progress": False})
    assert states(store, CHANGE) == ["drafted", "drafted"]
