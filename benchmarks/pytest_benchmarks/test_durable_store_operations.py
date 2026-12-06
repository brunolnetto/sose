"""Durable Store operations, waiters, capacity and recovery (#722, #610 P0 §3).

Every case seeds durable Store records directly, with the identities and sequences
``DurableStoreManager`` itself assigns, and rebuilds a SimPy backend from them
outside the timing. Timed regions:

- ``put``: one ``DurableStoreManager.put`` and the ``run_until`` that commits it,
  into a FIFO store already holding ``size`` items.
- ``get by kind``: one ``get`` and its commit on a FIFO, priority or filter store
  holding ``size`` items. An untimed setup puts one refill item first, so every round
  sees ``size`` live items. The filter store's ``size`` seeded items never match: the
  filter scans them all before reaching the refill.
- ``get with consumed history``: the same ``get`` on a store holding one item, with
  ``size`` committed selections (``StoreGetResult``) already in the durable history.
- ``handoff``: a put that wakes the oldest of ``size`` waiting getters, or a get that
  frees a slot in a full store for the oldest of ``size`` blocked putters. An untimed
  setup queues one more waiter, so every round sees ``size`` of them.
- ``rebuild``: a fresh manager rebuilding a backend, and settling it, over ``size``
  items in a full store, ``size`` blocked putters and ``size`` waiting getters.
- ``crash replay``: a rebuild that completes ``size`` put intents and ``size`` get
  requests left pending by a crash; each round restores that state on a fresh
  adapter outside the timing. Every commit re-reads the whole durable Store state,
  so the replay grows quadratically with the backlog and runs ``BACKLOG_ROUNDS``.
- ``idempotent replay``: ``ensure_put`` of a stored item and ``ensure_selection`` of
  a committed request, beside ``size`` items and ``size`` consumed selections.

Assertions hold whatever the number of rounds (``--benchmark-disable`` runs one):
they check order, conservation of items and idempotence against the calls counted.
Every case records the adapter and its cardinalities in ``extra_info``.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime
from itertools import count

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.runtime import (
    DurableStoreItem,
    StoreDefinition,
    StoreGetRequest,
    StoreGetResult,
    StorePutIntent,
)
from sose.core.stores import DurableStoreManager
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
SIZES = [10, 100] if QUICK else [10, 100, 1_000]
ROUNDS = 3 if QUICK else 7
# Whole-backlog workloads grow quadratically with the backlog (see the module docstring).
BACKLOG_ROUNDS = 3
NOW = datetime(2026, 11, 21, 8, tzinfo=UTC)
STORE = "inbox"
FILTERS = {"hot": lambda item: item.value["hot"]}

ADAPTERS = (
    pytest.param(None, id="memory"),
    pytest.param(".sqlite3", id="sqlite-incremental"),
)


def _open(tmp_path, suffix, name="stores"):
    if suffix is None:
        return MemoryPersistence()
    return SQLiteIncrementalPersistence(tmp_path / f"{name}{suffix}")


def _close(persistence):
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


def _record(benchmark, suffix, **cardinalities):
    benchmark.extra_info["persistence_adapter"] = "memory" if suffix is None else "sqlite-incremental"
    benchmark.extra_info.update(cardinalities)


def _item(item_id, sequence, *, store=STORE, priority=100, hot=False):
    return DurableStoreItem(
        item_id=item_id, store_name=store, value={"id": item_id, "hot": hot},
        priority=priority, sequence=sequence,
    )


def _seed(persistence, definition, *, items=0, history=0, blocked_puts=0, waiting_gets=0,
          priority=lambda index: 100, start=1):
    """Write Store records directly; sequences follow history, items, puts, gets.

    Sequences start at ``start``, so several stores can share one sequence space.
    """
    sequence = count(start)
    with persistence.transaction() as uow:
        uow.save_store_definition(definition)
        for index in range(history):  # as ``commit_get`` does: request, result, delete
            item = _item(f"consumed-{index:05d}", next(sequence), store=definition.name)
            request = StoreGetRequest(request_id=f"done-{index:05d}", store_name=definition.name,
                                      requested_at=NOW, sequence=next(sequence))
            uow.save_store_get_request(request)
            uow.save_store_get_result(StoreGetResult(
                request_id=request.request_id, store_name=definition.name, item=item,
                completed_at=NOW, sequence=request.sequence,
            ))
            uow.delete_store_get_request(request.request_id)
        for index in range(items):
            uow.save_store_item(_item(f"{definition.name}-item-{index:05d}", next(sequence),
                                      store=definition.name, priority=priority(index)))
        for index in range(blocked_puts):
            item_id = f"{definition.name}-blocked-{index:05d}"
            uow.save_store_put_intent(StorePutIntent(
                item_id=item_id, store_name=definition.name, value={"id": item_id, "hot": False},
                priority=100, requested_at=NOW, sequence=next(sequence),
            ))
        for index in range(waiting_gets):
            uow.save_store_get_request(StoreGetRequest(
                request_id=f"{definition.name}-waiter-{index:05d}", store_name=definition.name,
                requested_at=NOW, sequence=next(sequence),
            ))


def _rebuilt(persistence):
    backend = SimPyBackend(origin=NOW)
    stores = DurableStoreManager(persistence, filters=FILTERS)
    stores.rebuild_backend(backend)
    backend.run_until(NOW)
    return stores, backend


def _put(stores, backend, item_id, *, priority=100, hot=False, store=STORE):
    stores.put(backend, store_name=store, item_id=item_id, value={"id": item_id, "hot": hot},
               priority=priority, requested_at=NOW)
    backend.run_until(NOW)


def _get(stores, backend, request_id, *, filter_key=None, store=STORE):
    stores.get(backend, store_name=store, request_id=request_id, requested_at=NOW,
               filter_key=filter_key)
    backend.run_until(NOW)


def _selected(persistence, prefix):
    """Item ids consumed by requests starting with ``prefix``, in request order."""
    results = sorted((r for r in persistence.store_get_results() if r.request_id.startswith(prefix)),
                     key=lambda result: result.sequence)
    return [result.item.item_id for result in results]


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-items")
def test_store_put(benchmark, tmp_path, suffix, size):
    """Put one item into a FIFO store already holding ``size`` items."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition(STORE), items=size)
        stores, backend = _rebuilt(persistence)
        puts = []

        def put():
            item_id = f"new-{len(puts):05d}"
            puts.append(item_id)
            _put(stores, backend, item_id)

        benchmark.pedantic(put, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, store_kind="fifo", live_items=size, puts=len(puts))
        assert persistence.store_put_intents() == ()
        items = sorted(persistence.store_items(), key=lambda item: item.sequence)
        assert len(items) == size + len(puts)
        assert [item.item_id for item in items[size:]] == puts
        assert [item.sequence for item in items] == list(range(1, size + len(puts) + 1))
        assert backend.store_snapshot(STORE).size == size + len(puts)
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-items")
@pytest.mark.parametrize("kind", ["fifo", "priority", "filter"])
def test_store_get_by_kind(benchmark, tmp_path, suffix, size, kind):
    """Get the head item of a ``kind`` store holding ``size`` items (refilled untimed)."""
    persistence = _open(tmp_path, suffix)
    try:
        # Priority: the last seeded item has the best (lowest) priority.
        _seed(persistence, StoreDefinition(STORE, kind=kind), items=size,
              priority=lambda index: size - index)
        stores, backend = _rebuilt(persistence)
        refills, gets = count(), []

        def refill():
            _put(stores, backend, f"refill-{next(refills):05d}", priority=10 * size, hot=True)
            return (), {}

        def get():
            gets.append(f"get-{len(gets):05d}")
            _get(stores, backend, gets[-1], filter_key="hot" if kind == "filter" else None)

        benchmark.pedantic(get, setup=refill, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, store_kind=kind, live_items=size, gets=len(gets))
        expected = {
            "fifo": [f"{STORE}-item-{index:05d}" for index in range(len(gets))],
            "priority": [f"{STORE}-item-{size - 1 - index:05d}" for index in range(len(gets))],
            "filter": [f"refill-{index:05d}" for index in range(len(gets))],
        }[kind]
        assert _selected(persistence, "get-") == expected
        assert len(persistence.store_items()) == size
        assert persistence.store_get_requests() == ()
        assert persistence.store_put_intents() == ()
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-consumed")
def test_store_get_with_consumed_history(benchmark, tmp_path, suffix, size):
    """Get one item while ``size`` committed selections stay in the durable history."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition(STORE), history=size)
        stores, backend = _rebuilt(persistence)
        refills, gets = count(), []

        def refill():
            _put(stores, backend, f"refill-{next(refills):05d}")
            return (), {}

        def get():
            gets.append(f"get-{len(gets):05d}")
            _get(stores, backend, gets[-1])

        benchmark.pedantic(get, setup=refill, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, store_kind="fifo", live_items=1, consumed_history=size,
                gets=len(gets))
        assert _selected(persistence, "get-") == [f"refill-{i:05d}" for i in range(len(gets))]
        assert len(persistence.store_get_results()) == size + len(gets)
        assert persistence.store_items() == ()
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-waiters")
def test_store_put_wakes_the_oldest_waiting_getter(benchmark, tmp_path, suffix, size):
    """Put one item into an empty store with ``size`` getters waiting on it."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition(STORE), waiting_gets=size)
        stores, backend = _rebuilt(persistence)
        waiters, puts = count(size), []

        def queue_one_more():
            _get(stores, backend, f"{STORE}-waiter-{next(waiters):05d}")
            return (), {}

        def put():
            puts.append(f"new-{len(puts):05d}")
            _put(stores, backend, puts[-1])

        benchmark.pedantic(put, setup=queue_one_more, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, store_kind="fifo", waiting_getters=size, puts=len(puts))
        served = sorted(persistence.store_get_results(), key=lambda result: result.sequence)
        assert [r.request_id for r in served] == [f"{STORE}-waiter-{i:05d}" for i in range(len(puts))]
        assert [r.item.item_id for r in served] == puts
        assert len(persistence.store_get_requests()) == size
        assert persistence.store_items() == ()
        assert backend.store_snapshot(STORE).queued_gets == size
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-blocked")
def test_store_get_admits_the_oldest_blocked_putter(benchmark, tmp_path, suffix, size):
    """Get from a full store (capacity ``size``) with ``size`` putters blocked on it."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition(STORE, capacity=size), items=size, blocked_puts=size)
        stores, backend = _rebuilt(persistence)
        blocked, gets = count(size), []

        def block_one_more():
            _put(stores, backend, f"{STORE}-blocked-{next(blocked):05d}")
            return (), {}

        def get():
            gets.append(f"get-{len(gets):05d}")
            _get(stores, backend, gets[-1])

        benchmark.pedantic(get, setup=block_one_more, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, store_kind="fifo", capacity=size, blocked_putters=size,
                gets=len(gets))
        assert _selected(persistence, "get-") == [f"{STORE}-item-{i:05d}" for i in range(len(gets))]
        items = {item.item_id for item in persistence.store_items()}
        assert len(items) == size
        assert {f"{STORE}-blocked-{i:05d}" for i in range(len(gets))} <= items
        assert len(persistence.store_put_intents()) == size
        assert backend.store_snapshot(STORE).queued_puts == size
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-each")
def test_store_rebuild_with_pending_waiters(benchmark, tmp_path, suffix, size):
    """Rebuild ``size`` items in a full store, ``size`` blocked putters and ``size`` getters."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition("full", capacity=size), items=size, blocked_puts=size)
        _seed(persistence, StoreDefinition("empty"), waiting_gets=size, start=2 * size + 1)

        def rebuild():
            backend = SimPyBackend(origin=NOW)
            restored = DurableStoreManager(persistence, filters=FILTERS).rebuild_backend(backend)
            backend.run_until(NOW)
            return restored, backend

        restored, backend = benchmark.pedantic(rebuild, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, live_items=size, blocked_putters=size, waiting_getters=size)
        assert restored == 3 * size
        assert backend.store_snapshot("full").size == size
        assert backend.store_snapshot("full").queued_puts == size
        assert backend.store_snapshot("empty").queued_gets == size
        assert len(persistence.store_items()) == size
        assert len(persistence.store_put_intents()) == size
        assert len(persistence.store_get_requests()) == size
        assert persistence.store_get_results() == ()
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-pairs")
def test_store_crash_replay_completes_pending_operations(benchmark, tmp_path, suffix, size):
    """Rebuild after a crash left ``size`` put intents and ``size`` get requests pending.

    Put ``i`` and get ``i`` were requested in turn, so the replay must hand put ``i`` to
    get ``i``. Each round seeds that state on a fresh adapter outside the timing.
    """
    adapters, rounds = [], count()

    def crash():
        persistence = _open(tmp_path, suffix, name=f"crash-{next(rounds)}")
        adapters.append(persistence)
        with persistence.transaction() as uow:
            uow.save_store_definition(StoreDefinition(STORE))
            for index in range(size):
                uow.save_store_put_intent(StorePutIntent(
                    item_id=f"put-{index:05d}", store_name=STORE, value={"index": index},
                    priority=100, requested_at=NOW, sequence=2 * index + 1,
                ))
                uow.save_store_get_request(StoreGetRequest(
                    request_id=f"get-{index:05d}", store_name=STORE, requested_at=NOW,
                    sequence=2 * index + 2,
                ))
        return (persistence,), {}

    def replay(persistence):
        backend = SimPyBackend(origin=NOW)
        restored = DurableStoreManager(persistence).rebuild_backend(backend)
        backend.run_until(NOW)
        return restored

    try:
        restored = benchmark.pedantic(replay, setup=crash, rounds=BACKLOG_ROUNDS, iterations=1)
        _record(benchmark, suffix, pending_puts=size, pending_gets=size, replays=len(adapters))
        assert restored == 2 * size
        for persistence in adapters:
            results = persistence.store_get_results()
            assert sorted((r.request_id, r.item.item_id) for r in results) == [
                (f"get-{i:05d}", f"put-{i:05d}") for i in range(size)
            ]
            assert persistence.store_items() == ()
            assert persistence.store_put_intents() == ()
            assert persistence.store_get_requests() == ()
    finally:
        for persistence in adapters:
            _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-records")
@pytest.mark.parametrize("operation", ["ensure-put", "ensure-selection"])
def test_store_idempotent_replay(benchmark, tmp_path, suffix, size, operation):
    """Replay a completed put or selection beside ``size`` items and ``size`` selections."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, StoreDefinition(STORE), items=size, history=size)
        stores, backend = _rebuilt(persistence)
        stored = _item(f"{STORE}-item-{size - 1:05d}", 2 * size + size)
        selected = f"done-{size - 1:05d}"

        def replay():
            if operation == "ensure-put":
                return stores.ensure_put(backend, store_name=STORE, item_id=stored.item_id,
                                         value=stored.value, requested_at=NOW)
            return stores.ensure_selection(backend, store_name=STORE, request_id=selected,
                                           requested_at=NOW)

        replayed = benchmark.pedantic(replay, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, operation=operation, live_items=size, consumed_history=size)
        if operation == "ensure-put":
            assert replayed == stored
        else:
            assert replayed.request_id == selected
            assert replayed.item.item_id == f"consumed-{size - 1:05d}"
        assert len(persistence.store_items()) == size
        assert len(persistence.store_get_results()) == size
        assert persistence.store_put_intents() == ()
        assert persistence.store_get_requests() == ()
    finally:
        _close(persistence)
