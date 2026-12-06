"""The invariant checker finds each kind of violation in a tampered pipeline (#732).

The reference run satisfies every invariant; each test then corrupts one stored
record or appends one forged transition, as a buggy writer would, and checks that
the violation is reported under its specification identifier.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.events import DomainEvent
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.invariants import check_invariants
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

JOB = "sales-invariants"


def _run() -> MemoryPersistence:
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(30):
        job.run_tick(trigger_id=f"sales-{index}")
    return store


def _save(store, entity) -> None:
    with store.transaction() as uow:
        uow.save_entity(entity)


def _edit(entity_type: str, entity_id: Callable[[], str], change: Callable) -> Callable:
    def apply(store) -> None:
        entity = store.entity(entity_type, entity_id())
        change(entity)
        _save(store, entity)
    return apply


def _forge(entity_type: str, entity_id: Callable[[], str], trigger: str, to_state: str,
           days: int) -> Callable:
    def apply(store) -> None:
        last = max(event.occurred_at for event in store.events())
        with store.transaction() as uow:
            uow.append_event(DomainEvent(
                event_id=f"forged-{trigger}", name="entity.state_transition",
                entity_type=entity_type, entity_id=entity_id(),
                occurred_at=last + timedelta(days=days),
                payload={"trigger": trigger, "from_state": "x", "to_state": to_state},
                owner_id=JOB))
    return apply


def _opportunity(ordinal: int) -> Callable[[], str]:
    return lambda: identity.opportunity_id(JOB, ordinal)


def _lead(ordinal: int) -> Callable[[], str]:
    return lambda: identity.lead_id(JOB, ordinal)


def _contract(ordinal: int) -> Callable[[], str]:
    return lambda: identity.contract_id(identity.opportunity_id(JOB, ordinal))


def _set(name: str, value) -> Callable:
    return lambda entity: entity.attributes.__setitem__(name, value)


def _later(entity) -> None:
    entity.created_at += timedelta(days=60)


TAMPERS = {
    "SALES-S1": _edit(v.OPPORTUNITY, _opportunity(0), _set("amount_minor", 0)),
    "SALES-R1": _edit(v.LEAD, _lead(0), _set("rep_id", "someone-else")),
    "SALES-R2": _edit(v.LEAD, _lead(0), _set("opportunity_id", identity.opportunity_id(JOB, 1))),
    "SALES-T1": _edit(v.LEAD, _lead(2), _later),
    "SALES-R3": _edit(v.OPPORTUNITY, _opportunity(5), _set("lead_id", identity.lead_id(JOB, 3))),
    "SALES-X1": _forge(v.CONTRACT, _contract(1), "sign", "signed", days=1),
    "SALES-T2": _edit(v.OPPORTUNITY, _opportunity(0), _set("contract_id", "another")),
    "SALES-T3": _forge(v.OPPORTUNITY, _opportunity(4), "propose", "proposal", days=1),
    "SALES-C1": _edit(v.CONTRACT, _contract(0), _set("contract_amount_minor", 9_000_000)),
    "SALES-X2": _edit(v.REP, lambda: identity.rep_id(JOB, "rep-1"), _set("capacity", 1)),
}


def test_the_reference_run_holds_every_invariant() -> None:
    assert check_invariants(_run(), JOB) == ()


@pytest.mark.parametrize("invariant", sorted(TAMPERS))
def test_a_violation_is_reported_under_its_identifier(invariant: str) -> None:
    store = _run()
    TAMPERS[invariant](store)
    found = check_invariants(store, JOB)
    assert found and {item.split(":")[0] for item in found} == {invariant}, found
