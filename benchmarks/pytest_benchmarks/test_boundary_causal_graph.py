"""Boundary causal graph: blocked claims, ancestry, descendants, cycles (#727, #610 P1).

Durable messages and deliveries are seeded directly with the identities
``BoundaryService.publish`` derives, outside the timed region. Every typed edge is
a ``causation_kind="boundary"`` link to the parent's message ID, in one correlation,
with the child produced one second after its parent, so the seeded state is one
``publish`` would accept and ``audit_causal_history`` certifies.

Graph shapes have the same number of messages (``size``) and differ only in their
edges, so their numbers compare the same operation over equivalent workloads:

- ``chain``: message ``i`` is caused by ``i - 1`` (depth ``size - 1``);
- ``tree``: message ``i`` is caused by ``(i - 1) // 4`` (depth about log4 size);
- ``fan-out``: every message is caused by message 0 (depth 1).

Timed regions (one call per round, ``pedantic(iterations=1)``):

- ``blocked-claim``: one ``claim_next`` for a destination whose backlog holds
  ``blocked`` deliveries ordered before the claimable ones; each blocked child has
  an unconsumed or a missing typed parent and is causally rejected.
- ``publish-leaf``: one ``publish`` of a new child of the deepest message: the
  ancestry walk plus the scan for existing descendants.
- ``ancestry-check``: an idempotent replay of the deepest message, which walks its
  whole ancestry and then returns the durable delivery.
- ``descendant-check``: one ``publish`` of a late parent whose ``fanout`` typed
  children are already durable and waiting for it.
- ``cycle-rejection``: one ``publish`` that would close a cycle of ``length``
  messages; it is rejected and leaves nothing durable.
- ``causal-audit``: ``audit_causal_history`` over a whole graph.

Every case records the adapter and its cardinalities in ``extra_info``; the JSON
report also carries the commit SHA (``commit_info``) and the runtime and machine
(``machine_info``).
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from sose.composition.audit import audit_causal_history
from sose.composition.boundary import BoundaryMessage, BoundaryService, DeliveryStatus
from sose.composition.model import BoundaryDelivery
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
SIZES = [10, 100] if QUICK else [100, 1_000]
FANOUTS = [10, 100] if QUICK else [10, 100, 1_000]
CYCLES = [2, 32] if QUICK else [2, 32, 512]
ROUNDS = 3 if QUICK else 5
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)
LEASE = timedelta(hours=1)
BRANCHING = 4

ADAPTERS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite-incremental", id="sqlite-incremental"),
]

SHAPES = {
    "chain": lambda index: index - 1,
    "tree": lambda index: (index - 1) // BRANCHING,
    "fan-out": lambda index: 0,
}


@contextmanager
def _store(adapter, tmp_path):
    persistence = (
        MemoryPersistence() if adapter == "memory"
        else SQLiteIncrementalPersistence(tmp_path / "causal.sqlite3")
    )
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if callable(close):
            close()


def _message(identity, *, parent=None, at=NOW, destination="downstream", cause=None):
    """``parent`` is a message; ``cause`` is a bare typed message ID that may be unknown."""
    cause = parent.message_id if parent is not None else cause
    return BoundaryMessage.create(
        contract_name="benchmark.causal", contract_version=1,
        source_domain="source", source_identity=identity, destination_domain=destination,
        occurrence_key="1", correlation_id="graph", causation_id=cause,
        causation_kind=None if cause is None else "boundary",
        produced_at=at, payload={"identity": identity},
    )


def _seed(persistence, messages) -> None:
    with persistence.transaction() as uow:
        for message in messages:
            uow.save_boundary_message(message)
            uow.save_boundary_delivery(BoundaryDelivery.pending(message))


def _deliveries(persistence):
    with persistence.transaction() as uow:
        return uow.boundary_deliveries()


def _graph(shape, size):
    """Messages in topological order and the depth of each."""
    parent_of = SHAPES[shape]
    messages, depths = [], []
    for index in range(size):
        parent = None if index == 0 else parent_of(index)
        depth = 0 if parent is None else depths[parent] + 1
        messages.append(_message(
            f"node-{index:06d}", parent=None if parent is None else messages[parent],
            at=NOW + timedelta(seconds=depth),
        ))
        depths.append(depth)
    return messages, depths


def _record(benchmark, adapter, **cardinalities) -> None:
    benchmark.extra_info["persistence_adapter"] = adapter
    benchmark.extra_info.update(cardinalities)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("blocker", ["unconsumed-parent", "missing-parent"])
@pytest.mark.parametrize("blocked", SIZES, ids=lambda size: f"{size}-blocked")
def test_claim_skips_causally_blocked(benchmark, tmp_path, adapter, blocker, blocked):
    with _store(adapter, tmp_path) as persistence:
        parents = [
            _message(f"parent-{index:06d}", destination="upstream") for index in range(blocked)
        ]
        children = [
            _message(
                f"child-{index:06d}", at=NOW + timedelta(seconds=1),
                parent=parent if blocker == "unconsumed-parent" else None,
                cause=f"never-published-{index}",
            )
            for index, parent in enumerate(parents)
        ]
        ready = [
            _message(f"ready-{index:06d}", at=NOW + timedelta(seconds=2))
            for index in range(ROUNDS)
        ]
        _seed(persistence, (parents if blocker == "unconsumed-parent" else []) + children + ready)
        service = BoundaryService(persistence)
        owners = count()
        leases = []

        def claim():
            leases.append(service.claim_next(
                owner_id=f"worker-{next(owners)}", now=NOW + timedelta(seconds=2),
                lease_duration=LEASE, destination_domain="downstream",
            ))

        benchmark.pedantic(claim, rounds=ROUNDS, iterations=1)
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        # Ready messages share produced_at, so the claim order is by delivery ID.
        ready_order = sorted(ready, key=lambda m: BoundaryDelivery.pending(m).delivery_id)
        assert leases
        assert [lease.message_id for lease in leases] == [
            m.message_id for m in ready_order[:len(leases)]
        ]
        blocked_ids = {m.message_id for m in children}
        statuses = {d.message_id: d.status for d in _deliveries(persistence)}
        assert {statuses[i] for i in blocked_ids} == {DeliveryStatus.PENDING}
    _record(
        benchmark, adapter, blocked_deliveries=blocked, blocker=blocker, claims=len(leases),
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-messages")
def test_publish_leaf(benchmark, tmp_path, adapter, shape, size):
    with _store(adapter, tmp_path) as persistence:
        messages, depths = _graph(shape, size)
        _seed(persistence, messages)
        service = BoundaryService(persistence)
        deepest = max(range(size), key=lambda index: (depths[index], index))
        leaves = iter(
            _message(
                f"leaf-{index}", parent=messages[deepest],
                at=messages[deepest].produced_at + timedelta(seconds=1),
            )
            for index in range(ROUNDS)
        )

        published = []
        benchmark.pedantic(
            lambda: published.append(service.publish(next(leaves))),
            rounds=ROUNDS, iterations=1,
        )
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        assert published
        assert {d.status for d in published} == {DeliveryStatus.PENDING}
        assert len(_deliveries(persistence)) == size + len(published)
    _record(
        benchmark, adapter, graph_shape=shape, messages=size,
        ancestry_depth=depths[deepest] + 1, published=len(published),
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-messages")
def test_ancestry_check(benchmark, tmp_path, adapter, shape, size):
    with _store(adapter, tmp_path) as persistence:
        messages, depths = _graph(shape, size)
        _seed(persistence, messages)
        service = BoundaryService(persistence)
        deepest = max(range(size), key=lambda index: (depths[index], index))
        replayed = messages[deepest]

        delivery = benchmark.pedantic(
            service.publish, args=(replayed,), rounds=ROUNDS, iterations=1,
        )
        assert delivery == BoundaryDelivery.pending(replayed)
        assert len(_deliveries(persistence)) == size
    _record(
        benchmark, adapter, graph_shape=shape, messages=size,
        ancestry_depth=depths[deepest], replays=ROUNDS,
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("fanout", FANOUTS, ids=lambda size: f"{size}-children")
def test_descendant_check(benchmark, tmp_path, adapter, fanout):
    with _store(adapter, tmp_path) as persistence:
        parents = [_message(f"late-parent-{index}") for index in range(ROUNDS)]
        children = [
            _message(
                f"child-{index}-{child:06d}", parent=parent,
                at=NOW + timedelta(seconds=1),
            )
            for index, parent in enumerate(parents)
            for child in range(fanout)
        ]
        _seed(persistence, children)
        service = BoundaryService(persistence)
        late = iter(parents)

        published = []
        benchmark.pedantic(
            lambda: published.append(service.publish(next(late))),
            rounds=ROUNDS, iterations=1,
        )
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        assert published
        assert {d.status for d in published} == {DeliveryStatus.PENDING}
        assert len(_deliveries(persistence)) == ROUNDS * fanout + len(published)
        # No descendant is accepted before its predecessor: only the published parents
        # are claimable, and nothing else is.
        published_ids = {d.message_id for d in published}
        for _ in published:
            lease = service.claim_next(owner_id="worker", now=NOW, lease_duration=LEASE)
            assert lease.message_id in published_ids
        assert service.claim_next(owner_id="worker", now=NOW, lease_duration=LEASE) is None
    _record(benchmark, adapter, waiting_children=fanout, durable_children=ROUNDS * fanout)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("length", CYCLES, ids=lambda size: f"{size}-cycle")
def test_cycle_rejection(benchmark, tmp_path, adapter, length):
    with _store(adapter, tmp_path) as persistence:
        closing = _message("closing", at=NOW + timedelta(seconds=length))
        chain = [_message("node-000000", cause=closing.message_id)]
        for index in range(1, length - 1):
            chain.append(_message(
                f"node-{index:06d}", parent=chain[-1], at=NOW + timedelta(seconds=index),
            ))
        _seed(persistence, chain)
        service = BoundaryService(persistence)
        cyclic = replace(closing, causation_id=chain[-1].message_id, causation_kind="boundary")

        def publish_cycle():
            try:
                service.publish(cyclic)
            except ValueError as error:
                return str(error)
            return None

        error = benchmark.pedantic(publish_cycle, rounds=ROUNDS, iterations=1)
        assert error == "boundary causal cycle detected"
        assert len(_deliveries(persistence)) == length - 1
    _record(benchmark, adapter, cycle_length=length, rejections=ROUNDS)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-messages")
def test_causal_audit(benchmark, tmp_path, adapter, shape, size):
    with _store(adapter, tmp_path) as persistence:
        messages, depths = _graph(shape, size)
        _seed(persistence, messages)

        report = benchmark.pedantic(
            audit_causal_history, args=(persistence,), rounds=ROUNDS, iterations=1,
        )
        assert report.message_count == size
        assert len(report.typed_edges) == size - 1
        assert report.applied_effects == report.pending_effects == 0
    _record(benchmark, adapter, graph_shape=shape, messages=size, max_depth=max(depths))
