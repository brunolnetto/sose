"""Each invariant of the Audit, CAPA and complaints run is reported when broken (#738)."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

from sose.backends.simpy import SimPyBackend
from sose.core.runtime import ResourceDefinition
from sose.examples.audit_capa_complaints import identity
from sose.examples.audit_capa_complaints import vocabulary as v
from sose.examples.audit_capa_complaints.config import AuditCapaComplaintsConfig
from sose.examples.audit_capa_complaints.invariants import check_invariants, violated_codes
from sose.examples.catalog import metric_domain_catalog
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

JOB = "acc-invariants"
CONFIG = AuditCapaComplaintsConfig()
D = timedelta(days=1)


def _run(ticks: int = 40) -> MemoryPersistence:
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(ticks):
        job.run_tick(trigger_id=f"i-{index}")
    assert check_invariants(store, JOB, CONFIG) == ()
    return store


def _tamper(store, entity_type: str, entity_id: str, **changes) -> None:
    entity = store.entity(entity_type, entity_id)
    attributes = {**entity.attributes, **changes.pop("attributes", {})}
    with store.transaction() as uow:
        uow.save_entity(dataclasses.replace(entity, attributes=attributes, **changes))


def _codes(store, config=CONFIG) -> set[str]:
    return set(violated_codes(check_invariants(store, JOB, config)))


def _finding(audit: int, n: int) -> str:
    return identity.finding_id(identity.audit_id(JOB, audit), n)


def test_a_finding_raised_outside_fieldwork_is_reported() -> None:
    store = _run()
    finding = store.entity(v.FINDING, _finding(0, 0))
    _tamper(store, v.FINDING, finding.id, created_at=finding.created_at - D)
    assert _codes(store) == {"ACC-R1"}
    _tamper(store, v.FINDING, finding.id, created_at=finding.created_at + 5 * D)
    assert _codes(store) == {"ACC-R1"}


def test_a_nonconformity_without_its_capa_is_reported() -> None:
    store = _run()
    _tamper(store, v.FINDING, _finding(0, 1), attributes={"capa_id": "other"})
    assert _codes(store) == {"ACC-R2"}
    store = _run()
    _tamper(store, v.FINDING, _finding(0, 2), state="closed")  # an observation, no CAPA
    assert "ACC-R2" in _codes(store)


def test_a_due_date_off_the_policy_is_reported() -> None:
    store = _run()
    assert _codes(store, CONFIG.model_copy(update={"allowance": CONFIG.allowance.model_copy(
        update={"major": 13 * D})})) == {"ACC-R3"}


def test_more_engineers_reserved_than_the_pool_holds_is_reported() -> None:
    store = _run(ticks=4)  # two engineers investigate

    class OneEngineer:
        def __getattr__(self, name):
            return getattr(store, name)

        def resource_definitions(self):
            return [ResourceDefinition(v.ENGINEER_RESOURCE, capacity=1)]

    assert _codes(OneEngineer()) == {"ACC-R4"}


def test_an_engineer_held_out_of_investigation_is_reported() -> None:
    store = _run(ticks=4)
    complaint = identity.complaint_id(JOB, 0)
    _tamper(store, v.COMPLAINT, complaint, state="unsubstantiated")
    assert _codes(store) == {"ACC-R5"}
    _tamper(store, v.COMPLAINT, complaint, state="investigating")
    store = _run(ticks=4)
    _tamper(store, v.COMPLAINT, identity.complaint_id(JOB, 2), state="investigating")
    assert _codes(store) == {"ACC-R5"}  # waiting complaint 2 holds no engineer


def test_a_withdrawn_finding_with_a_live_capa_is_reported() -> None:
    store = _run()
    _tamper(store, v.CAPA, identity.capa_id(_finding(1, 0)), state="investigating")
    assert _codes(store) == {"ACC-R6"}
    store = _run()
    _tamper(store, v.CAPA, identity.capa_id(_finding(0, 0)), state="cancelled")
    assert "ACC-R6" in _codes(store)


def test_a_closure_before_its_cause_is_reported() -> None:
    store = _run()
    _tamper(store, v.CAPA, identity.capa_id(_finding(0, 0)), state="verifying")
    assert _codes(store) == {"ACC-R7"}
    store = _run()
    _tamper(store, v.FINDING, _finding(0, 1), state="nonconformity")
    assert _codes(store) == {"ACC-R7"}
    store = _run()
    _tamper(store, v.CAPA, identity.capa_id(identity.complaint_id(JOB, 4)), state="implementing")
    assert _codes(store) == {"ACC-R7"}


def test_a_step_earlier_than_its_delay_is_reported() -> None:
    store = _run()
    slower = CONFIG.model_copy(update={"delays": CONFIG.delays.model_copy(update={"plan": 4 * D})})
    assert _codes(store, slower) == {"ACC-R8"}
    slower = CONFIG.model_copy(update={"delays": CONFIG.delays.model_copy(update={"screen": 2 * D})})
    assert _codes(store, slower) == {"ACC-R8"}
