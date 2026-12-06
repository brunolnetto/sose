"""Durable Container level operations, waiters and recovery (#722, #610 P0 §3).

Every case seeds durable Container records directly, with the identities and
sequences ``DurableContainerManager`` itself assigns, and rebuilds a SimPy backend
from them outside the timing. Timed regions:

- ``level operation``: one ``put`` or ``get`` of one unit and the ``run_until`` that
  commits it, with ``size`` completed operations in the durable history.
- ``handoff``: a put of one unit that serves the oldest of ``size`` getters waiting
  on an empty container, or a get that frees room in a full container for the oldest
  of ``size`` blocked putters. An untimed setup queues one more waiter, so every
  round sees ``size`` of them.
- ``wake fan-out``: one put of ``size`` units that serves all ``size`` getters
  waiting on an empty container; each round rebuilds that state, untimed, on a fresh
  adapter. Every commit re-reads the whole durable Container state, so the fan-out
  grows quadratically with the waiters and runs ``BACKLOG_ROUNDS``.
- ``rebuild``: a fresh manager rebuilding a backend, and settling it, over ``size``
  waiting getters, ``size`` blocked putters and ``size`` completed operations.

Assertions hold whatever the number of rounds (``--benchmark-disable`` runs one):
they check the durable and backend levels, the order waiters are served in and that
no operation is lost or applied twice, against the calls counted. Every case records
the adapter and its cardinalities in ``extra_info``.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime
from itertools import count, pairwise

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.containers import DurableContainerManager
from sose.core.runtime import (
    ContainerDefinition,
    ContainerOperationIntent,
    ContainerOperationResult,
    ContainerState,
)
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
SIZES = [10, 100] if QUICK else [10, 100, 1_000]
ROUNDS = 3 if QUICK else 7
# Whole-backlog workloads grow quadratically with the backlog (see the module docstring).
BACKLOG_ROUNDS = 3
NOW = datetime(2026, 11, 21, 8, tzinfo=UTC)
TANK = "tank"

ADAPTERS = (
    pytest.param(None, id="memory"),
    pytest.param(".sqlite3", id="sqlite-incremental"),
)


def _open(tmp_path, suffix, name="containers"):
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


def _intent(request_id, operation, sequence, *, name=TANK, amount=1.0):
    return ContainerOperationIntent(
        request_id=request_id, container_name=name, operation=operation, amount=amount,
        requested_at=NOW, sequence=sequence,
    )


def _seed(persistence, name, *, capacity, level, history=0, waiting_gets=0, blocked_puts=0,
          start=1):
    """Write Container records directly; sequences follow history, gets, puts.

    History alternates a unit away from ``level`` and back, so it ends at ``level``.
    Sequences start at ``start``, so several containers can share one sequence space.
    """
    sequence = count(start)
    with persistence.transaction() as uow:
        uow.save_container_definition(ContainerDefinition(name, capacity=capacity, initial=level))
        uow.save_container_state(ContainerState(name, level=level))
        away = "get" if level > 0 else "put"
        back = "put" if away == "get" else "get"
        for index in range(history):
            operation = away if index % 2 == 0 else back
            before = level if index % 2 == 0 else (level - 1 if away == "get" else level + 1)
            after = before + 1 if operation == "put" else before - 1
            intent = _intent(f"{name}-done-{index:05d}", operation, next(sequence), name=name)
            uow.save_container_operation_intent(intent)
            uow.save_container_operation_result(ContainerOperationResult(
                request_id=intent.request_id, container_name=name, operation=operation,
                amount=1.0, completed_at=NOW, level_before=before, level_after=after,
                sequence=intent.sequence,
            ))
            uow.delete_container_operation_intent(intent.request_id)
        if history % 2:  # close the last excursion so the durable state stays at ``level``
            intent = _intent(f"{name}-done-{history:05d}", back, next(sequence), name=name)
            uow.save_container_operation_intent(intent)
            before = level - 1 if away == "get" else level + 1
            uow.save_container_operation_result(ContainerOperationResult(
                request_id=intent.request_id, container_name=name, operation=back, amount=1.0,
                completed_at=NOW, level_before=before, level_after=level, sequence=intent.sequence,
            ))
            uow.delete_container_operation_intent(intent.request_id)
        for index in range(waiting_gets):
            uow.save_container_operation_intent(
                _intent(f"{name}-waiter-{index:05d}", "get", next(sequence), name=name))
        for index in range(blocked_puts):
            uow.save_container_operation_intent(
                _intent(f"{name}-blocked-{index:05d}", "put", next(sequence), name=name))


def _rebuilt(persistence):
    backend = SimPyBackend(origin=NOW)
    containers = DurableContainerManager(persistence)
    containers.rebuild_backend(backend)
    backend.run_until(NOW)
    return containers, backend


def _operate(containers, backend, operation, request_id, amount=1.0):
    getattr(containers, operation)(backend, container_name=TANK, request_id=request_id,
                                   amount=amount, requested_at=NOW)
    backend.run_until(NOW)


def _level(persistence, name=TANK):
    [state] = [state for state in persistence.container_states() if state.name == name]
    return state.level


def _served(persistence, prefix):
    results = sorted((r for r in persistence.container_operation_results()
                      if r.request_id.startswith(prefix)), key=lambda result: result.sequence)
    return [result.request_id for result in results]


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-completed")
@pytest.mark.parametrize("operation", ["put", "get"])
def test_container_level_operation(benchmark, tmp_path, suffix, size, operation):
    """Put or get one unit with ``size`` completed operations in the durable history."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, TANK, capacity=1_000_000.0, level=1_000.0, history=size)
        containers, backend = _rebuilt(persistence)
        history = len(persistence.container_operation_results())
        requests = []

        def operate():
            requests.append(f"{operation}-{len(requests):05d}")
            _operate(containers, backend, operation, requests[-1])

        benchmark.pedantic(operate, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, operation=operation, completed_history=history,
                operations=len(requests))
        delta = len(requests) if operation == "put" else -len(requests)
        assert _level(persistence) == 1_000.0 + delta
        assert backend.container_snapshot(TANK).level == 1_000.0 + delta
        assert persistence.container_operation_intents() == ()
        assert len(persistence.container_operation_results()) == history + len(requests)
        mine = sorted((r for r in persistence.container_operation_results()
                       if r.request_id in requests), key=lambda result: result.sequence)
        assert [r.request_id for r in mine] == requests
        assert all(r.sequence > history for r in mine)
        assert all(a.level_after == b.level_before for a, b in pairwise(mine))
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-waiters")
@pytest.mark.parametrize("side", ["waiting-getters", "blocked-putters"])
def test_container_handoff_to_the_oldest_waiter(benchmark, tmp_path, suffix, size, side):
    """Serve the oldest of ``size`` waiters: a put on an empty, or a get on a full, tank."""
    persistence = _open(tmp_path, suffix)
    try:
        waiting = side == "waiting-getters"
        capacity, level = (1_000_000.0, 0.0) if waiting else (10.0, 10.0)
        prefix = f"{TANK}-waiter-" if waiting else f"{TANK}-blocked-"
        _seed(persistence, TANK, capacity=capacity, level=level,
              waiting_gets=size if waiting else 0, blocked_puts=0 if waiting else size)
        containers, backend = _rebuilt(persistence)
        queued, operations = count(size), []

        def queue_one_more():
            _operate(containers, backend, "get" if waiting else "put", f"{prefix}{next(queued):05d}")
            return (), {}

        def serve():
            operations.append(f"serve-{len(operations):05d}")
            _operate(containers, backend, "put" if waiting else "get", operations[-1])

        benchmark.pedantic(serve, setup=queue_one_more, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, side=side, capacity=capacity, waiters=size,
                operations=len(operations))
        assert _served(persistence, prefix) == [f"{prefix}{i:05d}" for i in range(len(operations))]
        assert _served(persistence, "serve-") == operations
        assert _level(persistence) == level
        snapshot = backend.container_snapshot(TANK)
        assert snapshot.level == level
        assert (snapshot.queued_gets if waiting else snapshot.queued_puts) == size
        assert len(persistence.container_operation_intents()) == size
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-waiters")
def test_container_put_wakes_every_waiting_getter(benchmark, tmp_path, suffix, size):
    """One put of ``size`` units serves all ``size`` getters waiting on an empty tank."""
    adapters, rounds = [], count()

    def fresh_waiters():
        persistence = _open(tmp_path, suffix, name=f"fanout-{next(rounds)}")
        adapters.append(persistence)
        _seed(persistence, TANK, capacity=float(size), level=0.0, waiting_gets=size)
        containers, backend = _rebuilt(persistence)
        return (containers, backend), {}

    def fan_out(containers, backend):
        _operate(containers, backend, "put", "refill", amount=float(size))

    try:
        benchmark.pedantic(fan_out, setup=fresh_waiters, rounds=BACKLOG_ROUNDS, iterations=1)
        _record(benchmark, suffix, waiters=size, refill_amount=size, replays=len(adapters))
        for persistence in adapters:
            results = sorted(persistence.container_operation_results(),
                             key=lambda result: result.sequence)
            assert [r.request_id for r in results] == [
                *(f"{TANK}-waiter-{i:05d}" for i in range(size)), "refill"]
            # The refill commits first; waiters then drain it in queue order, once each.
            assert [r.level_before for r in results[:-1]] == [float(size - i) for i in range(size)]
            assert results[-1].level_before == 0.0
            assert _level(persistence) == 0.0
            assert persistence.container_operation_intents() == ()
    finally:
        for persistence in adapters:
            _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-each")
def test_container_rebuild_with_pending_waiters(benchmark, tmp_path, suffix, size):
    """Rebuild ``size`` waiting getters, ``size`` blocked putters and ``size`` completed ops."""
    persistence = _open(tmp_path, suffix)
    try:
        _seed(persistence, "empty", capacity=1_000_000.0, level=0.0, history=size,
              waiting_gets=size)
        _seed(persistence, "full", capacity=10.0, level=10.0, blocked_puts=size,
              start=2 * size + 1)
        intents = persistence.container_operation_intents()

        def rebuild():
            backend = SimPyBackend(origin=NOW)
            restored = DurableContainerManager(persistence).rebuild_backend(backend)
            backend.run_until(NOW)
            return restored, backend

        restored, backend = benchmark.pedantic(rebuild, rounds=ROUNDS, iterations=1)
        _record(benchmark, suffix, waiting_getters=size, blocked_putters=size,
                completed_history=size)
        assert restored == 2 + 2 * size
        assert backend.container_snapshot("empty").queued_gets == size
        assert backend.container_snapshot("full").queued_puts == size
        assert backend.container_snapshot("empty").level == 0.0
        assert backend.container_snapshot("full").level == 10.0
        assert persistence.container_operation_intents() == intents
        assert _level(persistence, "empty") == 0.0
        assert _level(persistence, "full") == 10.0
    finally:
        _close(persistence)
