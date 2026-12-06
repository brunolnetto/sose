"""#737: a restarted or crashed canonical Storefront job equals a continuous one.

Durable truth is the entities, the event log and the scheduled work; the
backend is rebuilt from them. The comparison covers every entity and event.
"""
from __future__ import annotations

import os
from uuid import uuid4

import pytest

from sose.examples.storefront import checkout, orders
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, data, job, run

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
TICKS = 50


@pytest.fixture(scope="module")
def continuous():
    store = MemoryPersistence()
    run(store, config=COMPRESSED, ticks=TICKS)
    return data(store)


def test_a_job_restarted_at_every_trigger_equals_a_continuous_job(continuous):
    store = MemoryPersistence()
    run(store, config=COMPRESSED, ticks=TICKS, restart=True)
    assert data(store) == continuous


def _crash_before(module, event: str, crashed: list, monkeypatch) -> None:
    original = module.act

    def act(engine, target, name, **kwargs):
        if name == event and target.id not in crashed:
            crashed.append(target.id)
            raise RuntimeError(f"process died before {event}")
        return original(engine, target, name, **kwargs)

    monkeypatch.setattr(module, "act", act)


def _run_with_recovery(store) -> None:
    current = job(store)
    current.initialize(COMPRESSED)
    for index in range(TICKS):
        recover = False
        while True:
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(store), True


def test_a_crash_between_saving_reservations_and_reserving_recovers_to_the_same_data(continuous, monkeypatch):
    crashed: list[str] = []
    _crash_before(checkout, "reserve", crashed, monkeypatch)
    store = MemoryPersistence()
    _run_with_recovery(store)
    assert len(crashed) == 4  # every checkout that could reserve its lines
    assert data(store) == continuous


def test_a_crash_between_saving_an_order_and_committing_its_units_recovers(continuous, monkeypatch):
    crashed: list[str] = []
    _crash_before(orders, "commit", crashed, monkeypatch)
    store = MemoryPersistence()
    _run_with_recovery(store)
    assert len(crashed) == 4  # once before each of the four committed reservations
    assert data(store) == continuous


def _sqlite(tmp_path):
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    return SQLiteIncrementalPersistence(tmp_path / "storefront.sqlite")


def _postgres(tmp_path):
    from sose.persistence.postgres import PostgresPersistence

    return PostgresPersistence(DSN, namespace=f"sf_{uuid4().hex[:12]}")


@pytest.mark.parametrize("factory", [
    pytest.param(_sqlite, id="sqlite"),
    pytest.param(_postgres, id="postgres",
                 marks=pytest.mark.skipif(not DSN, reason="SOSE_TEST_POSTGRES_DSN required")),
])
def test_authoritative_stores_hold_the_same_sessions_across_restarts(tmp_path, factory, continuous):
    store = factory(tmp_path)
    try:
        run(store, config=COMPRESSED, ticks=TICKS, restart=True)
        assert data(store) == continuous
    finally:
        close = getattr(store, "close", None)
        if callable(close):
            close()
