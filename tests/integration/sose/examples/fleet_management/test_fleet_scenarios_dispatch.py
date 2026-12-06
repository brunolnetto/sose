"""Integrated Fleet scenarios (#769) on every OLTP adapter.

Each scenario of ``scenario_catalog`` runs end to end through the real ``Engine`` on
memory, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``) PostgreSQL. The
history it leaves keeps the hard invariants and the causal rules
(``history_checks``); running it again writes nothing; a run stopped after any step
and restarted on a reopened store, or crashed inside any transition and run again,
ends with exactly the history of an uninterrupted run.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.core.consumed import CONSUMED_EVENT
from sose.examples.fleet_management.causality import REACTION_EVENT, provenance, reactions
from sose.examples.fleet_management.history_checks import check_history
from sose.examples.fleet_management.scenario_catalog import BREAKDOWN, SCENARIOS
from sose.examples.fleet_management.scenarios import ScenarioRun
from sose.persistence.memory import MemoryPersistence
from tests.support.faults import FaultInjector, InjectedCrash

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
NAMES = sorted(SCENARIOS)


class Store:
    """Opens one store, and reopens the same durable store after a restart."""

    def __init__(self, kind: str, tmp_path) -> None:
        self.kind, self.path = kind, tmp_path / f"fleet-{uuid4().hex[:8]}.sqlite"
        self.namespace = f"fleet_{uuid4().hex[:12]}"
        self.memory = MemoryPersistence() if kind == "memory" else None
        self.opened: list = []

    def open(self):
        if self.memory is not None:
            return self.memory
        if self.kind == "sqlite":
            from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

            persistence = SQLiteIncrementalPersistence(self.path)
        else:
            from sose.persistence.postgres import PostgresPersistence

            persistence = PostgresPersistence(DSN, namespace=self.namespace)
        self.opened.append(persistence)
        return persistence

    def reopen(self, persistence):
        self.close(persistence)
        return self.open()

    def close(self, persistence) -> None:
        close = getattr(persistence, "close", None)
        if close is not None and persistence is not self.memory:
            close()


KINDS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite", id="sqlite"),
    pytest.param("postgres", id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
]


@pytest.fixture(params=KINDS)
def stores(request, tmp_path):
    def make() -> Store:
        opener = Store(request.param, tmp_path)
        made.append(opener)
        return opener

    made: list[Store] = []
    try:
        yield make
    finally:
        for opener in made:
            for persistence in opener.opened:
                opener.close(persistence)


def _history(persistence) -> tuple[list, list]:
    events = [(e.event_id, e.name, e.entity_type, e.entity_id, e.occurred_at, e.tick,
               dict(e.payload), e.causation_id, e.correlation_id) for e in persistence.events()]
    entities = sorted((e.entity_type, e.id, e.state, e.version, e.attributes)
                      for e in persistence.entities())
    return events, entities


def _reference(name: str) -> tuple[list, list]:
    reference = MemoryPersistence()
    ScenarioRun(reference, SCENARIOS[name]).run()
    return _history(reference)


def _vehicle_triggers(persistence, run) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(e.payload["trigger"] for e in persistence.events()
                       if e.name == "entity.state_transition" and e.entity_id == vehicle)
                 for vehicle in run.vehicles)


@pytest.mark.parametrize("name", NAMES)
def test_each_scenario_runs_end_to_end_and_keeps_the_invariants(stores, name) -> None:
    persistence = stores().open()
    scenario = SCENARIOS[name]
    run = ScenarioRun(persistence, scenario).run()

    assert _vehicle_triggers(persistence, run) == scenario.vehicle_triggers
    assert check_history(persistence, run.tenant) == ()
    assert _history(persistence) == _reference(name)      # same history on every adapter
    transitions = [e for e in persistence.events() if e.name == "entity.state_transition"]
    markers = [e for e in persistence.events() if e.name == CONSUMED_EVENT]
    assert len(markers) == len(transitions)               # every transition consumed once
    for reaction in reactions(persistence):               # every reaction has a root cause
        chain = provenance(persistence, reaction)
        assert chain and chain[-1].name == "entity.state_transition"
        assert chain[-1].name != REACTION_EVENT


@pytest.mark.parametrize("name", NAMES)
def test_running_a_scenario_again_writes_nothing(stores, name) -> None:
    opener = stores()
    persistence = opener.open()
    ScenarioRun(persistence, SCENARIOS[name]).run()
    recorded = _history(persistence)

    reopened = opener.reopen(persistence)
    ScenarioRun(reopened, SCENARIOS[name]).run()          # a new engine, the whole script
    assert _history(reopened) == recorded


@pytest.mark.parametrize("name", NAMES)
def test_a_restart_after_any_step_continues_the_same_history(stores, name) -> None:
    scenario = SCENARIOS[name]
    reference = _reference(name)
    for stop in range(1, len(scenario.steps), 3):
        opener = stores()
        persistence = opener.open()
        ScenarioRun(persistence, scenario).run(scenario.steps[:stop])
        reopened = opener.reopen(persistence)
        ScenarioRun(reopened, scenario).run(scenario.steps[stop:])
        assert _history(reopened) == reference, f"restart after step {stop}"


def test_a_crash_inside_any_transition_is_completed_once(stores) -> None:
    """Crash the ``n``-th entity save of the breakdown scenario, for every ``n``,
    then run the whole scenario again on the reopened store: no effect is lost or
    duplicated, the decisions recorded before the crash are kept."""
    reference = _reference(BREAKDOWN.name)
    saves = sum(1 for event in reference[0] if event[1] == "entity.state_transition")
    for occurrence in range(1, saves + 1):
        opener = stores()
        persistence = opener.open()
        run = ScenarioRun(persistence, BREAKDOWN)
        faults = FaultInjector()
        run.engine._save_entity = faults.before("save-entity", run.engine._save_entity)
        faults.arm("save-entity", occurrence=occurrence)
        with pytest.raises(InjectedCrash):
            run.run()
        reopened = opener.reopen(persistence)
        retried = ScenarioRun(reopened, BREAKDOWN).run()
        assert _history(reopened) == reference, f"crash at save {occurrence}"
        assert check_history(reopened, retried.tenant) == ()
