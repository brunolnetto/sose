"""#845: a restart at each point of the preemption handshake recovers on SimPy.

An urgent demand displaces a holder through a two-callback handshake: the
holder's ``on_preempted`` and the urgent request's ``on_acquired``. The durable
commit (successor reservation plus ``ResourcePreemptionResult``) happens only
once both callbacks arrived. A crash can hit:

- ``demand``: after the urgent demand is persisted, before either callback;
- ``first``: after the first callback (the holder's preemption), before the commit;
- ``second``: after the second callback committed the preemption.

Each restart rebuilds a fresh SimPy backend and manager from the reopened store.
On replay the restored holder and the urgent demand are granted and preempted in
one SimPy step, which used to crash with an unhandled ``Interrupt``. The
recovered durable state must equal an uninterrupted run: one preemption result
(none lost, none duplicated), the urgent request holding, the holder displaced
and a non-preempting waiter still waiting. Releasing the urgent reservation then
grants the waiter in both runs.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from sose.backends.simpy import SimPyBackend
from sose.core.preemption import DurablePreemptiveResourceManager
from sose.core.runtime import PreemptiveResourceDefinition
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence

T0 = datetime(2026, 1, 1, 8, tzinfo=UTC)
CREW = "crew"

DSN = os.environ.get("SOSE_TEST_POSTGRES_DSN")
KINDS = ["memory", "sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not DSN, reason="SOSE_TEST_POSTGRES_DSN required"))]
CRASH_POINTS = ["demand", "first", "second"]


class _Crash(Exception):
    """The process dies; the backend and the manager's memory are lost."""


class _Durable:
    """The store under test; ``reopen`` drops the connection and opens anew."""

    def __init__(self, kind, tmp_path):
        self.kind = kind
        self.path = tmp_path / "preemption.db"
        self.namespace = "preempt_restart_" + uuid4().hex[:12]
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.store = self._open()

    def _open(self):
        if self.kind == "postgres":
            from sose.persistence.postgres import PostgresPersistence

            return PostgresPersistence(DSN, namespace=self.namespace)
        if self.kind == "sqlite":
            return SQLitePersistence(self.path)
        return MemoryPersistence()

    def reopen(self):
        if self.kind != "memory":
            self.close()
            self.store = self._open()
        return self.store

    def close(self):
        close = getattr(self.store, "close", None)
        if callable(close):
            close()


@contextmanager
def _durable(kind, tmp_path):
    durable = _Durable(kind, tmp_path)
    try:
        yield durable
    finally:
        durable.close()


class _CrashingManager(DurablePreemptiveResourceManager):
    """Dies right after the chosen handshake callback has run.

    SimPy defers a failed process until its event is processed, so the dead
    manager also refuses every later callback: nothing after the crash point
    can reach the store.
    """

    def __init__(self, persistence, crash_point):
        super().__init__(persistence)
        self.crash_point = crash_point
        self.dead = False

    def _crash_if(self, point):
        if self.crash_point == point:
            self.dead = True
            raise _Crash(f"after the {point} handshake callback")

    def _record_preempted(self, event):
        if self.dead:
            raise _Crash("callback after the crash")
        super()._record_preempted(event)
        self._crash_if("first")

    def _record_acquired(self, *, request_id, lease):
        if self.dead:
            raise _Crash("callback after the crash")
        super()._record_acquired(request_id=request_id, lease=lease)
        if request_id == "urgent":
            self._crash_if("second")


def _open_runtime(store, manager_factory=DurablePreemptiveResourceManager):
    backend = SimPyBackend(origin=T0)
    manager = manager_factory(store)
    manager.rebuild_backend(backend)
    return manager, backend


def _seed(store):
    """Holder granted, then a non-preempting waiter queued behind it."""
    DurablePreemptiveResourceManager(store).define(
        PreemptiveResourceDefinition(CREW, capacity=1)
    )
    manager, backend = _open_runtime(store)
    manager.ensure_requested(backend, resource_name=CREW, request_id="holder",
                             requested_at=T0, priority=100, preempt=False)
    manager.ensure_requested(backend, resource_name=CREW, request_id="waiter",
                             requested_at=T0, priority=50, preempt=False)
    assert [r.request_id for r in store.preemptive_resource_reservations()] == ["holder"]
    assert [d.request_id for d in store.preemptive_resource_demands()] == ["waiter"]


def _urgent(manager, backend):
    manager.request(backend, resource_name=CREW, request_id="urgent",
                    requested_at=T0, priority=0, preempt=True)


def _state(store):
    return (
        store.preemptive_resource_reservations(),
        store.preemptive_resource_demands(),
        store.preemptive_resource_release_intents(),
        store.resource_preemption_results(),
    )


def _release_urgent_and_grant_waiter(store, manager, backend):
    urgent = manager.reservation_for("urgent")
    assert urgent is not None
    assert manager.release(backend, urgent.reservation_id) is True
    backend.run_until(backend.now)
    return _state(store)


def _uninterrupted(durable):
    store = durable.store
    _seed(store)
    manager, backend = _open_runtime(store)
    backend.run_until(backend.now)
    _urgent(manager, backend)
    backend.run_until(backend.now)
    after_preemption = _state(store)
    return after_preemption, _release_urgent_and_grant_waiter(store, manager, backend)


def _restarted(durable, crash_point):
    store = durable.store
    _seed(store)
    manager, backend = _open_runtime(
        store, lambda s: _CrashingManager(s, crash_point)
    )
    backend.run_until(backend.now)
    _urgent(manager, backend)
    # At "demand" the process dies here: the demand is durable, no callback ran.
    if crash_point != "demand":
        with pytest.raises(_Crash):
            backend.run_until(backend.now)
    crashed = _state(store)

    store = durable.reopen()
    manager, backend = _open_runtime(store)
    backend.run_until(backend.now)
    after_preemption = _state(store)
    snapshot = backend.preemptive_resource_snapshot(CREW)
    assert (snapshot.in_use, snapshot.queued) == (1, 1)
    return crashed, after_preemption, _release_urgent_and_grant_waiter(store, manager, backend)


@pytest.mark.parametrize("crash_point", CRASH_POINTS)
@pytest.mark.parametrize("kind", KINDS)
def test_restart_mid_preemption_handshake_matches_uninterrupted_run(
    kind, crash_point, tmp_path
):
    with _durable(kind, tmp_path / "continuous") as durable:
        expected_preempted, expected_released = _uninterrupted(durable)
    with _durable(kind, tmp_path / crash_point) as durable:
        crashed, recovered, released = _restarted(durable, crash_point)

    reservations, demands, intents, results = expected_preempted
    assert [r.request_id for r in reservations] == ["urgent"]
    assert [d.request_id for d in demands] == ["waiter"]
    assert intents == ()
    assert len(results) == 1
    assert (results[0].displaced_request_id, results[0].preempting_request_id) == (
        "holder",
        "urgent",
    )

    # The crash left the last committed truth: before the commit nothing moved,
    # after it the preemption is already durable.
    crashed_reservations, crashed_demands, _, crashed_results = crashed
    if crash_point == "second":
        assert crashed == expected_preempted
    else:
        assert [r.request_id for r in crashed_reservations] == ["holder"]
        assert [d.request_id for d in crashed_demands] == ["urgent", "waiter"]
        assert crashed_results == ()

    # No lost and no duplicated preemption result; holder and waiter as uninterrupted.
    assert recovered == expected_preempted
    assert released == expected_released
    released_reservations, released_demands, _, released_results = released
    assert [r.request_id for r in released_reservations] == ["waiter"]
    assert released_demands == ()
    assert released_results == results
