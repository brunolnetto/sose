"""PC6 bounded recovery work loop on PostgreSQL (#728, PR 2), opt-in.

``test_composition_recovery_backlog.py`` and ``test_composition_recovery_trigger.py``
time the recovery scans and the trigger lifecycle on local adapters, but stop
before the bounded work loop: its resource-intent admission needs the
PostgreSQL ``IntentResourceCoordinator`` (#634). These benchmarks run that loop.
PostgreSQL is a network service, so they run only when
``SOSE_BENCHMARK_POSTGRES_DSN`` names a database in a controlled environment,
their numbers include the round trips to it, and they stay out of the local
adapter comparisons. Each round works in its own table namespace, created
outside the timing; every namespace is dropped after the test.

Workload: the same consumed-delivery backlog as the local benchmarks (built by
``_composition_recovery_workloads``): half pending a recoverable journal
Command, a quarter certified, a quarter owned by an unrelated intent, written
newest first. For the work loop the pending journal Command is mapped to a
``journal_clerk`` pool of capacity one per organization, and the Commands carry
the causal identity a real ACK writes (causation = source message,
correlation). Domain execution is replaced by its durable outcome: the journal
is written ``posted`` and ``BusinessEffectService.complete`` certifies the
effect and retires its Command, as the real R2R consumer does. The rest of the
pass is the real code: charging, certified-release reconciliation, the pending
scan before every action, admission against the temporal ledger, release,
egress reconstruction and the boundary claims.

- ``_pending_effects()`` on PostgreSQL, the same workload and checks as the
  local scan benchmark.
- One bounded pass (``_run_bounded``) of an active occurrence by backlog, with
  the default 16-action budget.
- A restarted worker's occurrence after its predecessor died with the
  ``CRASH_AT``-th effect admitted but not executed, or certified but not
  released. The result must equal the uninterrupted occurrence.
- One organization's occurrence while others' backlogs and in-flight
  admissions share the database, which must stay untouched.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import cache
from uuid import uuid4

import pytest

DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")
if not DSN:
    pytest.skip("opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL",
                allow_module_level=True)

import psycopg
from _composition_recovery_workloads import NOW, PENDING_INTENT, accepted, seed_backlog
from psycopg import sql

from sose.composition.effects import BusinessEffectService
from sose.composition.model import BoundaryConsumption
from sose.composition.recovery import TradingCustomerRecoveryRunner
from sose.composition.recovery_boundary import pending_effects
from sose.composition.resource_intents import IntentResourceCoordinator
from sose.core.resource_identity import ResourcePoolContract
from sose.domain.entity import Entity
from sose.persistence.postgres import PostgresPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
SCAN_SIZES = [10, 100] if QUICK else [10, 100, 1_000]
LOOP_BACKLOG = [10, 100] if QUICK else [10, 100, 1_000]
ORGANIZATIONS = [1, 4] if QUICK else [1, 4, 16]
INTERRUPTED_BACKLOG = 32
ORGANIZATION_BACKLOG = 32
BUDGET = 16
CRASH_AT = 4
PHASES = ("admitted", "certified")
SLOT = timedelta(minutes=5)
TRIGGER = "slot-1"
ADAPTER = "postgres"
OWNED = "corr-000"


class Namespaces:
    """Throwaway table namespaces sharing one prefix, dropped together."""

    def __init__(self) -> None:
        self.prefix = f"bw_{uuid4().hex[:10]}"
        self.opened: list[PostgresPersistence] = []
        self.created = 0

    def open(self, name: str | None = None) -> PostgresPersistence:
        if name is None:
            name = f"n{self.created}"
            self.created += 1
        persistence = PostgresPersistence(DSN, namespace=f"{self.prefix}_{name}")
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


def _policy(correlation: str) -> dict[str, ResourcePoolContract]:
    """One journal clerk per organization: organizations never contend for it."""
    return {PENDING_INTENT: ResourcePoolContract(
        resource_type="journal_clerk", pool_id=f"benchmark-clerk-{correlation}",
        scope="shared", capacity=1,
    )}


def _coordinator(persistence, correlation: str) -> IntentResourceCoordinator:
    """An unfenced coordinator for setup and inspection, never inside the timing."""
    return IntentResourceCoordinator(
        persistence, _policy(correlation), slot_duration=SLOT, retry_delay=SLOT,
    )


def seed_causal(persistence, *, correlation: str, size: int):
    """The local workload, with the causal identity a real ACK gives its Command."""
    backlog = tuple(accepted(correlation, index, size) for index in range(size))
    with persistence.transaction() as uow:
        for item in backlog:
            uow.save_boundary_message(item.message)
            uow.save_boundary_delivery(item.delivery)
            uow.save_boundary_consumption(BoundaryConsumption.create(
                delivery=item.delivery, consumer_effect_id=item.effect_id, consumed_at=NOW,
            ))
            if item.command is not None:
                uow.save_command(replace(
                    item.command, issued_at=NOW, causation_id=item.message.message_id,
                    correlation_id=correlation,
                ))
    return backlog


def scan_order(backlog) -> list[str]:
    """Pending effect ids in ``(produced_at, message_id)`` order, as the pass takes them."""
    pending = sorted((item for item in backlog if item.pending),
                     key=lambda item: (item.message.produced_at, item.message.message_id))
    return [item.effect_id for item in pending]


class Died(BaseException):
    """A worker process dies: no ``except Exception`` handler runs."""


class CertifyingRunner(TradingCustomerRecoveryRunner):
    """The real runner; only domain execution is replaced by its durable outcome.

    ``executed`` records every effect whose execution started (counted calls).
    ``die_at`` and ``die_phase`` kill the worker at that execution: ``admitted``
    before anything is written, ``certified`` after the certificate committed
    and before the pass releases the reservation.
    """

    def _execute_pending(self, store, source, effect_id, *, organization_id, **_):
        executed = self.__dict__.setdefault("executed", [])
        executed.append(effect_id)
        dying = len(executed) == self.__dict__.get("die_at")
        if dying and self.die_phase == "admitted":
            raise Died("worker died after admission, before the domain transition")
        command = store.command(effect_id)
        with store.transaction() as uow:
            uow.save_entity(Entity(
                id=command.entity_id, entity_type="journal_entry", state="posted",
                attributes={"organization_id": organization_id},
                created_at=NOW, updated_at=NOW, version=1,
            ))
        BusinessEffectService(store).complete(effect_id=effect_id, completed_at=NOW)
        if dying:
            raise Died("worker died after certification, before the release")


class PausingRunner(CertifyingRunner):
    """Stops ``run_trigger`` right after activation and keeps the fenced store."""

    def _run_bounded(self, store, *, now, logical_now=None):
        self.store = store
        raise Died("paused after activation")


def _runner(cls, persistence, correlation=OWNED, owner="worker", **extra):
    organizations = {correlation: _organization(correlation)}
    runner = cls(
        persistence=persistence, owner_id=owner, job_id=f"benchmark-recovery-{correlation}",
        correlation_id=correlation, max_actions=BUDGET,
        resource_policies=_policy(correlation), resource_organizations=organizations,
        organization_owners=organizations, resource_slot_duration=SLOT,
        resource_retry_delay=SLOT,
    )
    runner.__dict__.update(extra)
    return runner


@cache
def _server_version() -> int:
    with psycopg.connect(DSN) as connection:
        return connection.info.server_version


def _record(benchmark, **values) -> None:
    benchmark.extra_info.update({"benchmark_mode": MODE, "persistence_adapter": ADAPTER,
                                 "postgres_server_version": _server_version(), **values})


def _links(persistence) -> list[tuple]:
    table = sql.Identifier(f"{persistence.namespace}_resource_intent_link")
    return persistence._connection.execute(sql.SQL(
        "SELECT effect_id, organization_id, causation_id, correlation_id, "
        "admitted_trigger_id FROM {} ORDER BY effect_id").format(table)).fetchall()


def _ledger(persistence, correlation: str) -> tuple:
    """The organization's own pool: its definition, bookings and causal events."""
    key = _policy(correlation)[PENDING_INTENT].address().lock_key()
    snapshot = persistence.temporal_resources().snapshot()
    return (
        [pool for pool in snapshot["pools"] if pool[0] == key],
        [(r.reservation_id, r.owner_id, r.start_at, r.end_at, r.status, r.causation_id)
         for r in persistence.temporal_resources().reservations()
         if r.owner_id == _organization(correlation)],
        [event for event in snapshot["events"] if event[1] == key],
    )


def fingerprint(persistence, backlog, correlation=OWNED) -> tuple:
    """Durable outcome of one organization's recovery, independent of the worker."""
    ids = [item.effect_id for item in backlog if item.command is not None]
    state = persistence.job_state(f"benchmark-recovery-{correlation}")
    coordinator = _coordinator(persistence, correlation)
    return (
        sorted(effect.effect_id for effect in persistence.business_effects()
               if effect.correlation_id == correlation),
        [effect_id for effect_id in ids if persistence.command(effect_id) is not None],
        [effect_id for effect_id in ids if coordinator.waiting(effect_id) is not None],
        coordinator.logical_time(_organization(correlation)),
        _ledger(persistence, correlation),
        [link for link in _links(persistence) if link[3] == correlation],
        None if state is None else (state.status, state.active_trigger_id,
                                    state.last_completed_trigger_id, state.run_count),
    )


@pytest.mark.parametrize("size", SCAN_SIZES, ids=lambda size: f"{size}-deliveries")
def test_postgres_pending_effect_scan_by_backlog(benchmark, namespaces, size):
    """``_pending_effects()`` on PostgreSQL: the workload and checks of the local scan."""
    persistence = namespaces.open()
    expected = sum(item.pending for item in
                   seed_backlog(persistence, correlation=OWNED, size=size))
    found = benchmark.pedantic(pending_effects, args=(persistence,), rounds=ROUNDS,
                               iterations=1)
    assert len(found) == expected
    keys = [(message.produced_at, message.message_id) for message, _ in found]
    assert keys == sorted(keys)
    assert pending_effects(persistence) == found
    with persistence.transaction() as uow:
        assert len(uow.boundary_deliveries()) == size
    _record(benchmark, consumed_deliveries=size, pending_effects=expected,
            timed_region="recovery_boundary.pending_effects(store)")


@dataclass
class Occurrence:
    """One activated occurrence in its own namespace, ready for its bounded pass."""

    persistence: PostgresPersistence
    backlog: tuple
    runner: PausingRunner
    actions: list[int] = field(default_factory=list)


def _activated(namespaces, size) -> Occurrence:
    persistence = namespaces.open()
    backlog = seed_causal(persistence, correlation=OWNED, size=size)
    _coordinator(persistence, OWNED)  # one-time DDL stays out of the timing
    runner = _runner(PausingRunner, persistence)
    with pytest.raises(Died):
        runner.run_trigger(trigger_id=TRIGGER, now=NOW)
    return Occurrence(persistence, backlog, runner)


def _bounded_pass(occurrence: Occurrence) -> int:
    runner = occurrence.runner
    actions = TradingCustomerRecoveryRunner._run_bounded(
        runner, runner.store, now=NOW, logical_now=NOW)
    occurrence.actions.append(actions)
    return actions


@pytest.mark.parametrize("size", LOOP_BACKLOG, ids=lambda size: f"{size}-deliveries")
def test_bounded_work_loop_by_backlog(benchmark, namespaces, size):
    """Time one bounded pass of an active occurrence over ``size`` consumed deliveries.

    Each round seeds a new namespace and activates ``slot-1`` in its setup; the
    timed region is ``_run_bounded`` (coordinator construction included, its
    one-time DDL excluded). Afterwards the same occurrence is passed again: it
    must charge the work already done and execute nothing new.
    """
    occurrences = []

    def setup():
        occurrences.append(_activated(namespaces, size))
        return (occurrences[-1],), {}

    benchmark.pedantic(_bounded_pass, setup=setup, rounds=ROUNDS, iterations=1)
    assert occurrences
    for occurrence in occurrences:
        order = scan_order(occurrence.backlog)
        expected = min(BUDGET, len(order))
        runner, persistence = occurrence.runner, occurrence.persistence
        assert occurrence.actions == [expected]
        assert runner.executed == order[:expected]
        reservations = persistence.temporal_resources().reservations()
        assert [(r.reservation_id, r.status, r.start_at) for r in reservations] == sorted(
            (effect_id, "released", NOW + index * SLOT)
            for index, effect_id in enumerate(order[:expected]))
        assert {link[4] for link in _links(persistence)} == {TRIGGER}
        assert persistence.temporal_resources().audit()
        before = fingerprint(persistence, occurrence.backlog)
        assert before[0] == sorted(order[:expected])
        assert _bounded_pass(occurrence) == expected  # idempotent re-pass
        assert runner.executed == order[:expected]
        assert fingerprint(persistence, occurrence.backlog) == before
    _record(benchmark, consumed_deliveries=size, pending_effects=len(order),
            action_budget=BUDGET, actions=expected, rounds=len(occurrences),
            timed_region="TradingCustomerRecoveryRunner._run_bounded")


def _uninterrupted(namespaces) -> tuple:
    persistence = namespaces.open("reference")
    backlog = seed_causal(persistence, correlation=OWNED, size=INTERRUPTED_BACKLOG)
    runner = _runner(CertifyingRunner, persistence)
    assert runner.run_trigger(trigger_id=TRIGGER, now=NOW).actions == BUDGET
    return fingerprint(persistence, backlog), runner.executed


@dataclass
class Restart:
    namespace: str
    backlog: tuple
    dead: list[str]
    runner: CertifyingRunner


def _died(namespaces, phase) -> Restart:
    dying = namespaces.open()
    backlog = seed_causal(dying, correlation=OWNED, size=INTERRUPTED_BACKLOG)
    worker = _runner(CertifyingRunner, dying, owner="dead-worker",
                     die_at=CRASH_AT, die_phase=phase)
    with pytest.raises(Died):
        worker.run_trigger(trigger_id=TRIGGER, now=NOW)
    dying.close()
    restored = PostgresPersistence(DSN, namespace=dying.namespace)  # a new connection
    namespaces.opened.append(restored)
    _coordinator(restored, OWNED)
    return Restart(dying.namespace, backlog, worker.executed,
                   _runner(CertifyingRunner, restored, owner="restarted-worker"))


@pytest.mark.parametrize("phase", PHASES)
def test_resumed_occurrence_by_interrupted_phase(benchmark, namespaces, phase):
    """Time a restarted worker's ``run_trigger`` of the occurrence its predecessor left.

    The predecessor executed ``CRASH_AT - 1`` effects and died on the next one,
    after its admission (``admitted``) or after its certificate (``certified``).
    The restarted occurrence must spend exactly the remaining budget, execute no
    effect twice, and end equal to the occurrence that never died.
    """
    reference, reference_order = _uninterrupted(namespaces)
    restarts = []

    def setup():
        restarts.append(_died(namespaces, phase))
        return (), {"trigger_id": TRIGGER, "now": NOW}

    def resume(**kwargs):
        return restarts[-1].runner.run_trigger(**kwargs)

    result = benchmark.pedantic(resume, setup=setup, rounds=ROUNDS, iterations=1)
    assert restarts
    assert result.actions == BUDGET
    for restart in restarts:
        done_before = CRASH_AT - (1 if phase == "admitted" else 0)
        assert len(restart.dead) == CRASH_AT
        resumed = restart.runner.executed
        assert restart.dead[:done_before] + resumed == reference_order
        persistence = restart.runner.persistence
        assert fingerprint(persistence, restart.backlog) == reference
        assert persistence.temporal_resources().audit()
        assert restart.runner.run_trigger(trigger_id=TRIGGER, now=NOW).actions == 0
        assert restart.runner.executed == resumed  # completed: a replay is a no-op
    _record(benchmark, interrupted_phase=phase, consumed_deliveries=INTERRUPTED_BACKLOG,
            action_budget=BUDGET, died_at_action=CRASH_AT, rounds=len(restarts),
            timed_region="TradingCustomerRecoveryRunner.run_trigger (restarted worker)")


def _foreign_state(persistence, foreign) -> dict:
    return {correlation: fingerprint(persistence, backlog, correlation)
            for correlation, backlog in foreign.items()}


@dataclass
class Shared:
    persistence: PostgresPersistence
    backlog: tuple
    foreign: dict
    before: dict
    runner: CertifyingRunner


def _shared(namespaces, organizations) -> Shared:
    persistence = namespaces.open()
    backlog = seed_causal(persistence, correlation=OWNED, size=ORGANIZATION_BACKLOG)
    foreign = {}
    for index in range(1, organizations):
        correlation = f"corr-{index:03d}"
        foreign[correlation] = seed_causal(
            persistence, correlation=correlation, size=ORGANIZATION_BACKLOG)
        coordinator = _coordinator(persistence, correlation)
        by_id = {item.effect_id: item for item in foreign[correlation]}
        # Its first effect is admitted and in flight; its clerk is then busy, so
        # the second is durably deferred.
        for admitted, effect_id in zip(
                (True, False), scan_order(foreign[correlation]), strict=False):
            assert coordinator.admit(
                effect_id=effect_id, intent_name=PENDING_INTENT,
                organization_id=_organization(correlation), due_at=NOW, now=NOW,
                causation_id=by_id[effect_id].message.message_id, correlation_id=correlation,
            ) is admitted
    _coordinator(persistence, OWNED)
    return Shared(persistence, backlog, foreign, _foreign_state(persistence, foreign),
                  _runner(CertifyingRunner, persistence))


@pytest.mark.parametrize("organizations", ORGANIZATIONS, ids=lambda size: f"{size}-orgs")
def test_one_organization_occurrence_beside_others(benchmark, namespaces, organizations):
    """Time one organization's ``run_trigger`` while ``organizations - 1`` others share the database.

    Each other organization has its own backlog and pool, one admitted effect in
    flight (reservation, link, clock) and one durably deferred (wait). Occurrences run
    one after another: this measures interference through shared durable state,
    not parallelism. The owner's outcome must equal its outcome alone and the
    others' durable state must be unchanged.
    """
    alone = _shared(namespaces, 1)
    alone.runner.run_trigger(trigger_id=TRIGGER, now=NOW)
    reference = fingerprint(alone.persistence, alone.backlog)
    rounds = []

    def setup():
        rounds.append(_shared(namespaces, organizations))
        return (), {"trigger_id": TRIGGER, "now": NOW}

    def occurrence(**kwargs):
        return rounds[-1].runner.run_trigger(**kwargs)

    result = benchmark.pedantic(occurrence, setup=setup, rounds=ROUNDS, iterations=1)
    assert rounds
    assert result.actions == BUDGET
    for shared in rounds:
        assert shared.runner.executed == alone.runner.executed
        assert fingerprint(shared.persistence, shared.backlog) == reference
        assert _foreign_state(shared.persistence, shared.foreign) == shared.before
        assert shared.persistence.temporal_resources().audit()
    _record(benchmark, organizations=organizations, foreign_organizations=organizations - 1,
            backlog_per_organization=ORGANIZATION_BACKLOG,
            foreign_admitted_in_flight=1, foreign_deferred=1, action_budget=BUDGET,
            rounds=len(rounds), timed_region="TradingCustomerRecoveryRunner.run_trigger")

