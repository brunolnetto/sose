"""#734: a step interrupted after writing its records but before its transition resumes.

Each case crashes the reconciler just before it sends one lifecycle event, then
recovers the trigger. The run must end exactly like an uninterrupted one.
"""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache

import pytest

from sose.backends.simpy import SimPyBackend
from sose.domain.entity import Entity
from sose.examples.catalog import metric_domain_catalog
from sose.examples.workforce_recruiting import employment, recruiting
from sose.examples.workforce_recruiting.entities import REQUISITION
from sose.examples.workforce_recruiting.foundation import entity_or_error, seed_reference
from sose.examples.workforce_recruiting.history import load_history
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

TRIGGERS = 45


class Interrupted(RuntimeError):
    pass


def _snapshot(store):
    entities = sorted((e.entity_type, e.id, e.state, e.version, sorted(e.attributes.items()))
                      for e in store.entities())
    transitions = [(e.entity_id, e.payload["trigger"], e.occurred_at)
                   for e in store.events() if e.name == "entity.state_transition"]
    return entities, transitions


def _run(config, interrupt=None):
    store = MemoryPersistence()
    job = SimulationJob(job_id="workforce-recovery",
                        definition=metric_domain_catalog().get("workforce_recruiting"),
                        persistence=store, backend_factory=lambda at: SimPyBackend(origin=at))
    job.initialize(config)
    interrupted = 0
    for index in range(TRIGGERS):
        try:
            job.run_trigger(trigger_id=f"t{index}")
        except Interrupted:
            interrupted += 1
            job.run_trigger(trigger_id=f"t{index}", recover=True)
    return _snapshot(store), interrupted


@lru_cache(maxsize=4)
def _uninterrupted(key):
    return _run(dict(key))[0]


CONFIGS = {
    "default": (),
    "dismissal": (("separation", "dismissal"),),
}


@pytest.mark.parametrize("module, event, config, nth", [
    (recruiting, "begin_screening", "default", 1),
    (recruiting, "pass_screening", "default", 1),
    (recruiting, "begin_interview", "default", 1),
    (recruiting, "extend_offer", "default", 1),
    # The second extend_offer is the requisition's, after the expiry is scheduled.
    (recruiting, "extend_offer", "default", 2),
    (recruiting, "reopen", "default", 1),
    (employment, "complete_onboarding", "default", 1),
    (employment, "start_absence", "default", 1),
    (employment, "end_absence", "default", 1),
    (employment, "change_role", "default", 1),
    (employment, "resign", "default", 1),
    (employment, "dismiss", "dismissal", 1),
    (employment, "separate", "default", 1),
])
def test_an_interrupted_step_resumes_to_the_uninterrupted_result(
        monkeypatch, module, event, config, nth):
    original = module.dispatch
    seen = {"count": 0}

    def interrupting(engine, entity, name, **kwargs):
        if name == event:
            seen["count"] += 1
            if seen["count"] == nth:
                raise Interrupted(name)
        return original(engine, entity, name, **kwargs)

    monkeypatch.setattr(module, "dispatch", interrupting)
    snapshot, interrupted = _run(dict(CONFIGS[config]))
    assert interrupted == 1
    assert snapshot == _uninterrupted(CONFIGS[config])


def test_seeding_and_lookups_fail_closed():
    store = MemoryPersistence()
    with pytest.raises(ValueError, match="candidate_count"):
        seed_reference(store, owner_id="o", candidate_count=0)
    with pytest.raises(RuntimeError, match="was not persisted"):
        entity_or_error(store, REQUISITION, "missing")


def test_history_ignores_entities_of_other_domains():
    store = MemoryPersistence()
    seed_reference(store, owner_id="o")
    with store.transaction() as uow:
        uow.save_entity(Entity(id="x", entity_type="other_domain", state="s",
                               created_at=store.entities()[0].created_at + timedelta(0)))
    history = load_history(store)
    assert set(history.records) == {REQUISITION}
