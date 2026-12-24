"""#943 part 3 (#966, option b): the owner is not part of the draw identity.

Two owners running the same domain with the same seed draw identical streams:
every draw's identity (stream, entity, mechanism, index) and value repeat, so the
two runs are perfectly correlated. This is the documented, intended behaviour
(docs/architecture/seed-map.md); distinct seeds, for example from an organization
root seed (#943 part 2), separate them. Reopen option (a), the owner in the draw
identity, if a use case needs two owners with one seed to diverge.
"""

from __future__ import annotations

from sose.backends.simpy import SimPyBackend
from sose.core.randomness import CounterRandomSource
from sose.examples.catalog import builtin_catalog
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

WORKLOAD = {"arrival": {"kind": "poisson", "rate": 2.0},
            "horizon": {"until": "PT24H", "max_cases": 6}}
TRIGGERS = 4


def _draws(monkeypatch, owner: str, seed: int) -> list[tuple]:
    original = CounterRandomSource._counter
    draws: list[tuple] = []

    def recording(source, *, stream, entity_id, mechanism, draw_index):
        value = original(source, stream=stream, entity_id=entity_id,
                         mechanism=mechanism, draw_index=draw_index)
        draws.append((source.root_seed, stream, entity_id, mechanism, draw_index, value))
        return value

    job = SimulationJob(job_id=owner, definition=builtin_catalog().get("mro"),
                        persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    with monkeypatch.context() as patch:
        patch.setattr(CounterRandomSource, "_counter", recording)
        job.initialize({"random_seed": seed}, workload=WORKLOAD)
        for index in range(TRIGGERS):
            job.run_trigger(trigger_id=f"t-{index}")
    return draws


def test_two_owners_with_the_same_seed_draw_identical_streams(monkeypatch) -> None:
    alice = _draws(monkeypatch, "owner:alice", 42)
    bob = _draws(monkeypatch, "owner:bob", 42)
    assert alice, "the workload run must draw"
    assert alice == bob


def test_distinct_seeds_separate_the_owners(monkeypatch) -> None:
    alice = _draws(monkeypatch, "owner:alice", 42)
    bob = _draws(monkeypatch, "owner:bob", 43)
    assert [draw[-1] for draw in alice] != [draw[-1] for draw in bob]
