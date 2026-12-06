"""Boundary delivery protocol: publish, contract, claim, consume, reclaim (#727, #610 P1).

Every case seeds an independent backlog of ``backlog`` pending deliveries first,
writing the durable messages and deliveries directly with the identities
``BoundaryService.publish`` derives (``BoundaryDelivery.pending``). Seeding is
outside the timed region. Backlog messages have no cause, so the seeded state is
the state ``publish`` would have written.

Timed regions (one protocol call per round, ``pedantic(iterations=1)``):

- ``publish-new``: one ``publish`` of a new independent message. ``publish`` scans
  every durable delivery for descendants of the new message.
- ``publish-replay``: an idempotent ``publish`` of a message already durable.
- ``contract-resolution``: ``BoundaryConsumerRegistry.resolve`` with ``contracts``
  registered contracts, on the exact producer key or the destination-only
  fallback (which first scans for a producer-qualified registration).
- ``claim``: one ``claim_next`` with no selector, a destination selector or a
  correlation selector, over a backlog spread across 4 destinations and,
  independently, 4 correlations. Each round leases the next delivery in the protocol order
  (``produced_at``, ``delivery_id``), which is asserted.
- ``consume``: one ``consume`` (ACK) of a delivery claimed in the untimed setup.
- ``reclaim``: one ``claim_next`` by a second worker after the first worker's lease
  expired. The setup claims with the first worker; the reclaim must fence it out
  (epoch 2), and its retry is counted as an attempt, never as a new message.
- ``drain``: the whole lifecycle of ``deliveries`` messages on a fresh store
  (publish, then workers claim and consume until nothing is claimable), per
  worker/destination/correlation profile. Operational counts go to
  ``benchmark.extra_info`` and are asserted.

Every case records the adapter and its cardinalities in ``extra_info``; the JSON
report also carries the commit SHA (``commit_info``) and the runtime and machine
(``machine_info``). Causal blocking and the causal graph are measured in
``test_boundary_causal_graph.py``.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from sose.composition.boundary import (
    BoundaryConsumerRegistry,
    BoundaryMessage,
    BoundaryService,
    DeliveryStatus,
    StaleBoundaryClaimError,
)
from sose.composition.model import BoundaryDelivery
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
BACKLOG = [10, 100] if QUICK else [100, 1_000]
CONTRACTS = [10, 100] if QUICK else [10, 100, 1_000]
DELIVERIES = 24 if QUICK else 96
ROUNDS = 3 if QUICK else 5
NOW = datetime(2026, 12, 1, 8, tzinfo=UTC)
LEASE = timedelta(hours=1)
CONTRACT = "benchmark.boundary"
SOURCE = "source"
FANOUT = 4  # destinations and correlations of a claim backlog

ADAPTERS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite-incremental", id="sqlite-incremental"),
]

# name: (workers, destinations, correlations, worker selector)
PROFILES = {
    "one-worker": (1, 1, 1, None),
    "shared-destination": (4, 1, 1, None),
    "worker-per-destination": (4, 4, 1, "destination"),
    "worker-per-correlation": (4, 1, 4, "correlation"),
}


@contextmanager
def _store(adapter, tmp_path):
    persistence = (
        MemoryPersistence() if adapter == "memory"
        else SQLiteIncrementalPersistence(tmp_path / "boundary.sqlite3")
    )
    try:
        yield persistence
    finally:
        close = getattr(persistence, "close", None)
        if callable(close):
            close()


def _message(index, *, prefix="backlog", destinations=1, correlations=1):
    return BoundaryMessage.create(
        contract_name=CONTRACT, contract_version=1,
        source_domain=SOURCE, source_identity=f"{prefix}-{index:06d}",
        destination_domain=f"destination-{index % destinations}",
        occurrence_key="1",
        correlation_id=f"correlation-{(index // destinations) % correlations}",
        causation_id=None, produced_at=NOW + timedelta(seconds=index // 2),
        payload={"index": index},
    )


def _seed(persistence, messages) -> None:
    with persistence.transaction() as uow:
        for message in messages:
            uow.save_boundary_message(message)
            uow.save_boundary_delivery(BoundaryDelivery.pending(message))


def _backlog(persistence, size, **spread):
    messages = [_message(index, **spread) for index in range(size)]
    _seed(persistence, messages)
    return messages


def _registry(destinations=FANOUT) -> BoundaryConsumerRegistry:
    registry = BoundaryConsumerRegistry()
    for index in range(destinations):
        registry.register(
            source_domain=SOURCE, destination_domain=f"destination-{index}",
            contract_name=CONTRACT, contract_version=1,
            handler=lambda message, uow: f"effect-{message.message_id}",
        )
    return registry


def _protocol_order(messages):
    ordered = sorted(
        messages, key=lambda m: (m.produced_at, BoundaryDelivery.pending(m).delivery_id),
    )
    return [message.message_id for message in ordered]


def _deliveries(persistence):
    with persistence.transaction() as uow:
        return uow.boundary_deliveries()


def _record(benchmark, adapter, **cardinalities) -> None:
    benchmark.extra_info["persistence_adapter"] = adapter
    benchmark.extra_info.update(cardinalities)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_publish_new_message(benchmark, tmp_path, adapter, backlog):
    with _store(adapter, tmp_path) as persistence:
        _backlog(persistence, backlog)
        service = BoundaryService(persistence)
        fresh = iter(_message(index, prefix="fresh") for index in range(ROUNDS))
        published = []

        def publish_next():
            published.append(service.publish(next(fresh)))

        benchmark.pedantic(publish_next, rounds=ROUNDS, iterations=1)
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        assert published
        assert {d.status for d in published} == {DeliveryStatus.PENDING}
        assert len(_deliveries(persistence)) == backlog + len(published)
    _record(benchmark, adapter, backlog_deliveries=backlog, published=len(published))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_publish_idempotent_replay(benchmark, tmp_path, adapter, backlog):
    with _store(adapter, tmp_path) as persistence:
        messages = _backlog(persistence, backlog)
        service = BoundaryService(persistence)
        replayed = messages[-1]
        expected = BoundaryDelivery.pending(replayed)

        delivery = benchmark.pedantic(
            service.publish, args=(replayed,), rounds=ROUNDS, iterations=1,
        )
        assert delivery == expected
        assert len(_deliveries(persistence)) == backlog
    _record(benchmark, adapter, backlog_deliveries=backlog, replays=ROUNDS)


@pytest.mark.parametrize("path", ["exact", "destination-fallback"])
@pytest.mark.parametrize("contracts", CONTRACTS, ids=lambda size: f"{size}-contracts")
def test_contract_resolution(benchmark, contracts, path):
    registry = BoundaryConsumerRegistry()
    for index in range(contracts):
        registry.register(
            source_domain=None if path == "destination-fallback" else SOURCE,
            destination_domain="destination-0", contract_name=f"contract-{index}",
            contract_version=1, handler=lambda message, uow, i=index: f"effect-{i}",
        )
    message = BoundaryMessage.create(
        contract_name=f"contract-{contracts - 1}", contract_version=1,
        source_domain=SOURCE, source_identity="resolve", destination_domain="destination-0",
        occurrence_key="1", correlation_id="correlation-0", causation_id=None,
        produced_at=NOW, payload={},
    )

    handler = benchmark.pedantic(registry.resolve, args=(message,), rounds=ROUNDS, iterations=1)
    assert handler(message, None) == f"effect-{contracts - 1}"
    _record(benchmark, "none", registered_contracts=contracts, resolution=path)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("selector", ["global", "destination", "correlation"])
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_claim_next(benchmark, tmp_path, adapter, selector, backlog):
    with _store(adapter, tmp_path) as persistence:
        messages = _backlog(persistence, backlog, destinations=FANOUT, correlations=FANOUT)
        service = BoundaryService(persistence)
        selection = {
            "global": {},
            "destination": {"destination_domain": "destination-0"},
            "correlation": {"correlation_id": "correlation-0"},
        }[selector]
        eligible = [
            m for m in messages
            if m.destination_domain == selection.get("destination_domain", m.destination_domain)
            and m.correlation_id == selection.get("correlation_id", m.correlation_id)
        ]
        owners = count()

        def claim():
            return service.claim_next(
                owner_id=f"worker-{next(owners)}", now=NOW, lease_duration=LEASE, **selection,
            )

        leases = []
        benchmark.pedantic(lambda: leases.append(claim()), rounds=ROUNDS, iterations=1)
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        assert leases
        assert [lease.message_id for lease in leases] == (
            _protocol_order(eligible)[:len(leases)]
        )
        assert all(lease.epoch == 1 for lease in leases)
    _record(
        benchmark, adapter, backlog_deliveries=backlog, eligible_deliveries=len(eligible),
        destinations=FANOUT, correlations=FANOUT, selector=selector, claims=len(leases),
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_consume_ack(benchmark, tmp_path, adapter, backlog):
    with _store(adapter, tmp_path) as persistence:
        messages = _backlog(persistence, backlog)
        service = BoundaryService(persistence)
        registry = _registry(1)

        def claim():
            lease = service.claim_next(owner_id="worker", now=NOW, lease_duration=LEASE)
            return (), {"lease": lease, "registry": registry, "now": NOW}

        consumed = []
        benchmark.pedantic(
            lambda **kwargs: consumed.append(service.consume(**kwargs)),
            setup=claim, rounds=ROUNDS, iterations=1,
        )
        # `--benchmark-disable` runs the setup and target once; assert on the calls that ran.
        assert consumed
        assert [c.message_id for c in consumed] == _protocol_order(messages)[:len(consumed)]
        assert [c.consumer_effect_id for c in consumed] == [
            f"effect-{c.message_id}" for c in consumed
        ]
        statuses = [d.status for d in _deliveries(persistence)]
        assert statuses.count(DeliveryStatus.CONSUMED) == len(consumed)
        # ACK is idempotent: a replay returns the durable receipt.
        lease = service.claim_next(owner_id="replay", now=NOW, lease_duration=LEASE)
        first = service.consume(lease=lease, registry=registry, now=NOW)
        assert service.consume(lease=lease, registry=registry, now=NOW) == first
    _record(benchmark, adapter, backlog_deliveries=backlog, acks=len(consumed))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_reclaim_expired_lease(benchmark, tmp_path, adapter, backlog):
    with _store(adapter, tmp_path) as persistence:
        messages = _backlog(persistence, backlog)
        service = BoundaryService(persistence)
        registry = _registry(1)
        rounds = count()
        expired, reclaimed = [], []

        def expire_first_claim():
            # Untimed: ACK the previous reclaim, then lease the next delivery with a
            # first worker and let that lease expire.
            if reclaimed:
                previous = reclaimed[-1]
                service.consume(
                    lease=previous, registry=registry, now=previous.lease_expires_at - LEASE,
                )
            started = NOW + next(rounds) * 10 * LEASE
            expired.append(service.claim_next(
                owner_id="first-worker", now=started, lease_duration=LEASE,
            ))
            return (), {"now": started + 2 * LEASE}

        def reclaim(now):
            reclaimed.append(service.claim_next(
                owner_id="second-worker", now=now, lease_duration=LEASE,
            ))

        benchmark.pedantic(reclaim, setup=expire_first_claim, rounds=ROUNDS, iterations=1)
        # `--benchmark-disable` runs the setup and target once; assert on the calls that ran.
        assert reclaimed
        assert [lease.message_id for lease in reclaimed] == (
            _protocol_order(messages)[:len(reclaimed)]
        )
        assert [lease.delivery_id for lease in reclaimed] == [
            lease.delivery_id for lease in expired
        ]
        assert all(lease.epoch == 2 for lease in reclaimed)
        with pytest.raises(StaleBoundaryClaimError, match="stale boundary claim"):
            service.consume(
                lease=expired[-1], registry=registry,
                now=reclaimed[-1].lease_expires_at - LEASE,
            )
        deliveries = _deliveries(persistence)
        # Retries are attempts on the same delivery, never new messages.
        assert len(deliveries) == backlog
        assert sum(d.attempts for d in deliveries) == 2 * len(reclaimed)
    _record(benchmark, adapter, backlog_deliveries=backlog, reclaims=len(reclaimed))


class _CountingStore:
    """Delegate everything; count the durable transactions the protocol opens."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.transactions = 0

    def transaction(self, *args, **kwargs):
        self.transactions += 1
        return self._inner.transaction(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _drain(workers, destinations, correlations, selector, deliveries) -> dict:
    inner = MemoryPersistence()
    store = _CountingStore(inner)
    service = BoundaryService(store)
    registry = _registry(destinations)
    messages = [
        _message(index, destinations=destinations, correlations=correlations)
        for index in range(deliveries)
    ]
    for message in messages:
        service.publish(message)
    selectors = [_selection(selector, worker) for worker in range(workers)]
    consumed, misses, idle = [], 0, 0
    while idle < workers:
        idle = 0
        for worker, selection in enumerate(selectors):
            lease = service.claim_next(
                owner_id=f"worker-{worker}", now=NOW, lease_duration=LEASE, **selection,
            )
            if lease is None:
                misses += 1
                idle += 1
                continue
            consumed.append(service.consume(lease=lease, registry=registry, now=NOW).message_id)
    return {
        "consumed": consumed,
        "messages": messages,
        "store": inner,
        "claim_misses": misses,
        "transactions_per_delivery": round(store.transactions / deliveries, 2),
    }


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_drain_workload(benchmark, profile):
    """Memory only: protocol and service cost per worker/destination/correlation shape."""
    workers, destinations, correlations, selector = PROFILES[profile]
    outcome = benchmark.pedantic(
        _drain, args=(workers, destinations, correlations, selector, DELIVERIES),
        rounds=ROUNDS, iterations=1,
    )
    consumed, messages = outcome["consumed"], outcome["messages"]
    assert sorted(consumed) == sorted(m.message_id for m in messages)
    deliveries = _deliveries(outcome["store"])
    assert all(d.status is DeliveryStatus.CONSUMED for d in deliveries)
    # No retries: every delivery was leased exactly once.
    assert [d.attempts for d in deliveries] == [1] * DELIVERIES
    # Each worker's partition is consumed in the protocol order.
    by_id = {m.message_id: m for m in messages}
    for worker in range(workers):
        mine = [by_id[i] for i in consumed if _owned(by_id[i], worker, selector)]
        assert [m.message_id for m in mine] == _protocol_order(mine)
    # publish, then claim + consume per delivery; one empty claim per worker to stop.
    assert outcome["transactions_per_delivery"] == round(
        (3 * DELIVERIES + outcome["claim_misses"]) / DELIVERIES, 2,
    )
    benchmark.extra_info.update(
        persistence_adapter="memory", deliveries=DELIVERIES, workers=workers,
        destinations=destinations, correlations=correlations,
        claim_misses=outcome["claim_misses"],
        transactions_per_delivery=outcome["transactions_per_delivery"],
    )


def _selection(selector, worker) -> dict:
    if selector == "destination":
        return {"destination_domain": f"destination-{worker}"}
    if selector == "correlation":
        return {"correlation_id": f"correlation-{worker}"}
    return {}


def _owned(message, worker, selector) -> bool:
    selection = _selection(selector, worker)
    return (
        message.destination_domain == selection.get("destination_domain", message.destination_domain)
        and message.correlation_id == selection.get("correlation_id", message.correlation_id)
    )
