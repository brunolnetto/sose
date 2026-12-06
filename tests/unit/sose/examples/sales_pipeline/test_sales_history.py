"""As-of reconstruction of a Sales Pipeline never reads a later fact (#732)."""

from __future__ import annotations

from datetime import UTC, datetime

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.sales_pipeline import identity
from sose.examples.sales_pipeline import vocabulary as v
from sose.examples.sales_pipeline.history import open_pipeline, read_facts
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

JOB = "sales-history"


def _run(ticks: int) -> MemoryPersistence:
    store = MemoryPersistence()
    job = SimulationJob(job_id=JOB, definition=metric_domain_catalog().get(v.DOMAIN_NAME),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize({})
    for index in range(ticks):
        job.run_tick(trigger_id=f"sales-{index}")
    return store


def _day(day: int, hour: int = 9) -> datetime:
    return datetime(2026, 1, day, hour, tzinfo=UTC)


def test_a_snapshot_is_the_same_before_and_after_later_facts() -> None:
    early, late = read_facts(_run(11), JOB), read_facts(_run(30), JOB)  # day 16 / day 35
    for at in (_day(9), _day(12), _day(13), _day(15), _day(16)):
        assert open_pipeline(early, at) == open_pipeline(late, at)
    assert open_pipeline(early, _day(30)) != open_pipeline(late, _day(30))
    assert [item.id for item in early.opportunities] != [item.id for item in late.opportunities]
    assert early.pipeline_id == late.pipeline_id == JOB


def test_stage_and_amount_are_read_as_of_their_own_time() -> None:
    facts = read_facts(_run(30), JOB)
    opportunity = facts.opportunity(identity.opportunity_id(JOB, 0))
    assert opportunity.state_at(_day(9, 8)) is None
    assert opportunity.revision_at(_day(9, 8)) is None
    assert [opportunity.state_at(_day(day)) for day in (9, 11, 12, 16, 19)] == [
        "qualification", "qualification", "proposal", "negotiation", v.WON]
    assert [opportunity.revision_at(_day(day))[1] for day in (11, 12)] == [5_000_000, 4_500_000]
    assert opportunity.close.at == _day(19)
    snapshot = open_pipeline(facts, _day(18))
    assert [(item.id, item.stage, item.amount_minor) for item in snapshot] == sorted([
        (identity.opportunity_id(JOB, 0), "negotiation", 4_500_000),
        (identity.opportunity_id(JOB, 1), "negotiation", 3_000_000),
    ])
    assert {item.expected_close_at for item in snapshot} == {datetime(2026, 2, 8, 9, tzinfo=UTC)}
    # Created at t is open at t; closed at t is not.
    at_19 = {item.id for item in open_pipeline(facts, _day(19))}
    assert identity.opportunity_id(JOB, 0) not in at_19
    assert identity.opportunity_id(JOB, 5) in at_19
    lead = facts.lead(identity.lead_id(JOB, 3))
    assert (lead.decision.trigger, lead.decision.at) == ("disqualify", _day(9))
    assert facts.lead(identity.lead_id(JOB, 0)).decision.trigger == "convert"


def test_facts_belong_to_one_pipeline() -> None:
    store = _run(30)
    assert read_facts(store, "another-pipeline").opportunities == ()
    facts = read_facts(store, JOB)
    assert (len(facts.reps), len(facts.leads), len(facts.opportunities),
            len(facts.contracts), len(facts.quotas)) == (2, 5, 5, 4, 2)
