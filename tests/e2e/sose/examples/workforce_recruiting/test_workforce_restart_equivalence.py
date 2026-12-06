"""#734: the offer-expiry schedule and resource demands survive a runtime rebuild."""

from __future__ import annotations

from datetime import timedelta

from sose.backends.simpy import SimPyBackend
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting.entities import OFFER
from sose.examples.workforce_recruiting.foundation import application_id, offer_id
from sose.examples.workforce_recruiting.simulation import build_runtime
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence
from sose.testing.restart import restart_reference_runtime

JOB_ID = "workforce-restart"
VALIDITY = timedelta(days=4, hours=6)


def _job(store, config, triggers):
    job = SimulationJob(job_id=JOB_ID, definition=metric_domain_catalog().get("workforce_recruiting"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config)
    for index in range(triggers):
        job.run_trigger(trigger_id=f"t{index}")
    return job


def test_a_pending_offer_expiry_fires_at_its_exact_time_after_a_rebuild():
    store = MemoryPersistence()
    # Day 10: the offer is extended; no tick runs afterwards.
    _job(store, {"candidate_paths": ["let_offer_expire"], "offer_validity": VALIDITY}, 5)
    offer = store.entity(OFFER, offer_id(application_id(1)))
    assert offer.state == "extended" and len(store.scheduled_work()) == 1

    rebuilt = restart_reference_runtime(store, build_runtime, owner_id=JOB_ID,
                                        backend_factory=SimPyBackend)
    rebuilt.backend.run_until(offer.created_at + VALIDITY - timedelta(seconds=1))
    assert store.entity(OFFER, offer.id).state == "extended"
    rebuilt.backend.run_until(offer.created_at + VALIDITY)
    expired = store.entity(OFFER, offer.id)
    assert expired.state == "expired" and expired.updated_at == offer.created_at + VALIDITY
    assert store.scheduled_work() == ()


def test_a_waiting_recruiter_demand_is_restored_and_granted_after_a_rebuild():
    store = MemoryPersistence()
    # Day 6: candidates 1 and 2 have arrived; the second waits for the recruiter.
    _job(store, {"candidate_paths": ["accept_offer", "accept_offer"],
                 "application_interval": timedelta(0)}, 1)
    waiting = [demand.request_id for demand in store.resource_demands()]
    assert waiting == [f"recruiter:{application_id(2)}"]

    rebuilt = restart_reference_runtime(store, build_runtime, owner_id=JOB_ID,
                                        backend_factory=SimPyBackend)
    assert rebuilt.engine.resources.withdraw(rebuilt.backend, f"recruiter:{application_id(1)}")
    granted = rebuilt.engine.resources.reservation_for(f"recruiter:{application_id(2)}")
    assert granted is not None and store.resource_demands() == ()
