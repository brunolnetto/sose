"""The canonical Sales Pipeline run as a recurring job, on every OLTP adapter (#732).

Runs on memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL:
terminal outcomes, stage timing, rep-capacity contention, the expansion that waits
for a customer, invariants, replay and restart equivalence.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.config import ORIGIN, SalesPipelineConfig
from sose.examples.sales_pipeline.history import read_facts
from sose.examples.sales_pipeline.invariants import check_invariants
from sose.examples.sales_pipeline.reconcile import reconcile
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
JOB = "sales-pipeline-reference"
TICKS = 30
DAY = timedelta(days=1)


def _memory(tmp_path, namespace):
    from sose.persistence.memory import MemoryPersistence

    return MemoryPersistence()


def _sqlite(tmp_path, namespace):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / f"{namespace}.sqlite")


def _postgres(tmp_path, namespace):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=namespace)


POSTGRES = pytest.param(_postgres, id="postgres",
                        marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required"))
ALL = [pytest.param(_memory, id="memory"), pytest.param(_sqlite, id="sqlite"), POSTGRES]
DURABLE = [pytest.param(_sqlite, id="sqlite"), POSTGRES]


def _close(store) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


@pytest.fixture(params=ALL)
def store(request, tmp_path):
    persistence = request.param(tmp_path, f"sales_{uuid4().hex[:12]}")
    try:
        yield persistence
    finally:
        _close(persistence)


def _job(store) -> SimulationJob:
    return SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                         persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))


def _run(store, ticks: int = TICKS, start: int = 0) -> SimulationJob:
    job = _job(store)
    job.initialize({})
    for index in range(start, start + ticks):
        job.run_tick(trigger_id=f"sales-{index}")
    return job


def _entity(store, entity_type: str, entity_id: str):
    return store.entity(entity_type, entity_id)


def _opportunity(store, ordinal: int):
    return _entity(store, v.OPPORTUNITY, identity.opportunity_id(JOB, ordinal))


def _lead(store, ordinal: int):
    return _entity(store, v.LEAD, identity.lead_id(JOB, ordinal))


def _day(day: int) -> datetime:
    return datetime(2026, 1, day, 9, tzinfo=UTC)


def test_the_reference_run_reaches_every_terminal_outcome(store) -> None:
    _run(store)
    states = [(_lead(store, n) and _lead(store, n).state,
               _opportunity(store, n) and _opportunity(store, n).state) for n in range(6)]
    assert states == [
        ("converted", "closed_won"), ("converted", "closed_lost"), ("converted", "closed_won"),
        ("disqualified", None), ("converted", "closed_lost"), (None, "closed_won"),
    ]
    assert _opportunity(store, 1).attributes["loss_reason"] == "competitor"
    assert _opportunity(store, 4).attributes["loss_reason"] == "timing"
    assert _lead(store, 3).attributes["disqualification_reason"] == "not_a_fit"
    contracts = {_entity(store, v.CONTRACT, identity.contract_id(_opportunity(store, n).id)).state
                 for n in (0, 2, 5)}
    assert contracts == {"signed"}
    lost = _entity(store, v.CONTRACT, identity.contract_id(_opportunity(store, 1).id))
    assert lost.state == "withdrawn"
    assert _entity(store, v.CONTRACT, identity.contract_id(_opportunity(store, 4).id)) is None
    # Every rep's capacity is back once every opportunity is closed.
    assert list(store.resource_demands()) == []
    assert list(store.resource_reservations()) == []
    assert sorted(item.name for item in store.resource_definitions()) == [
        "sales_rep:rep-1", "sales_rep:rep-2"]
    assert check_invariants(store, JOB) == ()


def test_each_step_happens_after_its_configured_delay(store) -> None:
    _run(store)
    facts = read_facts(store, JOB)
    lead = facts.lead(identity.lead_id(JOB, 0))
    opportunity = facts.opportunity(identity.opportunity_id(JOB, 0))
    assert lead.created_at == _day(6)
    assert [(item.trigger, item.at) for item in lead.transitions] == [
        ("work", _day(7)), ("qualify", _day(9)), ("convert", _day(9))]
    assert opportunity.created_at == _day(9)
    assert [(item.trigger, item.at) for item in opportunity.transitions] == [
        ("propose", _day(12)), ("revise", _day(12)), ("negotiate", _day(16)), ("win", _day(19))]
    assert [(at, amount) for at, amount, _ in opportunity.revisions] == [
        (_day(9), 5_000_000), (_day(12), 4_500_000)]
    contract = next(item for item in facts.contracts if item.opportunity_id == opportunity.id)
    assert [(item.trigger, item.at) for item in contract.transitions] == [
        ("issue", _day(16)), ("sign", _day(19))]
    assert (contract.list_amount_minor, contract.contract_amount_minor) == (4_500_000, 4_050_000)


def test_a_rep_at_capacity_delays_the_next_opportunity(store) -> None:
    job = _run(store, ticks=4)  # day 9: rep-1 holds two opportunities, lead 2 is qualified
    assert _lead(store, 2).state == "qualified"
    assert _opportunity(store, 2) is None
    request = identity.rep_request_id("rep-1", identity.opportunity_id(JOB, 2))
    assert [demand.request_id for demand in store.resource_demands()] == [request]
    for index in range(4, TICKS):
        job.run_tick(trigger_id=f"sales-{index}")
    facts = read_facts(store, JOB)
    freed = facts.opportunity(identity.opportunity_id(JOB, 1)).close.at
    assert freed == _day(19)
    assert facts.opportunity(identity.opportunity_id(JOB, 2)).created_at == freed
    assert check_invariants(store, JOB) == ()


def test_an_expansion_waits_until_its_account_is_a_customer(store) -> None:
    _run(store)
    facts = read_facts(store, JOB)
    first = next(item for item in facts.contracts
                 if item.opportunity_id == identity.opportunity_id(JOB, 0))
    expansion = facts.opportunity(identity.opportunity_id(JOB, 5))
    assert expansion.kind == v.EXPANSION and expansion.lead_id is None
    assert ORIGIN + 2 * DAY < first.signed_at == expansion.created_at


def test_a_configured_loss_at_qualification(store) -> None:
    job = _job(store)
    job.initialize({"reps": ["rep-1"], "rep_capacity": 1, "quotas": [], "cases": [
        {"account": "account-q", "rep": "rep-1", "amount_minor": 700_000, "outcome": "lost",
         "lost_at": "qualification", "loss_reason": "price"},
        {"account": "account-r", "rep": "rep-1", "amount_minor": 900_000},
    ]})
    for index in range(12):
        job.run_tick(trigger_id=f"sales-{index}")
    lost, waiting = _opportunity(store, 0), _opportunity(store, 1)
    assert (lost.state, lost.attributes["loss_reason"]) == (v.LOST, "price")
    assert _entity(store, v.CONTRACT, identity.contract_id(lost.id)) is None
    facts = read_facts(store, JOB)
    assert [item.trigger for item in facts.opportunity(lost.id).transitions] == ["lose"]
    # Capacity 1: the second opportunity opens when the first is lost.
    assert facts.opportunity(waiting.id).created_at == facts.opportunity(lost.id).close.at
    assert check_invariants(store, JOB) == ()


def _snapshot(store) -> tuple[list[str], list[str]]:
    entities = sorted(dumps(entity) for entity in store.entities()
                      if entity.entity_type in v.ENTITY_TYPES)
    events = [dumps(event) for event in store.events() if event.entity_type in v.ENTITY_TYPES]
    return entities, events


@pytest.mark.parametrize("factory", DURABLE)
def test_a_restarted_job_ends_as_an_uninterrupted_one(factory, tmp_path) -> None:
    namespace = f"sales_{uuid4().hex[:12]}"
    continuous = factory(tmp_path, namespace + "_a")
    try:
        _run(continuous)
        expected = _snapshot(continuous)
    finally:
        _close(continuous)
    first = factory(tmp_path, namespace + "_b")
    try:
        _run(first, ticks=11)
    finally:
        _close(first)
    restarted = factory(tmp_path, namespace + "_b")
    try:
        _run(restarted, ticks=TICKS - 11, start=11)
        assert _snapshot(restarted) == expected
        assert check_invariants(restarted, JOB) == ()
    finally:
        _close(restarted)


def test_a_replayed_reconciliation_writes_nothing(store) -> None:
    job = _run(store, ticks=14)
    before = _snapshot(store)
    position = store.simulation_position(owner_id=JOB)
    definition = metric_domain_catalog().get(v.DOMAIN_NAME)
    config = SalesPipelineConfig()
    _, engine = definition.build_runtime(store, config, position.logical_time,
                                         position.logical_tick, owner_id=JOB)
    backend = SimPyBackend(origin=position.logical_time)
    engine.rebuild_backend(backend)
    reconcile(store, engine, backend, config, job.state().bootstrap_state)
    assert _snapshot(store) == before
    replayed = job.run_tick(trigger_id="sales-13")
    assert replayed.logical_tick == 14
    assert _snapshot(store) == before
