"""Durable preemptive resources and cross-resource skew (#721, #610 P0 §3).

``DurablePreemptiveResourceManager`` is the second resource manager ``Engine`` wires
(``engine.preemptive_resources``), beside the ``DurableResourceManager`` measured in
``test_resource_lifecycle.py``, ``test_resource_withdraw_and_recovery.py`` and
``test_resource_contention.py``. This file covers what those do not:

- the preemptive lifecycle (request, grant, callback, release; queue and cancel);
- the durable two-callback preemption handshake (acquisition plus preemption signal,
  committed as one atomic swap with a ``ResourcePreemptionResult``);
- request cost as the durable preemption history grows;
- restart: rebuilding holders, pending demands, preemption history and interrupted
  releases, and a preemption of a restored holder through the rebuilt backend;
- a whole preemptive contention workload per profile (escalating priorities with and
  without preemption, mixed priorities, a skewed spread over several resources);
- cross-resource skew for both managers: one request on an idle resource beside N
  holders of a hot resource.

Durable state is seeded directly, with the identities the managers derive, outside the
timing. Every benchmark writes its adapter, mode, cardinalities and timed region to
``extra_info``; pytest-benchmark adds the commit SHA (``commit_info``) and the Python
runtime and machine (``machine_info``) to the same JSON report. Assertions count the
calls actually made, so they hold with ``--benchmark-only`` and with
``--benchmark-disable`` (where ``pedantic`` runs the target once).
"""
from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.identity import deterministic_id
from sose.core.preemption import DurablePreemptiveResourceManager
from sose.core.resources import DurableResourceManager
from sose.core.runtime import (
    PreemptiveResourceDefinition,
    PreemptiveResourceDemand,
    PreemptiveResourceReleaseIntent,
    PreemptiveResourceReservation,
    ResourceDefinition,
    ResourcePreemptionResult,
    ResourceReservation,
)
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

MODE = os.getenv("SOSE_BENCHMARK_MODE", "full")
QUICK = MODE == "quick"
SIZES = [10, 50] if QUICK else [10, 100, 1_000]
# The handshake case displaces one seeded holder per round, so ROUNDS <= min(SIZES).
ROUNDS = 3 if QUICK else 7
# Restart cases seed a fresh store per round; at 1,000 holders one restart takes
# seconds (see benchmarks/README.md), so the full run keeps three rounds there.
RESTART_ROUNDS = 3
REQUESTS = [24] if QUICK else [24, 96]
NOW = datetime(2026, 11, 21, 8, tzinfo=UTC)
HOLD = timedelta(minutes=5)
CREW = "crew"
HOLDER_PRIORITY = 100

ADAPTERS = (
    pytest.param(None, id="memory"),
    pytest.param(".sqlite3", id="sqlite-incremental"),
)


class _Stores:
    """Open stores of one test (one per round where state is rebuilt each round)."""

    def __init__(self, tmp_path, suffix) -> None:
        self._tmp_path = tmp_path
        self._suffix = suffix
        self._opened: list = []

    @property
    def adapter(self) -> str:
        return "memory" if self._suffix is None else "sqlite-incremental"

    def open(self):
        if self._suffix is None:
            store = MemoryPersistence()
        else:
            path = self._tmp_path / f"resources-{len(self._opened)}{self._suffix}"
            store = SQLiteIncrementalPersistence(path)
        self._opened.append(store)
        return store

    def close(self) -> None:
        for store in self._opened:
            close = getattr(store, "close", None)
            if callable(close):
                close()


@pytest.fixture
def stores(tmp_path, request):
    opened = _Stores(tmp_path, request.node.callspec.params.get("suffix"))
    try:
        yield opened
    finally:
        opened.close()


def _describe(benchmark, adapter: str, timed: str, **cardinalities) -> None:
    benchmark.extra_info.update(
        {"adapter": adapter, "mode": MODE, "timed_region": timed, **cardinalities}
    )


def _holder(request_id: str, sequence: int, *, priority: int, resource: str = CREW):
    return PreemptiveResourceReservation(
        reservation_id=deterministic_id("preemptive-resource-reservation", resource, request_id),
        request_id=request_id, resource_name=resource, acquired_at=NOW,
        priority=priority, sequence=sequence,
    )


def _seed(store, *, capacity: int, holders: int = 0, waiters: int = 0, history: int = 0,
          resource: str = CREW, extra_definitions: tuple[str, ...] = ()) -> None:
    """Write preemptive holders, waiters and preemption history directly.

    Holder ``i`` has priority ``HOLDER_PRIORITY + i``, so the last one is the first a
    preempting request displaces. Waiters queue in index order and never preempt.
    """
    with store.transaction() as uow:
        uow.save_preemptive_resource_definition(
            PreemptiveResourceDefinition(resource, capacity=capacity))
        for name in extra_definitions:
            uow.save_preemptive_resource_definition(PreemptiveResourceDefinition(name, capacity=1))
        for index in range(history):
            # A past preemption whose successor has since been released: the result
            # can only be written while its successor reservation exists.
            successor = _holder(f"old-urgent-{index:05d}", index + 1, priority=0,
                                resource=resource)
            displaced = _holder(f"old-holder-{index:05d}", index + 1,
                                priority=HOLDER_PRIORITY, resource=resource)
            uow.save_preemptive_resource_reservation(successor)
            uow.save_resource_preemption_result(ResourcePreemptionResult(
                result_id=deterministic_id(
                    "resource-preemption", displaced.reservation_id, successor.request_id),
                resource_name=resource,
                displaced_reservation_id=displaced.reservation_id,
                displaced_request_id=displaced.request_id,
                preempting_request_id=successor.request_id,
                successor_reservation_id=successor.reservation_id,
                preempted_at=NOW, sequence=index + 1,
            ))
            uow.delete_preemptive_resource_reservation(successor.reservation_id)
        for index in range(holders):
            uow.save_preemptive_resource_reservation(_holder(
                f"holder-{index:05d}", history + index + 1,
                priority=HOLDER_PRIORITY + index, resource=resource))
        for index in range(waiters):
            uow.save_preemptive_resource_demand(PreemptiveResourceDemand(
                request_id=f"waiter-{index:05d}", resource_name=resource,
                priority=10 * HOLDER_PRIORITY + index, preempt=False, requested_at=NOW,
                sequence=history + holders + index + 1,
            ))


def _rebuilt(store):
    backend = SimPyBackend(origin=NOW)
    manager = DurablePreemptiveResourceManager(store)
    manager.rebuild_backend(backend)
    backend.run_until(NOW)
    return manager, backend


# --- lifecycle --------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("active", SIZES, ids=lambda size: f"{size}-holders")
def test_preemptive_grant_callback_then_release(benchmark, stores, suffix, active):
    """One preemptive request granted on arrival, its callback run, then released."""
    store = stores.open()
    _seed(store, capacity=active + 1, holders=active)
    manager, backend = _rebuilt(store)
    ids, acquired, released = count(), [], []

    def cycle():
        request_id = f"cycle-{next(ids)}"
        reservation = manager.ensure_requested(
            backend, resource_name=CREW, request_id=request_id, requested_at=NOW,
            priority=0, on_acquired=acquired.append,
        )
        released.append(manager.release(backend, reservation.reservation_id))
        backend.run_until(NOW)
        return reservation

    benchmark.pedantic(cycle, rounds=ROUNDS, iterations=1)
    calls = next(ids)
    assert [r.request_id for r in acquired] == [f"cycle-{i}" for i in range(calls)]
    assert released == [True] * calls
    assert len(store.preemptive_resource_reservations()) == active
    assert store.preemptive_resource_demands() == ()
    assert store.preemptive_resource_release_intents() == ()
    assert store.resource_preemption_results() == ()   # free capacity never preempts
    _describe(benchmark, stores.adapter, "ensure_requested + release + run_until",
              holders=active, capacity=active + 1)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("pending", SIZES, ids=lambda size: f"{size}-waiters")
def test_preemptive_cancel_pending_request(benchmark, stores, suffix, pending):
    """Withdraw one queued non-preempting request among ``pending`` others."""
    store = stores.open()
    _seed(store, capacity=1, holders=1, waiters=pending)
    manager, backend = _rebuilt(store)
    victims, withdrawn = count(), []

    def enqueue():
        request_id = f"victim-{next(victims)}"
        assert manager.ensure_requested(
            backend, resource_name=CREW, request_id=request_id, requested_at=NOW,
            priority=20 * HOLDER_PRIORITY, preempt=False,
        ) is None
        return (request_id,), {}

    def withdraw(request_id):
        withdrawn.append(manager.withdraw(backend, request_id))

    benchmark.pedantic(withdraw, setup=enqueue, rounds=ROUNDS, iterations=1)
    assert withdrawn == [True] * next(victims)
    assert len(store.preemptive_resource_demands()) == pending
    assert [r.request_id for r in store.preemptive_resource_reservations()] == ["holder-00000"]
    # Idempotent: withdrawing an already withdrawn request changes nothing.
    assert manager.withdraw(backend, "victim-0") is False
    _describe(benchmark, stores.adapter, "withdraw of a pending demand",
              holders=1, waiters=pending, capacity=1)


# --- durable preemption handshake ---------------------------------------------------


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("active", SIZES, ids=lambda size: f"{size}-holders")
def test_preemption_handshake(benchmark, stores, suffix, active):
    """An urgent request preempts the worst of ``active`` holders of a full resource.

    The timed call saves the demand, receives the backend's acquisition and preemption
    callbacks, commits the swap and its ``ResourcePreemptionResult`` atomically and runs
    the caller's callback. Round ``k`` displaces the ``k``-th worst seeded holder.
    """
    store = stores.open()
    _seed(store, capacity=active, holders=active, waiters=active)
    manager, backend = _rebuilt(store)
    urgents, acquired = count(), []

    def preempt():
        return manager.ensure_requested(
            backend, resource_name=CREW, request_id=f"urgent-{next(urgents)}",
            requested_at=NOW, priority=0, preempt=True, on_acquired=acquired.append,
        )

    benchmark.pedantic(preempt, rounds=ROUNDS, iterations=1)
    calls = next(urgents)
    urgent_ids = [f"urgent-{i}" for i in range(calls)]
    assert [r.request_id for r in acquired] == urgent_ids
    results = sorted(store.resource_preemption_results(), key=lambda r: r.sequence)
    assert [r.preempting_request_id for r in results] == urgent_ids
    assert [r.displaced_request_id for r in results] == [
        f"holder-{active - 1 - i:05d}" for i in range(calls)]
    holders = {r.request_id for r in store.preemptive_resource_reservations()}
    assert len(holders) == active and set(urgent_ids) <= holders
    assert len(store.preemptive_resource_demands()) == active   # waiters stay queued
    _describe(benchmark, stores.adapter, "ensure_requested(preempt=True) + handshake",
              holders=active, waiters=active, capacity=active)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("history", SIZES, ids=lambda size: f"{size}-past-preemptions")
def test_preemptive_request_scales_with_preemption_history(benchmark, stores, suffix, history):
    """Grant and release on a free resource as the durable preemption history grows.

    New demands take the next sequence after every demand, reservation and preemption
    result, so the history is scanned on every request.
    """
    store = stores.open()
    _seed(store, capacity=1, history=history)
    manager, backend = _rebuilt(store)
    ids, sequences = count(), []

    def cycle():
        reservation = manager.ensure_requested(
            backend, resource_name=CREW, request_id=f"cycle-{next(ids)}", requested_at=NOW,
        )
        sequences.append(reservation.sequence)
        assert manager.release(backend, reservation.reservation_id)
        backend.run_until(NOW)

    benchmark.pedantic(cycle, rounds=ROUNDS, iterations=1)
    assert sequences == [history + 1] * next(ids)
    assert store.preemptive_resource_reservations() == ()
    assert len(store.resource_preemption_results()) == history
    _describe(benchmark, stores.adapter, "ensure_requested + release + run_until",
              preemption_results=history, capacity=1)


# --- restart ------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-holders-and-waiters")
def test_preemptive_rebuild_with_holders_waiters_and_interrupted_releases(
    benchmark, stores, suffix, size,
):
    """Restart over ``size`` holders, ``size`` waiters, ``size`` past preemptions and a
    release intent on every tenth holder.

    Each round seeds a fresh store outside the timing. The timed region is a fresh
    manager's rebuild (validation, finalizing the interrupted releases, restoring the
    backend) and the run that durably grants the freed capacity to the best waiters.
    """
    interrupted = len(range(0, size, 10))
    outcome = []

    def crashed_store():
        store = stores.open()
        _seed(store, capacity=size, holders=size, waiters=size, history=size)
        with store.transaction() as uow:
            for index in range(0, size, 10):
                holder = _holder(f"holder-{index:05d}", size + index + 1,
                                 priority=HOLDER_PRIORITY + index)
                uow.save_preemptive_resource_release_intent(PreemptiveResourceReleaseIntent(
                    intent_id=deterministic_id(
                        "preemptive-resource-release", holder.reservation_id),
                    reservation_id=holder.reservation_id, resource_name=CREW,
                    requested_at=NOW,
                ))
        return (store,), {}

    def restart(store):
        backend = SimPyBackend(origin=NOW)
        restored = DurablePreemptiveResourceManager(store).rebuild_backend(backend)
        backend.run_until(NOW)
        outcome.append((store, restored))

    benchmark.pedantic(restart, setup=crashed_store, rounds=RESTART_ROUNDS, iterations=1)
    for store, restored in outcome:
        assert restored == 2 * size - interrupted
        assert store.preemptive_resource_release_intents() == ()
        holders = {r.request_id for r in store.preemptive_resource_reservations()}
        assert len(holders) == size
        # Lowest priority value first: the first `interrupted` waiters take the slots.
        assert {f"waiter-{i:05d}" for i in range(interrupted)} <= holders
        assert len(store.preemptive_resource_demands()) == size - interrupted
        assert len(store.resource_preemption_results()) == size
    _describe(benchmark, stores.adapter, "rebuild_backend + run_until on a fresh manager",
              holders=size, waiters=size, preemption_results=size,
              interrupted_releases=interrupted, capacity=size)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("active", SIZES, ids=lambda size: f"{size}-holders")
def test_restart_then_preempt_a_restored_holder(benchmark, stores, suffix, active):
    """A fresh process rebuilds ``active`` holders and ``active`` waiters, then an urgent
    request preempts a restored holder through the rebuilt backend's leases.

    Each round seeds a fresh store outside the timing. A restart *between* the two
    handshake callbacks (durable holder plus preempting demand) is not timed here: the
    SimPy backend raises an unhandled ``Interrupt`` when it replays both in one step
    (see the #721 report); the durable side of that crash is covered by
    ``tests/unit/sose/core/test_durable_preemption.py`` with a controlled backend.
    """
    acquired, outcome = [], []

    def stopped_store():
        store = stores.open()
        _seed(store, capacity=active, holders=active, waiters=active)
        return (store,), {}

    def restart_and_preempt(store):
        manager, backend = _rebuilt(store)
        reservation = manager.ensure_requested(
            backend, resource_name=CREW, request_id="urgent", requested_at=NOW,
            priority=0, preempt=True, on_acquired=acquired.append,
        )
        outcome.append((store, reservation))

    benchmark.pedantic(restart_and_preempt, setup=stopped_store, rounds=RESTART_ROUNDS, iterations=1)
    assert [r.request_id for r in acquired] == ["urgent"] * len(outcome)
    for store, reservation in outcome:
        assert reservation is not None and reservation.request_id == "urgent"
        [result] = store.resource_preemption_results()
        assert result.displaced_request_id == f"holder-{active - 1:05d}"
        assert result.successor_reservation_id == reservation.reservation_id
        assert len(store.preemptive_resource_demands()) == active   # waiters stay queued
        assert len(store.preemptive_resource_reservations()) == active
    _describe(benchmark, stores.adapter,
              "rebuild_backend + run_until + ensure_requested(preempt=True) on a fresh manager",
              holders=active, waiters=active, capacity=active)


# --- preemptive contention workload ---------------------------------------------------

# name: (resources, capacity per resource, resource of request i, priority, preempt)
SKEW = (0, 0, 0, 0, 1, 1, 2, 3)   # half the requests on one resource of four
PREEMPTIVE_PROFILES = {
    "escalating-preempt": (1, 4, lambda i, n: 0, lambda i, n: n - i, True),
    "escalating-queued": (1, 4, lambda i, n: 0, lambda i, n: n - i, False),
    "mixed-preempt": (1, 4, lambda i, n: 0, lambda i, n: (i * 7) % 5, True),
    "skewed-mixed-preempt": (4, 2, lambda i, n: SKEW[i % 8], lambda i, n: (i * 7) % 5, True),
}


class _CountingStore:
    """Delegate everything; count the durable transactions the manager opens."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.transactions = 0

    def transaction(self, *args, **kwargs):
        self.transactions += 1
        return self._inner.transaction(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _percentile(values: list[int], fraction: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


def _preemptive_workload(resources_count, capacity, resource_of, priority, preempt, requests):
    """Every request arrives at NOW; holders are released each HOLD until drained."""
    inner = MemoryPersistence()
    names = [f"resource-{index}" for index in range(resources_count)]
    with inner.transaction() as uow:
        for name in names:
            uow.save_preemptive_resource_definition(
                PreemptiveResourceDefinition(name, capacity=capacity))
    store = _CountingStore(inner)
    manager, backend = _rebuilt(store)
    store.transactions = 0
    granted_at: dict[str, datetime] = {}
    released: list[str] = []

    def on_acquired(reservation):
        granted_at[reservation.request_id] = backend.now

    started = time.perf_counter()
    max_queue = 0
    for index in range(requests):
        manager.ensure_requested(
            backend, resource_name=names[resource_of(index, requests)],
            request_id=f"request-{index:04d}", requested_at=NOW,
            priority=priority(index, requests), preempt=preempt, on_acquired=on_acquired,
        )
        max_queue = max(max_queue, len(inner.preemptive_resource_demands()))
    while holders := inner.preemptive_resource_reservations():
        backend.run_until(backend.now + HOLD)
        for holder in holders:
            assert manager.release(backend, holder.reservation_id)
            released.append(holder.request_id)
        backend.run_until(backend.now)
    elapsed = time.perf_counter() - started

    results = inner.resource_preemption_results()
    waits = [int((granted_at[f"request-{i:04d}"] - NOW) / HOLD) for i in range(requests)]
    return {
        "throughput_per_s": round(requests / elapsed, 1),
        "preemptions": len(results),
        "released": len(released),
        "wait_p50_slots": _percentile(waits, 0.50),
        "wait_p95_slots": _percentile(waits, 0.95),
        "wait_max_slots": max(waits),
        "max_queue_length": max_queue,
        "transactions": store.transactions,
        "transactions_per_request": round(store.transactions / requests, 2),
        "results": results,
        "released_ids": released,
        "waits": waits,
        "leftover": (inner.preemptive_resource_demands(),
                     inner.preemptive_resource_release_intents()),
    }


@pytest.mark.parametrize("requests", REQUESTS, ids=lambda size: f"{size}-requests")
@pytest.mark.parametrize("profile", sorted(PREEMPTIVE_PROFILES))
def test_preemptive_contention_profile(benchmark, profile, requests):
    """The whole workload on a fresh memory store; counts go to ``extra_info``."""
    resources_count, capacity, resource_of, priority, preempt = PREEMPTIVE_PROFILES[profile]
    metrics = benchmark.pedantic(
        _preemptive_workload,
        args=(resources_count, capacity, resource_of, priority, preempt, requests),
        rounds=ROUNDS, iterations=1,
    )
    results = metrics.pop("results")
    released_ids = metrics.pop("released_ids")
    waits = metrics.pop("waits")
    assert metrics.pop("leftover") == ((), ())

    # Every request ends exactly once: displaced by a preemption or released.
    displaced = [r.displaced_request_id for r in results]
    assert sorted(displaced + released_ids) == [f"request-{i:04d}" for i in range(requests)]
    assert len(set(displaced)) == len(displaced)
    for result in results:   # only a strictly more urgent request displaces a holder
        displaced_index = int(result.displaced_request_id.split("-")[1])
        preempting_index = int(result.preempting_request_id.split("-")[1])
        assert priority(preempting_index, requests) < priority(displaced_index, requests)
        assert resource_of(preempting_index, requests) == resource_of(displaced_index, requests)
    # Demand + grant (+ release intent + finalize) per request; a preemption commits the
    # successor's grant and the displaced holder's end in one transaction.
    preemptions = metrics["preemptions"]
    assert metrics["transactions"] == 4 * requests - 2 * preemptions
    total = resources_count * capacity
    if profile == "escalating-preempt":
        # Each arrival is more urgent than every holder: it displaces the worst one.
        assert preemptions == requests - total
        assert metrics["max_queue_length"] == 0 and waits == [0] * requests
        assert released_ids == [f"request-{i:04d}" for i in range(requests - total, requests)]
    if profile == "escalating-queued":
        assert preemptions == 0
        assert metrics["max_queue_length"] == requests - total
        # The first `total` arrivals hold; the queue is served most urgent (latest
        # arrival) first, `total` per hold period.
        queue = range(requests - 1, total - 1, -1)
        expected = [0] * requests
        for position, index in enumerate(queue):
            expected[index] = 1 + position // total
        assert waits == expected
    benchmark.extra_info.update(metrics)
    _describe(benchmark, "memory", "whole workload on a fresh store",
              requests=requests, resources=resources_count, capacity=capacity,
              preempt=preempt, profile=profile)


# --- cross-resource skew --------------------------------------------------------------


def _ordinary_seed(store, *, hot: int) -> None:
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition("hot", capacity=hot))
        uow.save_resource_definition(ResourceDefinition("cold", capacity=1))
        for index in range(hot):
            request_id = f"holder-{index:05d}"
            uow.save_resource_reservation(ResourceReservation(
                reservation_id=deterministic_id("resource-reservation", "hot", request_id),
                request_id=request_id, resource_name="hot", acquired_at=NOW,
                sequence=index + 1,
            ))


def _ordinary_rebuilt(store):
    backend = SimPyBackend(origin=NOW)
    manager = DurableResourceManager(store)
    manager.rebuild_backend(backend)
    backend.run_until(NOW)
    return manager, backend


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("hot", SIZES, ids=lambda size: f"{size}-hot-holders")
@pytest.mark.parametrize("kind", ["ordinary", "preemptive"])
def test_idle_resource_request_beside_a_hot_resource(benchmark, stores, suffix, hot, kind):
    """Grant and release on an idle resource while another resource has ``hot`` holders.

    Both managers scan every durable reservation and demand, whatever the resource, so
    this isolates the cost one resource's load puts on requests for another.
    """
    store = stores.open()
    if kind == "ordinary":
        _ordinary_seed(store, hot=hot)
        manager, backend = _ordinary_rebuilt(store)
        reservations = store.resource_reservations
    else:
        _seed(store, capacity=hot, holders=hot, resource="hot", extra_definitions=("cold",))
        manager, backend = _rebuilt(store)
        reservations = store.preemptive_resource_reservations
    ids, granted = count(), []

    def cycle():
        reservation = manager.ensure_requested(
            backend, resource_name="cold", request_id=f"cold-{next(ids)}", requested_at=NOW,
        )
        granted.append(reservation.resource_name)
        assert manager.release(backend, reservation.reservation_id)
        backend.run_until(NOW)

    benchmark.pedantic(cycle, rounds=ROUNDS, iterations=1)
    assert granted == ["cold"] * next(ids)
    current = reservations()
    assert len(current) == hot and {r.resource_name for r in current} == {"hot"}
    _describe(benchmark, stores.adapter, "ensure_requested + release + run_until",
              manager=kind, hot_holders=hot, hot_capacity=hot, cold_capacity=1)
