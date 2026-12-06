"""Each Security Operations invariant reports a tampered record (#736)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.security_operations import identity
from sose.examples.security_operations import vocabulary as v
from sose.examples.security_operations.config import SecurityOperationsConfig
from sose.examples.security_operations.invariants import check_invariants, violated_codes
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

JOB = "secops-invariants"
CONFIG = SecurityOperationsConfig()


def _run(ticks: int = 192, config: dict | None = None):
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config or {})
    for index in range(ticks):
        job.run_tick(trigger_id=f"i-{index}")
    assert check_invariants(store, JOB, CONFIG) == ()
    return store


def _save(store, entity) -> None:
    with store.transaction() as uow:
        uow.save_entity(entity)


def _detection(store, threat: int, ordinal: int = 0):
    return store.entity(v.DETECTION, identity.detection_id(identity.threat_id(JOB, threat), ordinal))


def _codes(store, config=CONFIG):
    return violated_codes(check_invariants(store, JOB, config))


def test_an_escalated_benign_alert_keeps_every_invariant() -> None:
    store = _run(config={"benign_alerts": [{"asset": "vpn-gw", "signal": "s",
                                            "fires_after": "PT10H", "verdict": "confirm"}]})
    incident = store.entity(v.INCIDENT, identity.incident_id(
        identity.benign_detection_id(JOB, 0)))
    assert (incident.state, incident.attributes["threat_id"]) == ("closed", None)


def test_a_detection_before_the_onset_breaks_r1() -> None:
    store = _run()
    detection = _detection(store, 0)
    detection.created_at -= timedelta(hours=7)
    _save(store, detection)
    assert "SECOPS-R1" in _codes(store)


def test_a_confirmation_without_its_incident_breaks_r2() -> None:
    store = _run()
    detection = _detection(store, 1)
    detection.attributes["incident_id"] = "elsewhere"
    _save(store, detection)
    benign = store.entity(v.DETECTION, identity.benign_detection_id(JOB, 0))
    benign.state = "confirmed"
    _save(store, benign)
    assert _codes(store)["SECOPS-R2"] == 2


def test_a_threat_out_of_step_with_its_incident_breaks_r3() -> None:
    store = _run()
    threat = store.entity(v.THREAT, identity.threat_id(JOB, 0))
    threat.state = "contained"
    _save(store, threat)
    assert set(_codes(store)) == {"SECOPS-R3"}


def test_more_analysts_reserved_than_the_pool_breaks_r4() -> None:
    store = _run(ticks=11)
    held = store.resource_reservations()[0]
    with store.transaction() as uow:
        uow.save_resource_reservation(dataclasses.replace(
            held, reservation_id="extra", request_id="extra", sequence=held.sequence + 99))
    assert set(_codes(store)) == {"SECOPS-R4"}


def test_an_analyst_kept_or_missing_breaks_r5() -> None:
    store = _run(ticks=11)
    incident = store.entity(v.INCIDENT, identity.incident_id(_detection(store, 0).id))
    incident.state = "contained"
    _save(store, incident)
    assert _codes(store)["SECOPS-R5"] == 1
    store = _run(ticks=11)  # laptop-07 waits for an analyst; drop its request
    with store.transaction() as uow:
        uow.delete_resource_demand(identity.analyst_request_id(_detection(store, 1).id))
    assert set(_codes(store)) == {"SECOPS-R5"}


def test_a_second_live_detection_breaks_r6() -> None:
    store = _run()
    first = _detection(store, 2, 0)
    first.state = "triaging"
    _save(store, first)
    assert "SECOPS-R6" in _codes(store)


def test_a_due_date_off_policy_breaks_r7() -> None:
    store = _run()
    item = store.entity(v.VULNERABILITY, identity.vulnerability_id(JOB, 2))
    item.attributes["sla_due_at"] = (item.created_at + timedelta(days=30)).isoformat()
    _save(store, item)
    assert set(_codes(store)) == {"SECOPS-R7"}


def test_a_test_completed_before_its_schedule_breaks_r8() -> None:
    store = _run()
    test = store.entity(v.CONTROL_TEST, identity.control_test_id(JOB, 3))
    test.attributes["scheduled_at"] = (test.updated_at + timedelta(hours=1)).isoformat()
    _save(store, test)
    assert set(_codes(store)) == {"SECOPS-R8"}


@pytest.mark.parametrize("delay", ["triage", "contain", "eradicate", "close"])
def test_a_step_earlier_than_its_delay_breaks_r9(delay) -> None:
    store = _run()
    longer = CONFIG.model_copy(update={"delays": CONFIG.delays.model_copy(
        update={delay: getattr(CONFIG.delays, delay) + timedelta(hours=1)})})
    assert set(_codes(store, longer)) == {"SECOPS-R9"}
