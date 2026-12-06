"""Analytical sink outbox: prepare, deliver, flush, retries and replay (#726, #610 P1).

The outbox (``sose.sinks.outbox.SinkOutbox``) turns the committed event history
into deterministic ``AnalyticalBatch`` deliveries per (job, sink): ``prepare``
reads the sink checkpoint and *every* durable event, then persists one pending
delivery covering the events after the checkpoint; ``deliver`` publishes it and
commits the checkpoint; ``flush`` is ``prepare`` followed by ``deliver``.

Sinks here are deterministic in-process stubs, idempotent by ``batch_id`` like
the real adapters must be, so no I/O or network is timed. The JSONL reference
sink, the warehouse statement builders and PostgreSQL are measured separately
in ``test_sink_adapters.py``.

Seeding (events, checkpoints, pending backlog) happens before timing or in
``pedantic(setup=...)``. Timed regions (``pedantic(iterations=1)``):

- ``prepare``: one ``prepare`` that persists a new delivery of ``batch`` events
  behind a history of ``history`` events. The setup removes the delivery the
  previous round created, so every round takes the same path.
- ``deliver``: one ``deliver`` of a delivery of ``batch`` events with
  ``payload_fields`` payload fields per event, prepared in the untimed setup.
- ``flush``: one ``flush`` per binding for ``sinks`` bindings of the same job
  (what ``JobRunner.flush_sinks`` does), after the setup appended ``batch`` events.
- ``backlog``: one ``flush`` while ``backlog`` pending deliveries of other jobs
  wait in the same store.
- ``failed-delivery`` / ``retry``: one failed ``deliver`` (the sink raises before storing;
  the attempt is recorded, the checkpoint stays), and one successful retry of a
  delivery that already failed ``FAILED_ATTEMPTS`` times.
- ``crash-replay``: the sink stored the batch, then the process died before the
  outbox committed the checkpoint. The setup reopens the store (SQLite) and the
  timed recovery ``flush`` publishes the same ``batch_id`` again; the sink must
  keep it once.
- ``workload``: ``cycles`` ticks on a fresh store, each appending
  ``EVENTS_PER_CYCLE`` events and flushing every binding the way
  ``JobRunner.flush_sinks`` does (a failing binding is reported, not raised),
  then draining. Event appends are inside the timed region. Delivered, retried,
  failed and replayed counts and transactions go to ``extra_info`` and are
  asserted.

Every case records its adapter and cardinalities in ``extra_info``; the JSON
report also carries the commit SHA (``commit_info``) and the runtime and machine
(``machine_info``).
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import count

import pytest

from sose.core.events import DomainEvent
from sose.jobs.model import SimulationJobState
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.sinks.base import SinkBinding
from sose.sinks.model import AnalyticalBatch, SinkCheckpoint, SinkDelivery
from sose.sinks.outbox import SinkOutbox

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
HISTORY = [100, 1_000] if QUICK else [100, 1_000, 10_000]
BATCH = [1, 100] if QUICK else [1, 100, 1_000]
PAYLOAD_FIELDS = [1, 32]
SINKS = [1, 4] if QUICK else [1, 4, 16]
BACKLOG = [10, 100] if QUICK else [100, 1_000]
CYCLES = 24 if QUICK else 96
ROUNDS = 3 if QUICK else 5
TAIL = 10  # events after the checkpoint when the history is the dimension
EVENTS_PER_CYCLE = 5
FAILED_ATTEMPTS = 3
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
OWNER = "sink-outbox-benchmark"
JOB = "job-benchmark"

ADAPTERS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite-incremental", id="sqlite-incremental"),
]

# name: (sinks, fail every k-th publish call per sink, the sink stored the batch first)
PROFILES = {
    "healthy": (1, 0, False),
    "fanout-4": (4, 0, False),
    "publish-fails-every-3rd": (1, 3, False),
    "ack-lost-every-3rd": (1, 3, True),
}


class SinkUnavailable(RuntimeError):
    """The stub sink refused the batch; nothing was stored."""


class AckLost(RuntimeError):
    """The stub sink stored the batch but the acknowledgement never came back."""


class StubSink:
    """Deterministic in-process sink, idempotent by ``batch_id``.

    ``fail_every=k`` makes every k-th ``publish`` call raise: before storing
    (``SinkUnavailable``), or after storing when ``lose_ack`` is set (``AckLost``).
    """

    def __init__(self, *, fail_every: int = 0, lose_ack: bool = False) -> None:
        self.fail_every = fail_every
        self.lose_ack = lose_ack
        self.batches: dict[str, tuple[int, int]] = {}
        self.calls = 0
        self.failed = 0
        self.replayed = 0

    def publish(self, batch: AnalyticalBatch) -> None:
        self.calls += 1
        failing = bool(self.fail_every) and self.calls % self.fail_every == 0
        if failing and not self.lose_ack:
            self.failed += 1
            raise SinkUnavailable("warehouse unavailable")
        if batch.batch_id in self.batches:
            self.replayed += 1
        else:
            self.batches[batch.batch_id] = (batch.from_event_offset, batch.to_event_offset)
        if failing:
            self.failed += 1
            raise AckLost("acknowledgement lost")


def _open(adapter, tmp_path):
    if adapter == "memory":
        return MemoryPersistence()
    return SQLiteIncrementalPersistence(tmp_path / "outbox.sqlite3")


def _close(persistence) -> None:
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


@contextmanager
def _store(adapter, tmp_path):
    persistence = _open(adapter, tmp_path)
    try:
        yield persistence
    finally:
        _close(persistence)


def _state(job_id: str = JOB) -> SimulationJobState:
    return SimulationJobState(
        job_id=job_id, domain_name="benchmark", config_json="{}", config_revision=1,
        status="ready", initialized=True, logical_time=NOW, next_tick=1, run_count=1,
    )


def _event(ordinal: int, fields: int = 1) -> DomainEvent:
    return DomainEvent(
        owner_id=OWNER, event_id=f"event-{ordinal:07d}", name="changed",
        entity_type="benchmark", entity_id=f"entity-{ordinal % 16}", occurred_at=NOW,
        tick=ordinal, payload={f"field_{index:02d}": ordinal + index for index in range(fields)},
    )


def _append(persistence, start: int, size: int, fields: int = 1) -> int:
    with persistence.transaction() as uow:
        for ordinal in range(start, start + size):
            uow.append_event(_event(ordinal, fields))
    return start + size


def _checkpoint(persistence, offset: int, sink_name: str = "sink-0") -> None:
    with persistence.transaction() as uow:
        uow.save_sink_checkpoint(
            SinkCheckpoint(job_id=JOB, sink_name=sink_name, event_offset=offset),
        )


def _offset(persistence, sink_name: str = "sink-0", job_id: str = JOB) -> int:
    checkpoint = persistence.sink_checkpoint(job_id, sink_name)
    return 0 if checkpoint is None else checkpoint.event_offset


def _pending(persistence, sink_name: str = "sink-0", job_id: str = JOB):
    return SinkOutbox(persistence).pending(job_id=job_id, sink_name=sink_name)


def _drop(persistence, delivery_id: str) -> None:
    with persistence.transaction() as uow:
        uow.delete_sink_delivery(delivery_id)


def _record(benchmark, adapter, **cardinalities) -> None:
    benchmark.extra_info["persistence_adapter"] = adapter
    benchmark.extra_info["sink"] = "in-process idempotent stub"
    benchmark.extra_info.update(cardinalities)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("offset", ["tail", "from-zero"])
@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-events")
def test_prepare(benchmark, tmp_path, adapter, offset, history):
    """``prepare`` of a new delivery; the checkpoint leaves ``TAIL`` events or none."""
    with _store(adapter, tmp_path) as persistence:
        _append(persistence, 0, history)
        start = history - TAIL if offset == "tail" else 0
        _checkpoint(persistence, start)
        outbox = SinkOutbox(persistence)
        prepared = []

        def drop_previous():
            for delivery in prepared[-1:]:
                _drop(persistence, delivery.delivery_id)

        benchmark.pedantic(
            lambda: prepared.append(outbox.prepare(_state(), sink_name="sink-0")),
            setup=drop_previous, rounds=ROUNDS, iterations=1,
        )
        # `--benchmark-disable` runs the target once; assert on the calls that ran.
        assert prepared
        assert len({delivery.delivery_id for delivery in prepared}) == 1
        delivery = prepared[-1]
        assert delivery.status == "pending" and delivery.attempts == 0
        assert (delivery.batch.from_event_offset, delivery.batch.to_event_offset) == (
            start, history,
        )
        assert len(delivery.batch.events) == history - start
        assert _pending(persistence) == (delivery,)
        assert _offset(persistence) == start
    _record(benchmark, adapter, history_events=history, checkpoint_offset=start,
            batch_events=history - start, prepares=len(prepared))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("fields", PAYLOAD_FIELDS, ids=lambda n: f"{n}-fields")
@pytest.mark.parametrize("batch", BATCH, ids=lambda size: f"{size}-events")
def test_deliver(benchmark, tmp_path, adapter, fields, batch):
    """``deliver`` of a batch prepared in the untimed setup; commits the checkpoint."""
    with _store(adapter, tmp_path) as persistence:
        outbox = SinkOutbox(persistence)
        sink = StubSink()
        binding = SinkBinding("sink-0", sink)
        appended = [0]
        delivered = []

        def prepare_next():
            appended[0] = _append(persistence, appended[0], batch, fields)
            return (binding, outbox.prepare(_state(), sink_name="sink-0")), {}

        benchmark.pedantic(
            lambda b, d: delivered.append(outbox.deliver(b, d)),
            setup=prepare_next, rounds=ROUNDS, iterations=1,
        )
        assert delivered
        assert all(d.status == "delivered" and d.attempts == 1 for d in delivered)
        assert [len(d.batch.events) for d in delivered] == [batch] * len(delivered)
        assert sink.calls == len(delivered) == len(sink.batches)
        assert sink.failed == sink.replayed == 0
        assert _offset(persistence) == appended[0] == batch * len(delivered)
        assert _pending(persistence) == ()
    _record(benchmark, adapter, batch_events=batch, payload_fields=fields,
            deliveries=len(delivered))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("sinks", SINKS, ids=lambda n: f"{n}-sinks")
@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-events")
def test_flush(benchmark, tmp_path, adapter, sinks, history):
    """One ``flush`` per binding of ``TAIL`` new events behind ``history`` delivered ones."""
    with _store(adapter, tmp_path) as persistence:
        appended = [_append(persistence, 0, history)]
        names = [f"sink-{index}" for index in range(sinks)]
        for name in names:
            _checkpoint(persistence, history, name)
        bindings = [SinkBinding(name, StubSink()) for name in names]
        outbox = SinkOutbox(persistence)
        rounds = []

        def append_tail():
            appended[0] = _append(persistence, appended[0], TAIL)

        def flush_all():
            rounds.append([outbox.flush(binding, _state()) for binding in bindings])

        benchmark.pedantic(flush_all, setup=append_tail, rounds=ROUNDS, iterations=1)
        assert rounds
        for results in rounds:
            assert all(d.status == "delivered" and len(d.batch.events) == TAIL for d in results)
        for binding in bindings:
            assert binding.sink.calls == len(binding.sink.batches) == len(rounds)
            assert _offset(persistence, binding.name) == appended[0]
            assert _pending(persistence, binding.name) == ()
        assert appended[0] == history + TAIL * len(rounds)
    _record(benchmark, adapter, history_events=history, sinks=sinks, batch_events=TAIL,
            flushes=len(rounds) * sinks)


def _backlog_delivery(index: int) -> SinkDelivery:
    batch = AnalyticalBatch(
        batch_id=f"backlog-batch-{index:06d}", job_id=f"job-other-{index:06d}",
        domain_name="benchmark", config_revision=1, logical_tick=1, logical_time=NOW,
        from_event_offset=0, to_event_offset=0, events=(),
    )
    return SinkDelivery(delivery_id=f"backlog-{index:06d}", sink_name="sink-0", batch=batch)


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", BACKLOG, ids=lambda size: f"{size}-pending")
def test_flush_beside_pending_backlog(benchmark, tmp_path, adapter, backlog):
    """One ``flush`` of this job while ``backlog`` other jobs' deliveries are pending."""
    with _store(adapter, tmp_path) as persistence:
        with persistence.transaction() as uow:
            for index in range(backlog):
                uow.save_sink_delivery(_backlog_delivery(index))
        appended = [0]
        sink = StubSink()
        binding = SinkBinding("sink-0", sink)
        outbox = SinkOutbox(persistence)
        delivered = []

        def append_tail():
            appended[0] = _append(persistence, appended[0], TAIL)

        benchmark.pedantic(
            lambda: delivered.append(outbox.flush(binding, _state())),
            setup=append_tail, rounds=ROUNDS, iterations=1,
        )
        assert delivered
        assert all(d.status == "delivered" and d.batch.job_id == JOB for d in delivered)
        assert sink.calls == len(sink.batches) == len(delivered)
        assert _offset(persistence) == appended[0]
        others = [d for d in persistence.sink_deliveries() if d.batch.job_id != JOB]
        assert len(others) == backlog
        assert {(d.status, d.attempts) for d in others} == {("pending", 0)}
    _record(benchmark, adapter, pending_backlog=backlog, batch_events=TAIL,
            flushes=len(delivered))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("batch", BATCH, ids=lambda size: f"{size}-events")
def test_failed_delivery(benchmark, tmp_path, adapter, batch):
    """A ``deliver`` the sink refuses: the attempt is recorded, the checkpoint stays."""
    with _store(adapter, tmp_path) as persistence:
        outbox = SinkOutbox(persistence)
        sink = StubSink(fail_every=1)
        binding = SinkBinding("sink-0", sink)
        appended = [0]
        failed = []
        settled = []

        def settle():
            """Check the last failed round, then retire its delivery (untimed)."""
            for delivery in failed[len(settled):]:
                settled.append((_pending(persistence)[0], _offset(persistence)))
                _drop(persistence, delivery.delivery_id)
                _checkpoint(persistence, delivery.batch.to_event_offset)

        def fresh_delivery():
            settle()
            appended[0] = _append(persistence, appended[0], batch)
            return (outbox.prepare(_state(), sink_name="sink-0"),), {}

        def deliver(delivery):
            try:
                outbox.deliver(binding, delivery)
            except SinkUnavailable:
                failed.append(delivery)

        benchmark.pedantic(deliver, setup=fresh_delivery, rounds=ROUNDS, iterations=1)
        settle()
        assert settled
        for delivery, offset in settled:
            assert (delivery.status, delivery.attempts) == ("pending", 1)
            assert delivery.last_error == "SinkUnavailable: warehouse unavailable"
            assert offset == delivery.batch.from_event_offset  # the checkpoint stayed
        assert sink.failed == sink.calls == len(settled)
        assert sink.batches == {}
        assert _pending(persistence) == ()
    _record(benchmark, adapter, batch_events=batch, failed_attempts=len(settled))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("batch", BATCH, ids=lambda size: f"{size}-events")
def test_retry_after_failures(benchmark, tmp_path, adapter, batch):
    """The successful ``deliver`` of a delivery that failed ``FAILED_ATTEMPTS`` times."""
    with _store(adapter, tmp_path) as persistence:
        outbox = SinkOutbox(persistence)
        failing = SinkBinding("sink-0", StubSink(fail_every=1))
        healthy = SinkBinding("sink-0", StubSink())
        appended = [0]
        retried = []

        def failed_delivery():
            appended[0] = _append(persistence, appended[0], batch)
            delivery = outbox.prepare(_state(), sink_name="sink-0")
            for _ in range(FAILED_ATTEMPTS):
                with pytest.raises(SinkUnavailable):
                    outbox.deliver(failing, delivery)
                delivery = _pending(persistence)[0]
            return (delivery,), {}

        benchmark.pedantic(
            lambda delivery: retried.append(outbox.deliver(healthy, delivery)),
            setup=failed_delivery, rounds=ROUNDS, iterations=1,
        )
        assert retried
        assert all(d.status == "delivered" and d.last_error is None for d in retried)
        assert {d.attempts for d in retried} == {FAILED_ATTEMPTS + 1}
        assert healthy.sink.calls == len(healthy.sink.batches) == len(retried)
        assert failing.sink.failed == failing.sink.calls == FAILED_ATTEMPTS * len(retried)
        assert _offset(persistence) == appended[0] == batch * len(retried)
        assert _pending(persistence) == ()
    _record(benchmark, adapter, batch_events=batch, prior_failed_attempts=FAILED_ATTEMPTS,
            retries=len(retried))


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("history", HISTORY, ids=lambda size: f"{size}-events")
def test_crash_between_publish_and_ack(benchmark, tmp_path, adapter, history):
    """Recovery ``flush`` after the sink stored a batch whose checkpoint never committed."""
    stores = [_open(adapter, tmp_path)]
    try:
        appended = [_append(stores[0], 0, history)]
        _checkpoint(stores[0], history)
        sink = StubSink()
        binding = SinkBinding("sink-0", sink)
        recovered = []
        crashed = []

        def publish_then_crash():
            appended[0] = _append(stores[-1], appended[0], TAIL)
            delivery = SinkOutbox(stores[-1]).prepare(_state(), sink_name="sink-0")
            sink.publish(delivery.batch)  # stored at the sink, never acknowledged
            crashed.append(delivery.batch.batch_id)
            if adapter != "memory":  # restart: the process memory is gone
                _close(stores[-1])
                stores.append(_open(adapter, tmp_path))
            return (SinkOutbox(stores[-1]),), {}

        benchmark.pedantic(
            lambda outbox: recovered.append(outbox.flush(binding, _state())),
            setup=publish_then_crash, rounds=ROUNDS, iterations=1,
        )
        assert recovered
        assert [d.batch.batch_id for d in recovered] == crashed
        assert all(d.status == "delivered" and d.attempts == 1 for d in recovered)
        assert sink.calls == 2 * len(recovered)
        assert sink.replayed == len(recovered) == len(sink.batches)
        assert _offset(stores[-1]) == appended[0] == history + TAIL * len(recovered)
        assert _pending(stores[-1]) == ()
    finally:
        _close(stores[-1])
    _record(benchmark, adapter, history_events=history, batch_events=TAIL,
            replays=len(recovered), restarts=len(stores) - 1)


def _count_transactions(persistence):
    calls = count()
    transaction = persistence.transaction

    def counted(*args, **kwargs):
        next(calls)
        return transaction(*args, **kwargs)

    persistence.transaction = counted
    return calls


def _flush_sinks(outbox, bindings, delivered) -> None:
    """``JobRunner.flush_sinks``: a binding failure is reported, not raised."""
    for binding in bindings:
        try:
            delivery = outbox.flush(binding, _state())
        except (SinkUnavailable, AckLost):
            continue
        if delivery is not None:
            delivered.append(delivery)


def _run_workload(persistence, bindings):
    calls = _count_transactions(persistence)
    outbox = SinkOutbox(persistence)
    appended = 0
    delivered = []
    for _ in range(CYCLES):
        appended = _append(persistence, appended, EVENTS_PER_CYCLE)
        _flush_sinks(outbox, bindings, delivered)
    while any(outbox.pending(job_id=JOB, sink_name=b.name) for b in bindings):
        _flush_sinks(outbox, bindings, delivered)
    return appended, delivered, next(calls)


@pytest.mark.parametrize("profile", PROFILES)
def test_flush_workload(benchmark, profile):
    """``CYCLES`` ticks of appends and ``flush_sinks`` on a fresh memory store, then drain."""
    sinks, fail_every, lose_ack = PROFILES[profile]
    runs = []

    def fresh():
        bindings = [
            SinkBinding(f"sink-{index}", StubSink(fail_every=fail_every, lose_ack=lose_ack))
            for index in range(sinks)
        ]
        return (MemoryPersistence(), bindings), {}

    def workload(persistence, bindings):
        runs.append((persistence, bindings, *_run_workload(persistence, bindings)))

    benchmark.pedantic(workload, setup=fresh, rounds=ROUNDS, iterations=1)
    assert runs
    persistence, bindings, appended, deliveries, transactions = runs[-1]
    assert appended == CYCLES * EVENTS_PER_CYCLE
    assert {d.status for d in deliveries} == {"delivered"}
    delivered = len(deliveries)
    retried = sum(d.attempts > 1 for d in deliveries)
    failed = replayed = 0
    for binding in bindings:
        stub = binding.sink
        ranges = sorted(stub.batches.values())
        # Every event reaches the sink exactly once, in contiguous batches.
        assert [start for start, _ in ranges] == [0] + [end for _, end in ranges[:-1]]
        assert ranges[-1][1] == appended
        own = [d for d in deliveries if d.sink_name == binding.name]
        assert sorted(d.batch.batch_id for d in own) == sorted(stub.batches)
        # Each publish call stored a batch, replayed one, or failed before storing.
        assert stub.calls == len(stub.batches) + stub.replayed + (0 if lose_ack else stub.failed)
        assert stub.calls == sum(d.attempts for d in own)  # every attempt is recorded
        assert stub.replayed == (stub.failed if lose_ack else 0)
        assert _offset(persistence, binding.name) == appended
        assert _pending(persistence, binding.name) == ()
        failed += stub.failed
        replayed += stub.replayed
    # Every failure is retried once: the next publish call succeeds.
    assert retried == failed
    if fail_every:
        assert failed > 0
    else:
        assert failed == 0 and delivered == sinks * CYCLES
    # One transaction per append, per prepared batch, per checkpoint and per failure.
    assert transactions == CYCLES + 2 * delivered + failed
    benchmark.extra_info.update(
        persistence_adapter="memory", sink="in-process idempotent stub", profile=profile,
        sinks=sinks, cycles=CYCLES, events_per_cycle=EVENTS_PER_CYCLE,
        fail_every=fail_every, ack_lost=lose_ack, delivered=delivered,
        failed_attempts=failed, retried=retried, replayed=replayed,
        transactions=transactions, transactions_per_delivery=transactions / delivered,
    )
