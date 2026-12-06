"""PC6 recovery backlog scans: ``_pending_effects()`` and per-organization filtering (#728).

The bounded recovery pass (``recovery_pass._work_loop``) re-reads the accepted
backlog before every action it takes: ``runner._pending_effects(store)`` returns
every consumed boundary delivery whose recoverable Command is still pending, and
``_owned_pending`` then keeps the runner's own correlation. These benchmarks
time those two reads in isolation.

Workload: a backlog of consumed ``accounting.entry_requested`` deliveries, each
with its consumption receipt. Every fourth delivery is in one of four states,
by index: two still pending a recoverable journal Command, one already
certified (Command gone) and one whose Command belongs to an unrelated domain
effect. Deliveries are written newest first so the scan has to sort them.

Timed region: the scan alone. Seeding, reopening and the semantic checks run
outside it. Results are asserted for count, ``(produced_at, message_id)`` order
and idempotence (two reads are equal, the store is unchanged).
"""
from __future__ import annotations

import os

import pytest
from _composition_recovery_workloads import NEUTRAL_POLICY, NOW, close, seed_backlog

from sose.composition.boundary import BoundaryService
from sose.composition.recovery import TradingCustomerRecoveryRunner
from sose.composition.recovery_boundary import pending_effects
from sose.composition.recovery_pass import _owned_pending, _Pass
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
SIZES = [10, 100] if QUICK else [10, 100, 1_000]
FOREIGN = [0, 4] if QUICK else [0, 4, 16]
OWNED_BACKLOG = 8 if QUICK else 32
ROUNDS = 3 if QUICK else 7
OWNED = "corr-000"

ADAPTERS = (
    pytest.param(None, id="memory"),
    pytest.param(".sqlite3", id="sqlite-incremental"),
)


def _open(tmp_path, suffix, name="backlog"):
    if suffix is None:
        return MemoryPersistence()
    return SQLiteIncrementalPersistence(tmp_path / f"{name}{suffix}")


def _delivery_count(persistence) -> int:
    with persistence.transaction() as uow:
        return len(uow.boundary_deliveries())


def _record(benchmark, *, adapter, **cardinalities):
    benchmark.extra_info.update({
        "benchmark_mode": MODE, "persistence_adapter": adapter, **cardinalities,
    })


def _assert_scan_order(found):
    keys = [(message.produced_at, message.message_id) for message, _ in found]
    assert keys == sorted(keys)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size}-deliveries")
def test_pending_effect_scan_by_backlog(benchmark, tmp_path, suffix, size):
    """Time one ``_pending_effects()`` read over ``size`` consumed deliveries."""
    persistence = _open(tmp_path, suffix)
    try:
        expected = sum(item.pending for item in
                       seed_backlog(persistence, correlation=OWNED, size=size))
        found = benchmark.pedantic(
            pending_effects, args=(persistence,), rounds=ROUNDS, iterations=1,
        )
        assert len(found) == expected
        _assert_scan_order(found)
        assert pending_effects(persistence) == found
        assert _delivery_count(persistence) == size
        _record(
            benchmark, adapter="memory" if suffix is None else "sqlite-incremental",
            consumed_deliveries=size, pending_effects=expected,
            timed_region="recovery_boundary.pending_effects(store)",
        )
    finally:
        close(persistence)


def _owned_scan_pass(persistence, correlations):
    """A ``_Pass`` for the runner owning ``OWNED``, as ``run_bounded_pass`` builds it.

    Only the fields ``_owned_pending`` reads are real; the boundary service is
    unused by the scan and the resource-intent coordinator (PostgreSQL-only) is
    never constructed.
    """
    organizations = {correlation: f"org-{correlation}" for correlation in correlations}
    runner = TradingCustomerRecoveryRunner(
        persistence=persistence, owner_id="benchmark-worker",
        job_id="benchmark-composition-backlog", correlation_id=OWNED,
        resource_policies=NEUTRAL_POLICY, resource_organizations=organizations,
        organization_owners=organizations,
    )
    return _Pass(runner, persistence, BoundaryService(persistence), None, NOW, NOW)


@pytest.mark.parametrize("foreign", FOREIGN, ids=lambda count: f"{count}-foreign-orgs")
def test_owned_pending_scan_with_foreign_organizations(benchmark, tmp_path, foreign):
    """One organization's pending work while ``foreign`` others share the store.

    The owned backlog is fixed; each foreign organization adds a backlog of the
    same size under its own correlation. The owned result must be identical to
    the one from a store holding the owned organization alone: foreign backlog
    may cost scan time but must never change what the owner recovers.
    """
    alone = SQLiteIncrementalPersistence(tmp_path / "alone.sqlite3")
    shared = SQLiteIncrementalPersistence(tmp_path / "shared.sqlite3")
    try:
        correlations = [OWNED] + [f"corr-{index + 1:03d}" for index in range(foreign)]
        expected_owned = sum(item.pending for item in
                             seed_backlog(alone, correlation=OWNED, size=OWNED_BACKLOG))
        for correlation in correlations:
            seed_backlog(shared, correlation=correlation, size=OWNED_BACKLOG)
        reference = _owned_pending(_owned_scan_pass(alone, [OWNED]))
        tick = _owned_scan_pass(shared, correlations)

        found = benchmark.pedantic(_owned_pending, args=(tick,), rounds=ROUNDS, iterations=1)
        assert found == reference
        assert len(found) == expected_owned
        assert {message.correlation_id for message, _ in found} == {OWNED}
        _assert_scan_order(found)
        assert len(pending_effects(shared)) == expected_owned * len(correlations)
        _record(
            benchmark, adapter="sqlite-incremental", organizations=len(correlations),
            foreign_organizations=foreign, owned_backlog=OWNED_BACKLOG,
            consumed_deliveries=OWNED_BACKLOG * len(correlations),
            owned_pending_effects=expected_owned,
            timed_region="recovery_pass._owned_pending(tick)",
        )
    finally:
        close(alone)
        close(shared)
