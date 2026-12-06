"""#747: synthetic CSAT and NPS, and derived lifecycle health, from persisted Subscription SaaS runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import builtin_catalog
from sose.examples.subscription_saas.experience import subscription_experiences
from sose.examples.subscription_saas.scenarios import ORIGIN
from sose.examples.subscription_saas.simulation import (
    build_runtime,
    reconcile_plan_change,
    request_cancellation,
    request_plan_change,
    seed_reference,
    withdraw_cancellation,
)
from sose.examples.subscription_saas.survey import experience_metrics, job_experience_metrics
from sose.jobs.runner import SimulationJob
from sose.persistence.codec import dumps
from sose.persistence.memory import MemoryPersistence
from sose.survey import SurveyContractError

DEFINITION = builtin_catalog().get("subscription_saas")
# Tick 1 h; the change is applied at 11:30 (inside the 11:00-12:00 tick) and its
# entitlement switch is committed by the reconcile hook at the 12:00 boundary.
CONFIG = {"plan_change_after": "PT2H30M"}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
OWNER = "saas-survey"


def _job(store, job_id="saas-survey"):
    return SimulationJob(job_id=job_id, definition=DEFINITION, persistence=store,
                         backend_factory=lambda at: SimPyBackend(origin=at))


def _run(config=CONFIG, *, ticks=5, restart=False, store=None):
    store = MemoryPersistence() if store is None else store
    job = _job(store)
    job.initialize(config)
    for index in range(ticks):
        if restart:
            job = _job(store)
        job.run_tick(trigger_id=f"t{index}")
    return store, job


def _data(store) -> list[str]:
    entities = sorted(store.entities(), key=lambda e: (e.entity_type, e.id))
    events = sorted(store.events(), key=lambda e: e.event_id)
    return [dumps(item) for item in (*entities, *events)]


def _us(at: datetime) -> int:
    return (at - EPOCH) // timedelta(microseconds=1)


def _records(metrics) -> list[str]:
    return [r.model_dump_json() for r in (*metrics.csat.responses, *metrics.nps.responses)]


def test_hand_checked_signals_population_and_logical_time():
    _, job = _run()
    metrics = job_experience_metrics(job)
    assert (metrics.window_start, metrics.window_end) == (ORIGIN, ORIGIN + timedelta(hours=5))
    (csat,) = metrics.csat.responses
    assert csat.signals == {"provisioning_hours": 0.5}
    assert csat.observed_at_us == _us(ORIGIN + timedelta(hours=3))  # the switch commit, not a wall clock
    assert csat.subject.entity_type == "saas_change_request" and csat.subject.respondent_id == "customer-1"
    (nps,) = metrics.nps.responses
    assert nps.signals == {"provisioning_hours": 0.5, "tenure_days": 5 / 24}
    assert nps.observed_at_us == _us(metrics.window_end)
    assert nps.subject.respondent_id == "customer-1" and nps.subject.entity_type == "saas_subscription"
    for result in (metrics.csat, metrics.nps):
        assert result.coverage.eligible == 1 and result.coverage.exact
        assert result.root_seed == 1531 and {r.provenance.root_seed for r in result.responses} == {1531}
    (health,) = metrics.health.scores
    assert health.components == {"retained": 1.0, "no_cancellation_request": 1.0, "provisioning": 0.875}
    assert health.score == pytest.approx(97.5) and metrics.health.observed is False
    assert metrics.csat_top_two_box == metrics.csat.metric and metrics.nps_score == metrics.nps.metric


def test_records_after_the_window_end_are_not_read():
    store, _ = _run()
    early = experience_metrics(store, start_at=ORIGIN, observed_until=ORIGIN + timedelta(hours=2), root_seed=1)
    # The change and its occurrence exist, but their transitions come after the window end.
    assert early.csat.coverage.excluded["pending"] == 1 and early.csat.responses == ()
    assert early.health.scores[0].score == 100.0
    before = experience_metrics(store, start_at=ORIGIN, observed_until=ORIGIN - timedelta(hours=1), root_seed=1)
    assert before.health.subscriptions == 0 and before.nps.coverage.units == 0


@pytest.mark.parametrize(("after", "lag"), [("PT3H", 0.0), ("PT2H15M", 0.75), ("PT2H59M", 1 / 60)])
def test_the_switch_wait_is_the_persisted_tick_quantization(after, lag):
    _, job = _run({"plan_change_after": after})
    assert job_experience_metrics(job).csat.responses[0].signals["provisioning_hours"] == pytest.approx(lag)


def test_before_the_change_is_applied_it_is_pending():
    _, job = _run({"plan_change_after": "PT3H"}, ticks=2)
    metrics = job_experience_metrics(job)
    assert metrics.csat.coverage.excluded["pending"] == 1 and metrics.csat.responses == ()
    assert metrics.csat.metric is None and metrics.csat.summary is None
    assert metrics.nps.responses[0].signals["provisioning_hours"] == 0.0
    assert metrics.health.scores[0].score == 100.0


def test_restart_gives_the_same_records_and_metrics_never_write_the_store():
    store, job = _run()
    before = _data(store)
    first = job_experience_metrics(job)
    assert _data(store) == before
    restarted_store, _ = _run(restart=True)
    again = job_experience_metrics(_job(restarted_store))
    assert _records(again) == _records(first) and again.health == first.health
    assert _data(restarted_store) == before
    # Asking for metrics mid-run leaves the run itself unchanged.
    probed = MemoryPersistence()
    job = _job(probed)
    job.initialize(CONFIG)
    for index in range(5):
        job.run_tick(trigger_id=f"t{index}")
        job_experience_metrics(job)
    assert _data(probed) == before


def test_the_run_seed_seeds_the_draws():
    _, job = _run({**CONFIG, "random_seed": 77})
    metrics = job_experience_metrics(job)
    _, base = _run()
    base_metrics = job_experience_metrics(base)
    assert {r.provenance.root_seed for r in metrics.nps.responses} == {77}
    # Same identity, same draw keys: only the seed differs.
    assert [r.provenance.draw_key for r in metrics.nps.responses] == [
        r.provenance.draw_key for r in base_metrics.nps.responses]
    assert metrics.health == base_metrics.health


def test_a_subscription_without_an_account_identity_has_no_respondent():
    _, job = _run({**CONFIG, "customer_id": "  "})
    metrics = job_experience_metrics(job)
    for result in (metrics.csat, metrics.nps):
        assert result.responses == () and result.metric is None
        assert result.coverage.excluded["without_customer"] == 1
    (health,) = metrics.health.scores
    assert health.customer_id is None and health.score == pytest.approx(97.5)


def test_an_uninitialized_job_is_refused():
    with pytest.raises(SurveyContractError, match="not initialized"):
        job_experience_metrics(_job(MemoryPersistence()))


def _runtime():
    store = MemoryPersistence()
    entities = seed_reference(store, owner_id=OWNER)
    _, engine = build_runtime(store, owner_id=OWNER)
    backend = SimPyBackend(origin=ORIGIN)
    engine.rebuild_backend(backend)
    return store, entities, engine, backend


def _metrics(store, at):
    return experience_metrics(store, start_at=ORIGIN, observed_until=at, root_seed=5)


def test_cancellation_lifecycle_moves_health_and_population_but_not_nps_signals():
    store, entities, engine, backend = _runtime()
    change = request_plan_change(store, engine, backend, entities=entities, ordinal=1, target_plan="pro",
                                 effective_at=ORIGIN + timedelta(days=2))
    backend.run_until(ORIGIN + timedelta(days=2))
    reconcile_plan_change(store, engine, entities=entities, change_id=change.id)
    applied = _metrics(store, ORIGIN + timedelta(days=2))
    request_cancellation(store, engine, entities=entities)
    pending = _metrics(store, ORIGIN + timedelta(days=2))
    assert subscription_experiences(store, observed_until=ORIGIN + timedelta(days=2))[0].state == \
        "cancellation_pending"
    # NPS does not read cancellation: same record. Health does.
    assert pending.nps.responses == applied.nps.responses
    assert (applied.health.scores[0].score, pending.health.scores[0].score) == (100.0, 20.0)
    backend.run_until(ORIGIN + timedelta(days=31))
    end = ORIGIN + timedelta(days=31)
    ended = _metrics(store, end)
    assert ended.nps.coverage.excluded["churned"] == 1 and ended.nps.responses == ()
    assert (ended.health.ended, ended.health.scores) == (1, ())
    assert ended.csat.responses == applied.csat.responses  # the delivered change is still surveyed
    # Records after the window end are not read.
    assert _metrics(store, end - timedelta(days=2)).health.scores[0].score == 20.0


def test_a_change_cancelled_by_cancellation_was_never_delivered_and_withdrawal_restores_retention():
    store, entities, engine, backend = _runtime()
    request_plan_change(store, engine, backend, entities=entities, ordinal=1, target_plan="pro",
                        effective_at=ORIGIN + timedelta(days=5))
    request_cancellation(store, engine, entities=entities)
    metrics = _metrics(store, ORIGIN)
    assert metrics.csat.coverage.excluded == {"pending": 0, "cancelled": 1, "without_customer": 0}
    assert metrics.health.scores[0].score == pytest.approx(20.0)
    withdraw_cancellation(store, engine, entities=entities)
    restored = _metrics(store, ORIGIN)
    assert restored.health.scores[0].components == {
        "retained": 1.0, "no_cancellation_request": 0.0, "provisioning": 1.0}
    assert restored.health.scores[0].score == pytest.approx(70.0)
