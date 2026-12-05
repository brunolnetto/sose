from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sose.core.clock import SimulationClock
from sose.core.context import SimulationContext
from sose.core.durable import DurableScheduler
from sose.core.engine import Engine
from sose.core.events import Command
from sose.core.randomness import RandomSource
from sose.core.scheduler import Scheduler
from sose.domain.registry import DomainRegistry, EntityType
from sose.examples.mro.entities import WorkOrder
from sose.examples.mro.simulation import build_demo
from sose.examples.mro.statecharts import WorkOrderChart
from sose.persistence.memory import MemoryPersistence

OWNER_ID = "durable-engine-reference"


def build_runtime():
    now = datetime(2026, 1, 1, 8, tzinfo=UTC)
    context = SimulationContext(
        clock=SimulationClock(now=now, step=timedelta(hours=1)),
        random=RandomSource(root_seed=42),
        scheduler=Scheduler(),
    )
    persistence = MemoryPersistence()
    registry = DomainRegistry()
    registry.register(EntityType("work_order", WorkOrderChart))
    work_order = context.entities.create(
        WorkOrder,
        key=("durable-test", 1),
        state="planned",
    )
    with persistence.transaction() as uow:
        uow.save_entity(work_order)
    engine = Engine(context=context, registry=registry, persistence=persistence, owner_id=OWNER_ID)
    return now, context, persistence, engine, work_order


def test_dispatch_scheduled_commits_transition_and_consumption_atomically():
    now, context, persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now,
        key=("durable-release", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    scheduler.schedule(command)
    item = scheduler.pending()[0]

    engine.dispatch_scheduled(item)

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "released"
    assert persistence.command(command.command_id) is None
    assert persistence.scheduled_work() == ()
    events = persistence.events()
    assert [event.name for event in events] == ["entity.state_transition"]
    assert events[0].payload == {
        "trigger": "release",
        "from_state": "planned",
        "to_state": "released",
    }

    position = persistence.simulation_position(owner_id=OWNER_ID)
    assert position is not None
    assert position.logical_time == now
    assert position.execution_sequence == 1
    assert position.committed_sequence == 1


def test_dispatch_scheduled_advances_logical_time_to_due_at():
    now, context, persistence, engine, work_order = build_runtime()
    due_at = now + timedelta(hours=2)
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=due_at,
        key=("durable-release-later", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    scheduler.schedule(command)
    item = scheduler.pending()[0]

    engine.dispatch_scheduled(item)

    assert context.clock.now == due_at
    assert persistence.events()[0].occurred_at == due_at
    assert persistence.simulation_position(owner_id=OWNER_ID).logical_time == due_at


def test_failed_scheduled_dispatch_rolls_back_work_and_logical_time():
    now, context, persistence, engine, work_order = build_runtime()
    due_at = now + timedelta(hours=2)
    missing = context.entities.create(
        WorkOrder,
        key=("missing-durable-target", 1),
        state="planned",
    )
    command = context.commands.create(
        "release",
        target=missing,
        due_at=due_at,
        key=("missing-durable-target", missing.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    work = scheduler.schedule(command)
    item = scheduler.pending()[0]

    import pytest

    with pytest.raises(KeyError, match="entity not found"):
        engine.dispatch_scheduled(item)

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "planned"
    assert persistence.command(command.command_id) == command
    assert persistence.scheduled_work() == (work,)
    assert persistence.events() == ()
    assert persistence.simulation_position(owner_id=OWNER_ID) is None
    assert context.clock.now == now


def test_duplicate_stale_callback_does_not_execute_consumed_work_twice():
    now, context, persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now,
        key=("duplicate-callback", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    scheduler.schedule(command)
    item = scheduler.pending()[0]

    assert engine.dispatch_scheduled(item) is True
    assert engine.dispatch_scheduled(item) is False

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "released"
    assert len(persistence.events()) == 1


def test_stale_callback_cannot_consume_rescheduled_replacement():
    now, context, persistence, engine, work_order = build_runtime()
    original = context.commands.create(
        "release",
        target=work_order,
        due_at=now,
        key=("replacement-callback", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    scheduler.schedule(original)
    stale_item = scheduler.pending()[0]

    assert engine.dispatch_scheduled(stale_item) is True

    replacement = original.rescheduled(now + timedelta(hours=3))
    replacement_work = scheduler.schedule(replacement)

    assert replacement_work.work_id == stale_item.work.work_id
    assert engine.dispatch_scheduled(stale_item) is False

    assert persistence.command(replacement.command_id) == replacement
    assert persistence.scheduled_work() == (replacement_work,)


def test_engine_binds_schedule_factory_to_durable_scheduler():
    now, context, persistence, _engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        key=("schedule-factory-durable", work_order.id),
    )

    scheduled = context.schedules.after(
        hours=2,
        command=command,
        priority=7,
    )

    assert scheduled.due_at == now + timedelta(hours=2)
    assert context.scheduler.due(now + timedelta(hours=2)) == []
    work = persistence.scheduled_work()
    assert len(work) == 1
    assert work[0].command_id == scheduled.command_id
    assert work[0].due_at == scheduled.due_at
    assert work[0].priority == 7


class RecordingTemporalBackend:
    def __init__(self, now):
        self.now = now
        self.calls = []

    def schedule_at(self, at, callback, *, priority=100, key=None):
        self.calls.append((at, priority, key, callback))

    def create_resource(self, name, *, capacity=1):
        return None

    def request_resource(self, name, *, request_id, on_acquired, priority=100):
        return None


def test_schedule_created_after_rebuild_is_enqueued_on_live_backend():
    now, context, persistence, engine, work_order = build_runtime()
    backend = RecordingTemporalBackend(now)

    assert engine.rebuild_backend(backend) == 0

    command = context.commands.create(
        "release",
        target=work_order,
        key=("live-durable-schedule", work_order.id),
    )
    context.schedules.after(hours=2, command=command, priority=7)

    assert len(backend.calls) == 1
    at, priority, key, callback = backend.calls[0]
    assert at == now + timedelta(hours=2)
    assert priority == 7
    assert key == ("durable-work", persistence.scheduled_work()[0].work_id)

    backend.now = at
    callback()

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "released"
    assert persistence.scheduled_work() == ()


def test_durable_schedule_executes_on_tick_without_backend_rebuild():
    now, context, persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now,
        key=("tick-durable-schedule", work_order.id),
    )
    context.schedules.at(now, command=command)

    engine.advance_tick()

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "released"
    assert persistence.scheduled_work() == ()
    assert len(persistence.events()) == 1


def test_backend_callback_after_tick_execution_is_stale_and_harmless():
    now, context, persistence, engine, work_order = build_runtime()
    backend = RecordingTemporalBackend(now)
    engine.rebuild_backend(backend)

    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now,
        key=("tick-and-backend-durable-schedule", work_order.id),
    )
    context.schedules.at(now, command=command)

    assert len(backend.calls) == 1
    callback = backend.calls[0][3]

    engine.advance_tick()
    assert persistence.entity("work_order", work_order.id).state == "released"
    assert len(persistence.events()) == 1

    assert callback() is False
    assert len(persistence.events()) == 1


def test_build_demo_schedule_remains_executable_without_backend_rebuild():
    engine, persistence, work_order_id = build_demo(owner_id="mro-durable-engine-test")

    engine.advance_tick()

    stored = persistence.entity("work_order", work_order_id)
    assert stored is not None
    assert stored.state == "released"
    assert persistence.scheduled_work() == ()


def test_advance_tick_executes_between_tick_durable_work_at_due_time():
    now, context, persistence, engine, work_order = build_runtime()
    due_at = now + timedelta(minutes=30)
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=due_at,
        key=("between-tick-durable-schedule", work_order.id),
    )
    context.schedules.at(due_at, command=command)

    engine.advance_tick()

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "released"
    assert persistence.scheduled_work() == ()
    assert persistence.events()[0].occurred_at == due_at
    assert context.clock.now == now + timedelta(hours=1)
    assert context.clock.tick == 1

    position = persistence.simulation_position(owner_id=OWNER_ID)
    assert position is not None
    assert position.logical_time == now + timedelta(hours=1)
    assert position.logical_tick == 1


def test_advance_tick_executes_multiple_between_tick_items_in_time_order():
    now, context, persistence, engine, work_order = build_runtime()
    release = context.commands.create(
        "release",
        target=work_order,
        due_at=now + timedelta(minutes=15),
        key=("between-tick-order", work_order.id, "release"),
    )
    start = context.commands.create(
        "start",
        target=work_order,
        due_at=now + timedelta(minutes=30),
        key=("between-tick-order", work_order.id, "start"),
    )
    context.schedules.at(release.due_at, command=release)
    context.schedules.at(start.due_at, command=start)

    engine.advance_tick()

    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None
    assert stored.state == "in_progress"
    assert [event.occurred_at for event in persistence.events()] == [
        now + timedelta(minutes=15),
        now + timedelta(minutes=30),
    ]
    assert context.clock.now == now + timedelta(hours=1)
    assert context.clock.tick == 1


def test_durable_scheduler_finds_unique_pending_command_by_target_and_name():
    now, context, _persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now + timedelta(hours=2),
        key=("find-pending", work_order.id),
    )
    engine.scheduler.schedule(command)

    item = engine.scheduler.find_pending(
        entity_type="work_order",
        entity_id=work_order.id,
        name="release",
    )

    assert item is not None
    assert item.command == command
    assert item.work.command_id == command.command_id


def test_cancel_pending_removes_work_and_command_atomically():
    now, context, persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now + timedelta(hours=2),
        key=("cancel-pending", work_order.id),
    )
    work = engine.scheduler.schedule(command)

    assert engine.scheduler.cancel_pending(
        entity_type="work_order",
        entity_id=work_order.id,
        name="release",
    ) is True
    assert persistence.command(command.command_id) is None
    assert work not in persistence.scheduled_work()
    assert engine.scheduler.cancel_pending(
        entity_type="work_order",
        entity_id=work_order.id,
        name="release",
    ) is False


def test_backend_callback_after_schedule_cancellation_is_stale_and_harmless():
    now, context, persistence, engine, work_order = build_runtime()
    backend = RecordingTemporalBackend(now)
    engine.rebuild_backend(backend)

    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now + timedelta(hours=2),
        key=("cancel-stale-callback", work_order.id),
    )
    context.schedules.at(command.due_at, command=command)
    assert len(backend.calls) == 1
    callback = backend.calls[0][3]

    assert engine.scheduler.cancel_pending(
        entity_type="work_order",
        entity_id=work_order.id,
        name="release",
    ) is True

    backend.now = command.due_at
    assert callback() is False
    stored = persistence.entity("work_order", work_order.id)
    assert stored is not None and stored.state == "planned"
    assert persistence.events() == ()


def test_cancel_returns_false_when_work_changes_mid_transaction():
    now, context, _persistence, engine, work_order = build_runtime()
    command = context.commands.create(
        "release",
        target=work_order,
        due_at=now + timedelta(hours=2),
        key=("cancel-mismatch", work_order.id),
    )
    scheduled = engine.scheduler.schedule(command)

    class _MismatchPersistence(MemoryPersistence):
        @contextmanager
        def transaction(self, **kwargs):
            with super().transaction(**kwargs) as uow:
                class _Proxy:
                    def __getattr__(self, name):
                        return getattr(uow, name)

                    def get_scheduled_work(self, _work_id):
                        return None

                yield _Proxy()

    mismatch = _MismatchPersistence()
    with mismatch.transaction() as uow:
        uow.save_command(command)
        uow.save_scheduled_work(scheduled)
        uow.save_entity(work_order)

    scheduler = DurableScheduler(mismatch, owner_id=OWNER_ID)
    assert scheduler.cancel(scheduled.work_id) is False
    assert mismatch.command(command.command_id) == command
    assert mismatch.scheduled_work() == (scheduled,)


def test_pending_reads_work_and_command_from_one_transaction(monkeypatch):
    """A rival commit between separate persistence reads must not fabricate an orphan."""
    now, context, persistence, _engine, work_order = build_runtime()
    command = context.commands.create(
        "release", target=work_order, due_at=now,
        key=("atomic-schedule-pending", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    work = scheduler.schedule(command)

    def forbid_split_snapshot(*args, **kwargs):
        raise AssertionError("split scheduled-work/Command read outside UnitOfWork")
    monkeypatch.setattr(persistence, "scheduled_work", forbid_split_snapshot)
    monkeypatch.setattr(persistence, "command", forbid_split_snapshot)

    assert scheduler.pending()[0].work == work
    assert scheduler.pending()[0].command == command


def test_cancel_reads_work_and_command_from_one_transaction(monkeypatch):
    now, context, persistence, _engine, work_order = build_runtime()
    command = context.commands.create(
        "release", target=work_order, due_at=now,
        key=("atomic-schedule-cancel", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    work = scheduler.schedule(command)

    def forbid_split_snapshot(*args, **kwargs):
        raise AssertionError("split cancellation snapshot outside UnitOfWork")
    monkeypatch.setattr(persistence, "scheduled_work", forbid_split_snapshot)
    monkeypatch.setattr(persistence, "command", forbid_split_snapshot)
    assert scheduler.cancel(work.work_id) is True
    assert scheduler.cancel(work.work_id) is False
    with persistence.transaction() as uow:
        assert uow.get_scheduled_work(work.work_id) is None
        assert uow.get_command(command.command_id) is None


def test_real_orphan_within_atomic_schedule_snapshot_is_rejected():
    import pytest

    now, context, persistence, _engine, work_order = build_runtime()
    command = context.commands.create(
        "release", target=work_order, due_at=now,
        key=("atomic-schedule-orphan", work_order.id),
    )
    scheduler = DurableScheduler(persistence, owner_id=OWNER_ID)
    work = scheduler.schedule(command)
    with persistence.transaction() as uow:
        uow.delete_command(command.command_id)
    with pytest.raises(RuntimeError, match="scheduled work references missing command"):
        scheduler.pending()
    with pytest.raises(RuntimeError, match="scheduled work references missing command"):
        scheduler.cancel(work.work_id)


def test_pending_reuses_active_sqlite_transaction_without_nested_begin(tmp_path):
    from sose.core.events import Command
    from sose.persistence.sqlite import SQLitePersistence
    from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

    now = datetime(2026, 1, 1, tzinfo=UTC)
    for adapter in (SQLitePersistence, SQLiteIncrementalPersistence):
        with adapter(tmp_path / f"{adapter.__name__}.sqlite") as store:
            command = Command(
                command_id=f"nested-{adapter.__name__}",
                name="release", entity_type="work_order",
                entity_id="work-1", due_at=now, owner_id=OWNER_ID,
            )
            scheduler = DurableScheduler(store, owner_id=OWNER_ID)
            scheduled = scheduler.schedule(command)
            with store.transaction() as uow:
                pending = scheduler.pending()
                assert len(pending) == 1
                assert pending[0].work == scheduled
                assert pending[0].command == command
                assert uow.get_command(command.command_id) == command


def test_rebuilt_domain_engine_never_dispatches_foreign_chart_scheduled_work():
    now, _, persistence, engine, work_order = build_runtime()
    own = engine.context.commands.create(
        "release", target=work_order, due_at=now + timedelta(hours=2),
        key=("local-mro", work_order.id),
    )
    foreign = Command(
        "external-shipment-command", "schedule_pickup", "shipment",
        "another-org-shipment", now + timedelta(hours=1),
        owner_id="other-organization",
    )
    import_patch = DurableScheduler(persistence, owner_id=OWNER_ID)
    own_work = import_patch.schedule(own)
    foreign_work = DurableScheduler(persistence, owner_id="other-organization").schedule(foreign)

    backend = RecordingTemporalBackend(now)
    assert engine.rebuild_backend(backend) == 1
    assert [entry[2] for entry in backend.calls] == [
        ("durable-work", own_work.work_id),
    ]
    at, _, _, callback = backend.calls[0]
    backend.now = at
    assert callback() is True
    assert persistence.entity("work_order", work_order.id).state == "released"
    assert persistence.command(foreign.command_id) == foreign
    assert foreign_work in persistence.scheduled_work()


def test_failed_dispatch_does_not_leak_emitted_events_into_a_retry():
    import pytest

    from tests.support.faults import FaultInjector, InjectedCrash

    _, context, persistence, engine, work_order = build_runtime()
    faults = FaultInjector()
    faults.arm("save-entity")
    engine._save_entity = faults.before("save-entity", engine._save_entity)
    command = context.commands.create("release", target=work_order, key=("retry", 1))

    with pytest.raises(InjectedCrash):
        engine.dispatch(command)
    assert context.pending_events == []

    engine.dispatch(command)

    assert [event.payload["trigger"] for event in persistence.events()] == ["release"]
