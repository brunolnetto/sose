"""#716: crash and restart at every transactional boundary of the organization
boundary protocol (publish -> claim -> handler effect -> ACK), and racing workers.

The failure matrix is documented in
``docs/architecture/organization-boundary-delivery-guarantees.md``. Each crash is
followed by a restart on a fresh handle of the same durable store. The oracle is the
durable effect counter written by the handler: the handler may run more than once
(at-least-once execution), the logical effect is applied exactly once.

Memory, SQLite, SQLite incremental and (with ``SOSE_TEST_POSTGRES_DSN``)
PostgreSQL; the process-kill and race tests need a store shared across processes or
connections, so they run on the three durable adapters only.
"""
from __future__ import annotations

import threading
from collections import Counter
from datetime import timedelta
from multiprocessing import get_context
from uuid import uuid4

import pytest

from sose.composition.boundary import DeliveryStatus, StaleBoundaryClaimError
from sose.composition.model import BoundaryDelivery
from tests.integration.sose.composition.test_organization_boundary_conformance import (
    ADAPTERS,
    claim,
    durable,
    opener,  # noqa: F401 - fixture requested by name
    org,
)
from tests.support import organization_boundary_faults as fx
from tests.support.faults import InjectedCrash

# ``opener`` is an imported fixture requested by name.
# ruff: noqa: F811
S = timedelta(seconds=1)
DURABLE_ADAPTERS = [adapter for adapter in ADAPTERS if adapter != "memory"]
# What is already durable just before the crash in each window.
PRECONDITION = {"publish": (), "claim": ("publish",),
                "effect": ("publish", "claim"), "ack": ("publish", "claim")}


def _prepare(store, window):
    fx.seed(store)
    service = org(store)
    for step in PRECONDITION[window]:
        fx.run_window(service, step, fx.request())


def _finish_from(service, window):
    """Complete the protocol after a restart, from the state before ``window``."""
    message = fx.request()
    if window == "publish":
        service.publish(message)
    if window in {"publish", "claim"}:
        assert fx.run_window(service, "claim", message) == fx.lease_for(message)
    # The lease granted before the crash is still current: its holder retries.
    return fx.run_window(service, "ack", message)


def _assert_applied_once(store, receipt, *, attempts=1):
    message = fx.request()
    delivery = org(store).delivery(BoundaryDelivery.pending(message).delivery_id)
    assert (delivery.status, delivery.attempts, delivery.claim_epoch) == (
        DeliveryStatus.CONSUMED, attempts, attempts,
    )
    assert receipt.message_id == message.message_id
    assert fx.applications(store, message) == 1
    with store.transaction() as uow:
        assert uow.boundary_messages() == (message,)
        assert uow.boundary_consumptions() == (receipt,)


@pytest.mark.parametrize("window", sorted(fx.WINDOWS))
def test_a_crash_inside_each_transaction_rolls_back_and_recovers_once(opener, window):
    store = opener()
    _prepare(store, window)
    before = durable(store)
    calls = Counter()
    crashing = fx.CrashingPersistence(store, window)
    with pytest.raises(InjectedCrash, match=window):
        fx.run_window(org(crashing, calls), window, fx.request())
    assert durable(store) == before
    # The handler ran (effect window: before its consumption record; ack window:
    # before the delivery's CONSUMED status), but its effect rolled back with it.
    assert calls[fx.request().message_id] == (1 if window in {"effect", "ack"} else 0)

    restarted = opener()
    receipt = _finish_from(org(restarted, calls), window)
    _assert_applied_once(restarted, receipt)
    assert calls[fx.request().message_id] == (2 if window in {"effect", "ack"} else 1)


@pytest.mark.parametrize("adapter", DURABLE_ADAPTERS)
@pytest.mark.parametrize("window", sorted(fx.WINDOWS))
def test_a_worker_killed_inside_each_transaction_loses_and_duplicates_nothing(
    adapter, window, tmp_path,
):
    location = (
        f"p716k_{uuid4().hex[:12]}"
        if adapter == "postgres" else str(tmp_path / "killed.db")
    )
    store = fx.open_store(adapter, location)
    try:
        _prepare(store, window)
        before = durable(store)
        worker = get_context("spawn").Process(
            target=fx.crash_worker, args=(adapter, location, window),
        )
        worker.start()
        worker.join(timeout=120)
        if worker.is_alive():
            worker.kill()
            worker.join()
            pytest.fail("boundary worker hung")
        assert worker.exitcode == fx.CRASH_EXIT
    finally:
        store.close()

    restarted = fx.open_store(adapter, location)
    try:
        assert durable(restarted) == before
        _assert_applied_once(restarted, _finish_from(org(restarted), window))
    finally:
        restarted.close()


def test_a_worker_dead_after_its_claim_commit_is_fenced_once_its_lease_expires(opener):
    store = opener()
    _prepare(store, "effect")  # published and claimed by fx.WORKER, then it dies
    dead = fx.lease_for(fx.request())

    service = org(opener())
    message = fx.request()
    assert claim(service, message, at=dead.lease_expires_at - S, owner_id="worker:2") is None
    takeover = claim(service, message, at=dead.lease_expires_at, owner_id="worker:2")
    assert takeover.epoch == dead.epoch + 1
    with pytest.raises(StaleBoundaryClaimError, match="stale"):
        service.consume(lease=dead, now=dead.lease_expires_at + S)
    receipt = service.consume(lease=takeover, now=dead.lease_expires_at + S)
    _assert_applied_once(store, receipt, attempts=2)


def test_an_ack_lost_after_its_commit_is_redeemed_without_reapplying(opener):
    """The worker died after commit, before it saw the receipt."""
    store = opener()
    _prepare(store, "effect")
    committed = fx.run_window(org(store), "ack", fx.request())

    calls = Counter()
    service = org(opener(), calls)
    lease = fx.lease_for(fx.request())
    assert service.consume(lease=lease, now=fx.T0 + 2 * S) == committed
    assert claim(service, fx.request(), at=fx.T0 + 60 * S, owner_id="worker:2") is None
    assert service.publish(fx.request()).status is DeliveryStatus.CONSUMED
    assert calls == Counter()
    _assert_applied_once(store, committed)


def _race(count, action):
    barrier = threading.Barrier(count)
    results, errors = [None] * count, []

    def run(index):
        try:
            barrier.wait(timeout=30)
            results[index] = action(index)
        except Exception as exc:  # surfaced below; a thread cannot fail the test
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert errors == []
    return results


@pytest.mark.parametrize("adapter", DURABLE_ADAPTERS)
def test_racing_workers_win_one_lease_and_apply_one_effect(adapter, tmp_path):
    location = (
        f"p716r_{uuid4().hex[:12]}"
        if adapter == "postgres" else str(tmp_path / "race.db")
    )
    handles = [fx.open_store(adapter, location) for _ in range(4)]
    try:
        fx.seed(handles[0])
        message = fx.request()
        org(handles[0]).publish(message)
        services = [org(handle) for handle in handles]

        leases = _race(4, lambda i: claim(services[i], message, at=fx.T0,
                                          owner_id=f"worker:{i}"))
        granted = [lease for lease in leases if lease is not None]
        assert len(granted) == 1 and granted[0].epoch == 1

        receipts = _race(4, lambda i: services[i].consume(lease=granted[0],
                                                          now=fx.T0 + S))
        assert len(set(receipts)) == 1
        _assert_applied_once(handles[0], receipts[0])
    finally:
        for handle in handles:
            handle.close()

