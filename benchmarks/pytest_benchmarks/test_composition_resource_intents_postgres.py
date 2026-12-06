"""PC6 resource-intent admission on PostgreSQL (#728, PR 2), opt-in.

``IntentResourceCoordinator`` admits an accepted domain intent against the
authoritative temporal ledger before the recovery pass executes it, defers it
durably when its pool is busy, releases it on completion and reconciles an
effect certified by a worker that died before the release. It is
PostgreSQL-only, so these benchmarks run only when
``SOSE_BENCHMARK_POSTGRES_DSN`` names a database in a controlled environment;
their numbers include the round trips to it and stay out of the local adapter
comparisons. Each test works in its own table namespaces, created outside the
timing and dropped afterwards.

The coordinator is built as the recovery runner builds it: fenced by the
job-scoped writer lease of the organization's recovery job. Effect identities
and causation come from the local recovery workload
(``_composition_recovery_workloads.accepted``), and the mapped intent is the
pending journal Command, on one ``journal_clerk`` of capacity one per
organization.

- One admission and completion as the organization's completed history grows.
- Admission of an intent whose pool another organization holds: the first
  deferral, and a retry before the durable ``ready_at``.
- ``reconcile_certified`` releasing one certified effect while other
  organizations' links share the namespace.
"""
from __future__ import annotations

import os
from datetime import timedelta
from functools import cache
from uuid import uuid4

import pytest

DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")
if not DSN:
    pytest.skip("opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL",
                allow_module_level=True)

import psycopg
from _composition_recovery_workloads import NOW, PENDING_INTENT, accepted
from psycopg import sql

from sose.composition.effects import BusinessEffectApplied
from sose.composition.resource_intents import IntentResourceCoordinator
from sose.core.resource_identity import ResourcePoolContract
from sose.persistence.ownership import FencedEnginePersistence
from sose.persistence.postgres import PostgresPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
HISTORY = [0, 10] if QUICK else [0, 10, 100]
FOREIGN = [0, 4] if QUICK else [0, 4, 16]
LINKS_PER_ORGANIZATION = 16
SLOT = timedelta(minutes=5)
ADAPTER = "postgres"
OWNED = "corr-000"
HOLDER = "corr-999"
WORKLOAD_SIZE = 1_000  # identities only: ``accepted(correlation, index, WORKLOAD_SIZE)``


class Namespaces:
    """Throwaway table namespaces sharing one prefix, dropped together."""

    def __init__(self) -> None:
        self.prefix = f"bi_{uuid4().hex[:10]}"
        self.opened: list[PostgresPersistence] = []

    def open(self, suffix: str = "main") -> PostgresPersistence:
        persistence = PostgresPersistence(DSN, namespace=f"{self.prefix}_{suffix}")
        self.opened.append(persistence)
        return persistence

    def drop(self) -> None:
        for persistence in self.opened:
            persistence.close()
        with psycopg.connect(DSN, autocommit=True) as connection:
            tables = connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "AND tablename LIKE %s", (f"{self.prefix}\\_%",),
            ).fetchall()
            for (table,) in tables:
                connection.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                    sql.Identifier(table)))


@pytest.fixture
def namespaces():
    spaces = Namespaces()
    try:
        yield spaces
    finally:
        spaces.drop()


def _organization(correlation: str) -> str:
    return f"org-{correlation}"


def _pool(correlation: str) -> ResourcePoolContract:
    return ResourcePoolContract(
        resource_type="journal_clerk", pool_id=f"benchmark-clerk-{correlation}",
        scope="shared", capacity=1,
    )


def _fenced(persistence, correlation: str, policy_owner: str | None = None):
    """The coordinator and store a recovery runner of ``correlation`` would use."""
    job_id = f"benchmark-recovery-{correlation}"
    lease = persistence.claim_scoped_writer(
        job_id, "worker", expected_epoch=persistence.scoped_writer_epoch(job_id),
        correlation_id=correlation,
    )
    coordinator = IntentResourceCoordinator(
        persistence, {PENDING_INTENT: _pool(policy_owner or correlation)},
        slot_duration=SLOT, retry_delay=SLOT, owner_epoch=lease.epoch,
        writer_scope=lease.scope, fencing_persistence=persistence,
    )
    return coordinator, FencedEnginePersistence(persistence, lease)


def _effects(correlation: str):
    """Pending journal effects of the workload, in index order (endless enough)."""
    return (item for index in range(WORKLOAD_SIZE)
            if (item := accepted(correlation, index, WORKLOAD_SIZE)).pending)


def _admit(coordinator, item, *, now=NOW) -> bool:
    return coordinator.admit(
        effect_id=item.effect_id, intent_name=PENDING_INTENT,
        organization_id=_organization(item.message.correlation_id), due_at=NOW, now=now,
        causation_id=item.message.message_id, correlation_id=item.message.correlation_id,
    )


@cache
def _server_version() -> int:
    with psycopg.connect(DSN) as connection:
        return connection.info.server_version


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, "persistence_adapter": ADAPTER,
                                 "postgres_server_version": _server_version(), **values})


def _links(persistence) -> int:
    table = sql.Identifier(f"{persistence.namespace}_resource_intent_link")
    return persistence._connection.execute(
        sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]


@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-completed")
def test_admission_cycle_by_history(benchmark, namespaces, history):
    """Time ``admit`` then ``complete`` of one effect after ``history`` completed ones.

    The organization's resource clock places every admission right after the
    previous one, so the k-th timed effect must book ``[NOW + (history + k) *
    SLOT, + SLOT)`` and be released; a repeated admission and completion of an
    already completed effect must change nothing.
    """
    persistence = namespaces.open()
    coordinator, _ = _fenced(persistence, OWNED)
    effects = _effects(OWNED)
    for _ in range(history):
        item = next(effects)
        assert _admit(coordinator, item)
        coordinator.complete(item.effect_id)
    timed = []

    def setup():
        timed.append(next(effects))
        return (timed[-1],), {}

    def cycle(item):
        admitted = _admit(coordinator, item)
        coordinator.complete(item.effect_id)
        return admitted

    assert benchmark.pedantic(cycle, setup=setup, rounds=ROUNDS, iterations=1) is True
    assert timed
    ledger = coordinator._ledger
    for position, item in enumerate(timed, start=history):
        booking = ledger.get(item.effect_id)
        assert booking.status == "released"
        assert booking.start_at == NOW + position * SLOT
        assert booking.causation_id == item.message.message_id
    assert coordinator.logical_time(_organization(OWNED)) == NOW + (history + len(timed)) * SLOT
    assert len(ledger.reservations()) == _links(persistence) == history + len(timed)
    assert ledger.audit()
    before = (ledger.snapshot(), coordinator.logical_time(_organization(OWNED)))
    assert cycle(timed[-1]) is True  # idempotent replay of a completed effect
    assert (ledger.snapshot(), coordinator.logical_time(_organization(OWNED))) == before
    _record(benchmark, completed_history=history, rounds=len(timed),
            timed_region="IntentResourceCoordinator.admit + complete")


@pytest.mark.parametrize("phase", ("first-deferral", "still-waiting"))
def test_admission_deferral_under_contention(benchmark, namespaces, phase):
    """Time ``admit`` of an intent whose clerk another organization holds.

    Both organizations map the intent to the same clerk here. ``first-deferral``
    admits a new effect each round: the wait becomes durable with one attempt
    and ``ready_at = NOW + SLOT``. ``still-waiting`` retries one deferred effect
    before ``ready_at``: nothing may change, not even the attempt count.
    """
    persistence = namespaces.open()
    holder, _ = _fenced(persistence, HOLDER)
    assert _admit(holder, next(_effects(HOLDER)))
    coordinator, _ = _fenced(persistence, OWNED, policy_owner=HOLDER)
    effects = _effects(OWNED)
    waiting = next(effects)
    assert _admit(coordinator, waiting) is False
    ledger = coordinator._ledger
    before = ledger.snapshot()
    timed = []

    def setup():
        timed.append(next(effects) if phase == "first-deferral" else waiting)
        now = NOW if phase == "first-deferral" else NOW + SLOT / 2
        return (coordinator, timed[-1]), {"now": now}

    assert benchmark.pedantic(_admit, setup=setup, rounds=ROUNDS, iterations=1) is False
    assert timed
    for item in {item.effect_id: item for item in (waiting, *timed)}.values():
        wait = coordinator.waiting(item.effect_id)
        assert (wait.attempts, wait.ready_at) == (1, NOW + SLOT)
        assert wait.organization_id == _organization(OWNED)
        assert ledger.get(item.effect_id) is None
    assert ledger.snapshot() == before
    assert coordinator.logical_time(_organization(OWNED)) is None
    _record(benchmark, phase=phase, rounds=len(timed), holders=1, pool_capacity=1,
            timed_region="IntentResourceCoordinator.admit (deferred)")


def _certify(store, item) -> None:
    """The durable outcome of a worker that died after certification, before release."""
    with store.transaction() as uow:
        uow.save_business_effect(BusinessEffectApplied.from_applied(
            effect_id=item.effect_id, boundary_message_id=item.message.message_id,
            correlation_id=item.message.correlation_id, entity_type="journal_entry",
            entity_id=item.command.entity_id, terminal_state="posted",
            entity_version=1, completed_at=NOW,
        ))


@pytest.mark.parametrize("foreign", FOREIGN, ids=lambda count: f"{count}-foreign-orgs")
def test_reconcile_certified_beside_foreign_links(benchmark, namespaces, foreign):
    """Time ``reconcile_certified`` releasing one certified owned effect.

    ``foreign`` other organizations each own ``LINKS_PER_ORGANIZATION``
    completed admissions in the same namespace. Each round's setup admits and
    certifies one owned effect without releasing it; the timed reconcile must
    release exactly that one and leave every foreign booking untouched.
    """
    persistence = namespaces.open()
    for index in range(1, foreign + 1):
        other, _ = _fenced(persistence, f"corr-{index:03d}")
        for _, item in zip(range(LINKS_PER_ORGANIZATION), _effects(f"corr-{index:03d}"),
                           strict=False):
            assert _admit(other, item)
            other.complete(item.effect_id)
    coordinator, store = _fenced(persistence, OWNED)
    ledger = coordinator._ledger
    owner = _organization(OWNED)
    foreign_before = [r for r in ledger.reservations() if r.owner_id != owner]
    effects = _effects(OWNED)
    timed, results = [], []

    def setup():
        timed.append(next(effects))
        assert _admit(coordinator, timed[-1])
        _certify(store, timed[-1])
        assert ledger.get(timed[-1].effect_id).status == "reserved"
        return (store, {OWNED: owner}), {}

    def reconcile(*args):
        results.append(coordinator.reconcile_certified(*args))
        return results[-1]

    benchmark.pedantic(reconcile, setup=setup, rounds=ROUNDS, iterations=1)
    assert timed and results == [1] * len(timed)
    for item in timed:
        assert ledger.get(item.effect_id).status == "released"
    assert coordinator.logical_time(owner) == NOW + len(timed) * SLOT
    assert [r for r in ledger.reservations() if r.owner_id != owner] == foreign_before
    assert coordinator.reconcile_certified(store, {OWNED: owner}) == 0  # idempotent
    assert ledger.audit()
    _record(benchmark, foreign_organizations=foreign,
            links_per_foreign_organization=LINKS_PER_ORGANIZATION,
            foreign_links=foreign * LINKS_PER_ORGANIZATION, rounds=len(timed),
            timed_region="IntentResourceCoordinator.reconcile_certified")
