"""#735: each hard invariant names the first record that breaks it."""
from __future__ import annotations

import pytest

from sose.core.runtime import ResourceReservation
from sose.examples.software_delivery import entities as e
from sose.examples.software_delivery.config import ORIGIN, SoftwareDeliveryConfig
from sose.examples.software_delivery.foundation import (
    build_runtime,
    create,
    save_once,
    seed_resources,
)
from sose.examples.software_delivery.identity import CI_RUNNER, request_id
from sose.examples.software_delivery.invariants import check_all
from sose.persistence.memory import MemoryPersistence


@pytest.fixture
def store():
    store = MemoryPersistence()
    seed_resources(store, SoftwareDeliveryConfig())
    return store


def _save(store, cls, key, state, **attributes):
    _, engine = build_runtime(store, owner_id="invariants")
    return save_once(store, engine, create(engine, cls, key, state, {"flow_id": "f", **attributes}))


def _reserve(store, holder: str, number: int = 1):
    with store.transaction() as uow:
        uow.save_resource_reservation(ResourceReservation(
            f"reservation-{number}", request_id(CI_RUNNER, holder), CI_RUNNER, ORIGIN, number))


def _broken(store) -> dict[str, str]:
    return {name: detail for name, (ok, detail) in check_all(store).items() if not ok}


def test_an_empty_store_holds_every_invariant(store):
    assert _broken(store) == {}


def test_a_running_build_without_its_runner_and_a_runner_held_by_nothing_are_caught(store):
    run = _save(store, e.DeliveryPipelineRun, ("c", 0), "running")
    assert "without ci_runner" in _broken(store)["work_holds_its_resource"]
    _reserve(store, "someone-else")
    _reserve(store, run.id, 2)
    broken = _broken(store)
    assert "exceed 1" in broken["capacity_respected"]
    assert "held by finished work" in broken["work_holds_its_resource"]


def test_a_merged_change_without_a_passed_build_is_caught(store):
    _save(store, e.DeliveryChange, ("c",), "merged", builds=1)
    assert "without a passed build" in _broken(store)["shipped_changes_passed_ci"]


def test_an_incident_without_a_failed_cause_is_caught(store):
    deployment = _save(store, e.DeliveryDeployment, ("r", 0), "verified")
    _save(store, e.DeliveryIncident, (deployment.id,), "open", deployment_id=deployment.id)
    assert "no earlier failed deployment" in _broken(store)["incidents_follow_failures"]
