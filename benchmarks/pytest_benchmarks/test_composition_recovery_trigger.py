"""PC6 recovery triggers: durable fence, restart charging and organization isolation (#728).

``TradingCustomerRecoveryRunner.run_trigger`` wraps one bounded recovery pass in
a durable occurrence: the job registration guard, the job-scoped writer claim,
activation of the trigger, charging of work an interrupted attempt already
committed, the bounded work loop and completion. The work loop needs the
PostgreSQL resource-intent coordinator (#634), so it is not timed here; these
benchmarks run on SQLite incremental persistence and time everything around it:

- the trigger lifecycle as the completed-trigger history grows, and replaying an
  occurrence that already completed (an idempotent no-op);
- ``charge_committed_work`` after a worker died in each phase of an occurrence,
  as the consumed-delivery backlog grows;
- one organization's trigger while other organizations' recovery jobs share the
  store, which must leave their durable state untouched.

The runner used here replaces only ``_run_bounded`` by its first step,
``charge_committed_work``; it is the real code for everything else.
"""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import timedelta
from itertools import count

import pytest
from _composition_recovery_workloads import (
    NEUTRAL_POLICY,
    NOW,
    accepted,
    seed_backlog,
)

from sose.composition.effects import BusinessEffectApplied
from sose.composition.model import BoundaryDelivery
from sose.composition.recovery import TradingCustomerRecoveryRunner
from sose.composition.recovery_charging import charge_committed_work
from sose.persistence.ownership import FencedEnginePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
HISTORY = [1, 10] if QUICK else [1, 10, 100]
BACKLOG = [10, 100] if QUICK else [10, 100, 1_000]
ORGANIZATIONS = [1, 4] if QUICK else [1, 4, 16]
ORGANIZATION_BACKLOG = 8 if QUICK else 32
ROUNDS = 3 if QUICK else 7
ENROLLED = 4
SLOT = timedelta(hours=1)
PHASES = ("activated", "ack-enrolled", "effect-certified", "publication-enrolled")
ADAPTER = "sqlite-incremental"


class _Crash(RuntimeError):
    """A worker dies after activating its occurrence, before any work commits."""


class ChargeOnlyRunner(TradingCustomerRecoveryRunner):
    """The real runner whose pass stops after charging already-committed work."""

    def _run_bounded(self, store, *, now, logical_now=None):
        return charge_committed_work(self, store)[0]


class CrashingRunner(TradingCustomerRecoveryRunner):
    def _run_bounded(self, store, *, now, logical_now=None):
        raise _Crash("simulated worker death after activation")


def _job_id(correlation: str) -> str:
    return f"benchmark-recovery-{correlation}"


def _runner(cls, persistence, correlation, owner="worker"):
    organizations = {correlation: f"org-{correlation}"}
    return cls(
        persistence=persistence, owner_id=owner, job_id=_job_id(correlation),
        correlation_id=correlation, resource_policies=NEUTRAL_POLICY,
        resource_organizations=organizations, organization_owners=organizations,
    )


def _record(benchmark, **cardinalities):
    benchmark.extra_info.update({
        "benchmark_mode": MODE, "persistence_adapter": ADAPTER, **cardinalities,
    })


def _complete_history(runner, triggers: int) -> None:
    for slot in range(triggers):
        assert runner.run_scheduled_trigger(scheduled_for=NOW + slot * SLOT).actions == 0


@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-completed")
@pytest.mark.parametrize("replay", (False, True), ids=("new-occurrence", "replay-completed"))
def test_trigger_lifecycle_by_history(benchmark, tmp_path, history, replay):
    """Time ``run_scheduled_trigger`` after ``history`` completed occurrences.

    ``new-occurrence`` runs the next hourly slot each round (claim, activate,
    charge, complete), so the history grows by one per round. ``replay-completed``
    re-runs the last completed slot: the claim still advances the writer epoch,
    but activation recognizes the occurrence and nothing else is written.
    """
    with SQLiteIncrementalPersistence(tmp_path / "trigger.sqlite3") as persistence:
        runner = _runner(ChargeOnlyRunner, persistence, "corr-000")
        _complete_history(runner, history)
        before = persistence.job_state(runner.job_id)
        slots = count(history)
        calls = []

        def next_slot():
            # One setup per timed call: counts the calls that actually ran
            # (``rounds`` with benchmarking on, one with ``--benchmark-disable``).
            slot = history - 1 if replay else next(slots)
            calls.append(slot)
            return (), {"scheduled_for": NOW + slot * SLOT}

        result = benchmark.pedantic(
            runner.run_scheduled_trigger, setup=next_slot, rounds=ROUNDS, iterations=1,
        )
        state = persistence.job_state(runner.job_id)
        assert result.actions == 0
        assert state.active_trigger_id is None and state.status == "ready"
        assert calls
        expected_runs = before.run_count + (0 if replay else len(calls))
        assert state.run_count == len(state.completed_batch_triggers) == expected_runs
        if replay:
            assert state.completed_batch_triggers == before.completed_batch_triggers
        _record(
            benchmark, completed_triggers=before.run_count, rounds=len(calls),
            replay=replay, timed_region="TradingCustomerRecoveryRunner.run_scheduled_trigger",
        )


def _enroll(store, job_id, phase, backlog):
    """Commit the evidence a worker that died in ``phase`` leaves behind."""
    pending = [item for item in backlog if item.pending][:ENROLLED]
    with store.transaction() as uow:
        job = uow.get_job_state(job_id)
        if phase == "ack-enrolled":
            job = replace(job, active_boundary_message_ids=tuple(
                item.message.message_id for item in pending))
        elif phase == "effect-certified":
            for item in pending:
                uow.delete_command(item.effect_id)
                uow.save_business_effect(BusinessEffectApplied.from_applied(
                    effect_id=item.effect_id, boundary_message_id=item.message.message_id,
                    correlation_id=item.message.correlation_id, entity_type="journal_entry",
                    entity_id=item.command.entity_id, terminal_state="posted",
                    entity_version=1, completed_at=NOW,
                ))
            job = replace(job, active_effect_ids=tuple(item.effect_id for item in pending))
        elif phase == "publication-enrolled":
            outbound = [accepted("corr-outbound", index, ENROLLED).message
                        for index in range(ENROLLED)]
            for message in outbound:
                uow.save_boundary_message(message)
                uow.save_boundary_delivery(BoundaryDelivery.pending(message))
            job = replace(job, active_publication_message_ids=tuple(
                message.message_id for message in outbound))
        uow.save_job_state(job)
    return 0 if phase == "activated" else len(pending)


@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-deliveries")
@pytest.mark.parametrize("phase", PHASES)
def test_restart_charging_by_interrupted_phase(benchmark, tmp_path, phase, backlog):
    """A restarted worker charges what its dead predecessor committed in ``phase``.

    The predecessor activated ``slot-1`` and died; the evidence of ``phase`` is
    then committed under its lease. The new worker claims the job-scoped writer
    and the timed region is ``charge_committed_work`` alone (read-only, so the
    same durable state serves every round).
    """
    correlation = "corr-000"
    with SQLiteIncrementalPersistence(tmp_path / "restart.sqlite3") as persistence:
        items = seed_backlog(persistence, correlation=correlation, size=backlog)
        crashed = _runner(CrashingRunner, persistence, correlation, owner="dead-worker")
        with pytest.raises(_Crash):
            crashed.run_trigger(trigger_id="slot-1", now=NOW)
        job_id = crashed.job_id
        dead = persistence.claim_scoped_writer(
            job_id, "dead-worker", expected_epoch=persistence.scoped_writer_epoch(job_id),
            correlation_id=correlation,
        )
        expected = _enroll(FencedEnginePersistence(persistence, dead), job_id, phase, items)
        lease = persistence.claim_scoped_writer(
            job_id, "restarted-worker", expected_epoch=dead.epoch, correlation_id=correlation,
        )
        store = FencedEnginePersistence(persistence, lease)
        runner = _runner(ChargeOnlyRunner, persistence, correlation, owner="restarted-worker")

        charged = benchmark.pedantic(
            charge_committed_work, args=(runner, store), rounds=ROUNDS, iterations=1,
        )
        assert charged == (expected, "slot-1")
        assert charge_committed_work(runner, store) == charged
        resumed = runner.run_trigger(trigger_id="slot-1", now=NOW)
        assert resumed.actions == expected
        assert persistence.job_state(job_id).last_completed_trigger_id == "slot-1"
        _record(
            benchmark, interrupted_phase=phase, consumed_deliveries=backlog,
            enrolled_actions=expected, timed_region="recovery_charging.charge_committed_work",
        )


@pytest.mark.parametrize("organizations", ORGANIZATIONS, ids=lambda size: f"{size}-orgs")
def test_one_organization_trigger_beside_others(benchmark, tmp_path, organizations):
    """Time one organization's next occurrence while ``organizations - 1`` others share the store.

    Every organization has its own correlation, backlog, recovery job and
    job-scoped writer, and has completed one occurrence. The benchmark runs
    occurrences sequentially in one process: it measures interference through
    shared durable state, not parallelism between organizations.
    """
    correlations = [f"corr-{index:03d}" for index in range(organizations)]
    with SQLiteIncrementalPersistence(tmp_path / "organizations.sqlite3") as persistence:
        runners = {}
        for correlation in correlations:
            seed_backlog(persistence, correlation=correlation, size=ORGANIZATION_BACKLOG)
            runners[correlation] = _runner(ChargeOnlyRunner, persistence, correlation)
            _complete_history(runners[correlation], 1)
        owned, *others = correlations
        before = {c: (persistence.job_state(_job_id(c)), persistence.scoped_writer_epoch(
            _job_id(c))) for c in others}
        slots = count(1)
        calls = []

        def next_slot():
            calls.append(next(slots))
            return (), {"scheduled_for": NOW + calls[-1] * SLOT}

        result = benchmark.pedantic(
            runners[owned].run_scheduled_trigger, setup=next_slot, rounds=ROUNDS, iterations=1,
        )
        assert result.actions == 0
        assert calls
        assert persistence.job_state(_job_id(owned)).run_count == 1 + len(calls)
        assert {c: (persistence.job_state(_job_id(c)), persistence.scoped_writer_epoch(
            _job_id(c))) for c in others} == before
        _record(
            benchmark, organizations=organizations, foreign_organizations=len(others),
            backlog_per_organization=ORGANIZATION_BACKLOG, rounds=len(calls),
            timed_region="TradingCustomerRecoveryRunner.run_scheduled_trigger",
        )
