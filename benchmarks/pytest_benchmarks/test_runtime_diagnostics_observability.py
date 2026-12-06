"""Runtime diagnostics and observability: cardinality, owners, capabilities (#723).

``collect_runtime_diagnostics`` (behind ``Engine.diagnostics()``) reads every
durable record family once inside one ``read_snapshot()`` view, counts it and
checks its references. The older diagnostics benchmarks vary scheduled work,
event history and the command index; this file covers the remaining surfaces:

- ``test_diagnostics_family_cardinality`` grows one record family at a time
  (resources, stores, containers, preemptive resources, scenario state, sink
  deliveries) on memory.
- ``test_diagnostics_all_families_by_adapter`` holds every family at once on each
  local durable adapter.
- ``test_diagnostics_health`` keeps the cardinality fixed and makes a share of the
  records degraded: definition missing, command missing, sink delivery failed.
  Every adapter's unit of work refuses a record whose definition is unknown, so
  the broken references are injected into the memory state, as the
  command-index benchmark does.
- ``test_diagnostics_owner_selectivity`` keeps the store fixed and varies the
  share that belongs to the observed owner, among nine other owners.
- ``test_owner_event_count_vs_scan`` times the ``OwnerEventCount`` capability
  against the generic scan of ``events()`` that diagnostics falls back to.
- ``test_diagnostics_capability_paths`` runs diagnostics with every capability,
  with ``OwnerEventCount``/``BatchCommandExistence`` hidden, with
  ``read_snapshot()`` hidden, with none of them, and inside an already-open
  outer snapshot. Every path must take the intended branch and return the
  native result.
- ``test_read_snapshot_with_unrelated_state`` grows state diagnostics never
  counts (entities) and times opening a snapshot, and diagnostics, over it.

Timed region: one diagnostics call (or one capability call, or one snapshot
open and close). Seeding, adapter opening and the expected results are built
outside it. Every benchmark checks that the durable state read through the
public reads is unchanged afterwards: diagnostics never repair or write.
"""

from __future__ import annotations

import os
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import fields
from datetime import UTC, datetime, timedelta

import pytest

from sose.core.diagnostics import RuntimeCounts, collect_runtime_diagnostics
from sose.core.events import Command, DomainEvent
from sose.core.runtime import (
    ContainerDefinition,
    ContainerOperationIntent,
    ContainerOperationResult,
    ContainerState,
    DurableStoreItem,
    PreemptiveResourceDefinition,
    PreemptiveResourceDemand,
    PreemptiveResourceReleaseIntent,
    PreemptiveResourceReservation,
    ResourceDefinition,
    ResourceDemand,
    ResourcePreemptionResult,
    ResourceReleaseIntent,
    ResourceReservation,
    ScheduledWork,
    SimulationPosition,
    StoreDefinition,
    StoreGetRequest,
    StoreGetResult,
    StorePutIntent,
)
from sose.domain.entity import Entity
from sose.persistence.base import BatchCommandExistence, OwnerEventCount, ReadSnapshot
from sose.persistence.duckdb import DuckDBPersistence
from sose.persistence.jsonl_journal import JSONLJournalPersistence
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite import SQLitePersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence
from sose.scenarios.model import ScenarioActivation, ScenarioDecision, ScenarioRuntimeState
from sose.sinks.model import AnalyticalBatch, SinkDelivery

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
ROUNDS = 3 if QUICK else 7
FAMILY_SIZES = [20] if QUICK else [100, 1_000, 5_000]
MIX_SIZES = [5] if QUICK else [100, 1_000]
HEALTH_SIZE = 20 if QUICK else 1_000
DEGRADED_SHARES = [0.0, 1.0] if QUICK else [0.0, 0.1, 1.0]
OWNER_EVENTS = 100 if QUICK else 5_000
OWNER_WORK = 20 if QUICK else 500
OWNER_SHARES = [0.1, 1.0] if QUICK else [0.01, 0.1, 1.0]
EVENT_SIZES = [100] if QUICK else [1_000, 10_000]
CAPABILITY_SIZE = 5 if QUICK else 200
UNRELATED_ENTITIES = [0, 50] if QUICK else [0, 1_000, 10_000]

ORIGIN = datetime(2026, 12, 1, 9, tzinfo=UTC)
OWNER = "owner:observed"
FOREIGN_OWNERS = tuple(f"owner:foreign-{index}" for index in range(9))
FAMILIES = ("resources", "stores", "containers", "preemptive", "scenarios", "sinks")

RESOURCE, STORE, CONTAINER, PREEMPTIVE = (
    "diag-resource", "diag-store", "diag-container", "diag-preemptive",
)
ORPHAN = "-orphan"

ADAPTERS = {
    "memory": None,
    "sqlite-snapshot": (SQLitePersistence, ".sqlite"),
    "sqlite-incremental": (SQLiteIncrementalPersistence, ".sqlite"),
    "duckdb": (DuckDBPersistence, ".duckdb"),
    "jsonl-journal": (JSONLJournalPersistence, ".jsonl"),
}
# Quick mode is a CI smoke run: the snapshot comparisons keep one adapter whose
# snapshot is a cached reference (memory) and one that decodes the whole state.
SNAPSHOT_ADAPTERS = ["memory", "sqlite-snapshot"] if QUICK else list(ADAPTERS)
COUNT_FIELDS = tuple(field.name for field in fields(RuntimeCounts))
STATE_READS = (
    "events", "scheduled_work", "resource_definitions", "resource_demands",
    "resource_reservations", "resource_release_intents", "store_definitions",
    "store_items", "store_put_intents", "store_get_requests", "store_get_results",
    "container_definitions", "container_states", "container_operation_intents",
    "container_operation_results", "preemptive_resource_definitions",
    "preemptive_resource_demands", "preemptive_resource_reservations",
    "preemptive_resource_release_intents", "resource_preemption_results",
    "sink_deliveries", "job_states",
)


# --------------------------------------------------------------------------- adapters


def _open(adapter, directory, name="state"):
    spec = ADAPTERS[adapter]
    if spec is None:
        return MemoryPersistence()
    adapter_type, suffix = spec
    return adapter_type(directory / f"{name}{suffix}")


def _close(persistence):
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


class _Reads:
    """Delegate the plain reads only.

    Runtime-checkable Protocols look capabilities up statically on the class, so
    a delegate exposes an optional capability only when it declares the method.
    """

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _ReadsWithSnapshot(_Reads):
    """``read_snapshot()`` kept; the view it yields has no counting capability."""

    @contextmanager
    def read_snapshot(self):
        with self._inner.read_snapshot() as view:
            yield _Reads(view)


class _ReadsWithCounting(_Reads):
    """``count_events``/``missing_command_ids`` kept; no ``read_snapshot()``."""

    def count_events(self, *, owner_id):
        return self._inner.count_events(owner_id=owner_id)

    def missing_command_ids(self, command_ids):
        return self._inner.missing_command_ids(command_ids)


# --------------------------------------------------------------------------- seeding


def _name(base, index, orphans):
    return base + ORPHAN if index < orphans else base


def _seed_resources(uow, n, orphans=0):
    for index in range(n):
        name = _name(RESOURCE, index, orphans)
        uow.save_resource_demand(ResourceDemand(
            f"demand-{index}", name, 0, ORIGIN, index + 1, owner_id=OWNER))
        uow.save_resource_reservation(ResourceReservation(
            f"reservation-{index}", f"held-{index}", name, ORIGIN, index + 1, owner_id=OWNER))
        uow.save_resource_release_intent(ResourceReleaseIntent(
            f"release-{index}", f"reservation-{index}", name, ORIGIN, owner_id=OWNER))
    return {"resource_demands": n, "resource_reservations": n, "resource_release_intents": n}


def _seed_stores(uow, n, orphans=0):
    for index in range(n):
        name = _name(STORE, index, orphans)
        item = DurableStoreItem(f"item-{index}", name, index, 0, index + 1)
        uow.save_store_item(item)
        uow.save_store_put_intent(StorePutIntent(f"put-{index}", name, index, 0, ORIGIN, index + 1))
        uow.save_store_get_request(StoreGetRequest(f"get-{index}", name, ORIGIN, index + 1))
        # A completed get: its request is consumed, only the terminal result stays.
        uow.save_store_get_request(StoreGetRequest(f"got-{index}", name, ORIGIN, n + index + 1))
        uow.save_store_get_result(StoreGetResult(f"got-{index}", name, item, ORIGIN, index + 1))
        uow.delete_store_get_request(f"got-{index}")
    return {"store_items": n, "store_put_intents": n, "store_get_requests": n,
            "store_get_results": n}


def _seed_containers(uow, n, orphans=0):
    for index in range(n):
        name = _name(CONTAINER, index, orphans)
        uow.save_container_operation_intent(ContainerOperationIntent(
            f"pending-{index}", name, "put", 1.0, ORIGIN, index + 1))
        uow.save_container_operation_intent(ContainerOperationIntent(
            f"done-{index}", name, "put", 1.0, ORIGIN, n + index + 1))
        uow.save_container_operation_result(ContainerOperationResult(
            f"done-{index}", name, "put", 1.0, ORIGIN, 0.0, 1.0, index + 1))
        uow.delete_container_operation_intent(f"done-{index}")
    return {"container_operation_intents": n, "container_operation_results": n}


def _seed_preemptive(uow, n, orphans=0):
    for index in range(n):
        name = _name(PREEMPTIVE, index, orphans)
        uow.save_preemptive_resource_demand(PreemptiveResourceDemand(
            f"p-demand-{index}", name, 0, False, ORIGIN, index + 1))
        uow.save_preemptive_resource_reservation(PreemptiveResourceReservation(
            f"p-reservation-{index}", f"p-held-{index}", name, ORIGIN, 0, index + 1))
        uow.save_preemptive_resource_release_intent(PreemptiveResourceReleaseIntent(
            f"p-release-{index}", f"p-reservation-{index}", name, ORIGIN))
        uow.save_resource_preemption_result(ResourcePreemptionResult(
            f"preemption-{index}", name, f"p-displaced-{index}", f"p-victim-{index}",
            f"p-held-{index}", f"p-reservation-{index}", ORIGIN, index + 1))
    return {"preemptive_resource_demands": n, "preemptive_resource_reservations": n,
            "preemptive_resource_release_intents": n, "resource_preemption_results": n}


def _seed_scenarios(uow, n, orphans=0):
    del orphans  # scenario state has no reference that diagnostics checks
    uow.set_scenario_state(ScenarioRuntimeState(
        decisions=tuple(
            ScenarioDecision(f"attempt-{index}", "diag-scenario", True, 1.0, 0.5, "drawn",
                             f"activation-{index}")
            for index in range(n)),
        activations=tuple(
            ScenarioActivation(f"activation-{index}", "diag-scenario", ORIGIN, None, 100, (),
                               ("tick", index))
            for index in range(n)),
    ), owner_id=OWNER)
    return {"scenario_decisions": n, "scenario_activations": n}


def _seed_sinks(uow, n, orphans=0):
    for index in range(n):
        batch = AnalyticalBatch(f"batch-{index}", OWNER, "diag-domain", 1, index, ORIGIN,
                                index, index, ())
        uow.save_sink_delivery(SinkDelivery(
            f"delivery-{index}", "diag-sink", batch, attempts=int(index < orphans),
            last_error="sink unavailable" if index < orphans else None))
    return {"sink_deliveries_pending": n, "sink_deliveries_failed": orphans}


SEEDERS = {
    "resources": _seed_resources, "stores": _seed_stores, "containers": _seed_containers,
    "preemptive": _seed_preemptive, "scenarios": _seed_scenarios, "sinks": _seed_sinks,
}


def _define(uow, with_orphans=False):
    for suffix in ("", ORPHAN) if with_orphans else ("",):
        uow.save_resource_definition(ResourceDefinition(RESOURCE + suffix, 1))
        uow.save_store_definition(StoreDefinition(STORE + suffix))
        uow.save_container_definition(ContainerDefinition(CONTAINER + suffix, 1e12))
        uow.save_preemptive_resource_definition(PreemptiveResourceDefinition(
            PREEMPTIVE + suffix, 1))
    uow.save_container_state(ContainerState(CONTAINER, 0.0))


def _seed(persistence, families, n, orphans=0):
    """Write ``n`` records of every listed family; return the expected counts."""
    expected = dict.fromkeys(COUNT_FIELDS, 0)
    with persistence.transaction() as uow:
        _define(uow, with_orphans=orphans > 0)
        for family in families:
            expected.update(SEEDERS[family](uow, n, orphans))
    return RuntimeCounts(**expected)


def _replace_counts(counts, **changes):
    return RuntimeCounts(**{**{name: getattr(counts, name) for name in COUNT_FIELDS}, **changes})


def _seed_scheduled(uow, owner, count, *, start):
    for index in range(start, start + count):
        command_id = f"command-{owner}-{index}"
        uow.save_command(Command(command_id=command_id, name="diag.tick", entity_type="diag",
                                 entity_id=f"entity-{index}", due_at=ORIGIN, owner_id=owner))
        uow.save_scheduled_work(ScheduledWork(
            due_at=ORIGIN + timedelta(seconds=index), priority=0, sequence=index + 1,
            work_id=f"work-{owner}-{index}", command_id=command_id, owner_id=owner))


def _seed_events(uow, owner, count, *, start):
    for index in range(start, start + count):
        uow.append_event(DomainEvent(
            event_id=f"event-{owner}-{index}", name="diag.observed", entity_type="diag",
            entity_id=f"entity-{index}", occurred_at=ORIGIN + timedelta(seconds=index),
            tick=index, owner_id=owner))


def _split(total, share):
    """Owner-observed count, then each foreign owner's count, summing to ``total``."""
    own = round(total * share)
    rest = total - own
    per_foreign = [rest // len(FOREIGN_OWNERS)] * len(FOREIGN_OWNERS)
    for index in range(rest % len(FOREIGN_OWNERS)):
        per_foreign[index] += 1
    return own, per_foreign


def _seed_owners(persistence, *, events, work, share):
    """Interleave the observed owner with nine foreign owners in one store."""
    own_events, foreign_events = _split(events, share)
    own_work, foreign_work = _split(work, share)
    owners = ((OWNER, own_events, own_work),
              *zip(FOREIGN_OWNERS, foreign_events, foreign_work, strict=True))
    with persistence.transaction() as uow:
        for tick, (owner, owner_events, owner_work) in enumerate(owners, start=1):
            _seed_events(uow, owner, owner_events, start=0)
            _seed_scheduled(uow, owner, owner_work, start=0)
            uow.set_simulation_position(SimulationPosition(
                logical_time=ORIGIN + timedelta(hours=tick), execution_sequence=tick,
                committed_sequence=tick, logical_tick=tick), owner_id=owner)
    return own_events, own_work


# --------------------------------------------------------------------------- checks


def _state(persistence):
    """Everything diagnostics can read, through the public reads."""
    reads = tuple(getattr(persistence, name)() for name in STATE_READS)
    return reads + tuple(
        (persistence.simulation_position(owner_id=owner),
         persistence.scenario_state(owner_id=owner),
         persistence.committed_tick(owner_id=owner))
        for owner in (OWNER, *FOREIGN_OWNERS))


def _measure(benchmark, target, *, rounds=ROUNDS):
    """Time ``target``; every actual call must return the same value."""
    results = []

    def call():
        result = target()
        results.append(result)
        return result

    benchmark.pedantic(call, rounds=rounds, iterations=1, warmup_rounds=0)
    assert results, "pytest-benchmark made no call"
    assert all(result == results[0] for result in results)
    benchmark.extra_info["calls"] = len(results)
    return results[0]


def _record(benchmark, adapter, region, **cardinalities):
    benchmark.extra_info.update({
        "benchmark_mode": MODE,
        "persistence_adapter": adapter,
        "timed_region": region,
        **cardinalities,
    })


def _diagnose(persistence):
    return lambda: collect_runtime_diagnostics(persistence, owner_id=OWNER)


def _whole_counts(diagnostics):
    """The owner's counts plus the unattributed ones (#857): the whole snapshot."""
    return RuntimeCounts(**{
        name: getattr(diagnostics.counts, name) + getattr(diagnostics.unattributed.counts, name)
        for name in COUNT_FIELDS})


def _whole_issues(diagnostics):
    return (*diagnostics.issues, *diagnostics.unattributed.issues)


def _whole_healthy(diagnostics):
    return diagnostics.healthy and diagnostics.unattributed.healthy


# --------------------------------------------------------------------------- benchmarks


@pytest.mark.parametrize("records", FAMILY_SIZES, ids=lambda n: f"{n}-records")
@pytest.mark.parametrize("family", FAMILIES)
def test_diagnostics_family_cardinality(benchmark, family, records):
    persistence = MemoryPersistence()
    expected = _seed(persistence, (family,), records)
    before = _state(persistence)

    diagnostics = _measure(benchmark, _diagnose(persistence))

    assert _whole_counts(diagnostics) == expected
    assert _whole_healthy(diagnostics)
    assert _state(persistence) == before
    _record(benchmark, "memory", "collect_runtime_diagnostics", family=family,
            records_per_kind=records,
            records_counted=sum(getattr(expected, name) for name in COUNT_FIELDS))


@pytest.mark.parametrize("records", MIX_SIZES, ids=lambda n: f"{n}-per-kind")
@pytest.mark.parametrize("adapter", list(ADAPTERS))
def test_diagnostics_all_families_by_adapter(benchmark, tmp_path, adapter, records):
    persistence = _open(adapter, tmp_path)
    try:
        failed = records // 2
        expected = _seed(persistence, tuple(f for f in FAMILIES if f != "sinks"), records)
        # Half of the sink deliveries failed: the only degraded state every
        # adapter accepts through its unit of work.
        with persistence.transaction() as uow:
            sink_counts = _seed_sinks(uow, records, failed)
        expected = _replace_counts(expected, **sink_counts)
        before = _state(persistence)

        diagnostics = _measure(benchmark, _diagnose(persistence))

        assert _whole_counts(diagnostics) == expected
        assert Counter(issue.code for issue in _whole_issues(diagnostics)) == (
            Counter({"sink.delivery_failed": failed}) if failed else Counter())
        assert _state(persistence) == before
        _record(benchmark, adapter, "collect_runtime_diagnostics",
                families=len(FAMILIES), records_per_kind=records,
                records_counted=sum(getattr(expected, name) for name in COUNT_FIELDS))
    finally:
        _close(persistence)


def _break_references(persistence, orphans):
    """Drop the orphan definitions and some commands: states no UoW would write."""
    state = persistence._state
    if not orphans:
        return
    for collection, name in (
        (state.resource_definitions, RESOURCE), (state.store_definitions, STORE),
        (state.container_definitions, CONTAINER),
        (state.preemptive_resource_definitions, PREEMPTIVE),
    ):
        del collection[name + ORPHAN]
    for index in range(orphans):
        del state.commands[f"command-{OWNER}-{index}"]


@pytest.mark.parametrize("share", DEGRADED_SHARES, ids=lambda s: f"{s:.0%}-degraded")
def test_diagnostics_health(benchmark, share):
    persistence = MemoryPersistence()
    orphans = round(HEALTH_SIZE * share)
    expected = _seed(persistence, FAMILIES, HEALTH_SIZE, orphans=orphans)
    with persistence.transaction() as uow:
        _seed_scheduled(uow, OWNER, HEALTH_SIZE, start=0)
    _break_references(persistence, orphans)
    expected = _replace_counts(expected, scheduled_work=HEALTH_SIZE)
    expected_issues = Counter({
        "scheduled.command_missing": orphans,
        "resource.definition_missing": 3 * orphans,
        "store.definition_missing": 4 * orphans,
        "container.definition_missing": 2 * orphans,
        "preemptive.definition_missing": 3 * orphans,
        "sink.delivery_failed": orphans,
    })
    before = _state(persistence)

    diagnostics = _measure(benchmark, _diagnose(persistence))

    assert _whole_counts(diagnostics) == expected
    assert Counter(issue.code for issue in _whole_issues(diagnostics)) == +expected_issues
    assert _whole_healthy(diagnostics) is (orphans == 0)
    assert _state(persistence) == before
    _record(benchmark, "memory", "collect_runtime_diagnostics",
            records_per_kind=HEALTH_SIZE, degraded_share=share,
            degraded_per_kind=orphans, issues=len(_whole_issues(diagnostics)))


@pytest.mark.parametrize("share", OWNER_SHARES, ids=lambda s: f"{s:.0%}-owned")
@pytest.mark.parametrize("adapter", ["memory", "sqlite-incremental"])
def test_diagnostics_owner_selectivity(benchmark, tmp_path, adapter, share):
    persistence = _open(adapter, tmp_path)
    try:
        own_events, own_work = _seed_owners(
            persistence, events=OWNER_EVENTS, work=OWNER_WORK, share=share)
        owner_position = persistence.simulation_position(owner_id=OWNER)
        before = _state(persistence)

        diagnostics = _measure(benchmark, _diagnose(persistence))

        # Owner-scoped surfaces: no foreign event, work item or position leaks in.
        assert diagnostics.counts.events == own_events
        assert diagnostics.counts.scheduled_work == own_work
        assert diagnostics.position == owner_position
        assert diagnostics.position.logical_tick == 1
        assert diagnostics.healthy
        assert _state(persistence) == before
        _record(benchmark, adapter, "collect_runtime_diagnostics",
                total_events=OWNER_EVENTS, total_scheduled_work=OWNER_WORK,
                owners=1 + len(FOREIGN_OWNERS), owner_share=share,
                owner_events=own_events, owner_scheduled_work=own_work)
    finally:
        _close(persistence)


@pytest.fixture(scope="module")
def event_stores(tmp_path_factory):
    """One seeded store per (adapter, events), shared by both counting methods."""
    opened = {}

    def get(adapter, events):
        key = (adapter, events)
        if key not in opened:
            persistence = _open(adapter, tmp_path_factory.mktemp("events"))
            own, _ = _seed_owners(persistence, events=events, work=0, share=0.1)
            opened[key] = (persistence, own)
        return opened[key]

    yield get
    for persistence, _ in opened.values():
        _close(persistence)


COUNTERS = {
    "owner-event-count": lambda store: store.count_events(owner_id=OWNER),
    "events-scan": lambda store: sum(event.owner_id == OWNER for event in store.events()),
}


@pytest.mark.parametrize("method", list(COUNTERS))
@pytest.mark.parametrize("events", EVENT_SIZES, ids=lambda n: f"{n}-events")
@pytest.mark.parametrize("adapter", list(ADAPTERS))
def test_owner_event_count_vs_scan(benchmark, event_stores, adapter, events, method):
    persistence, own_events = event_stores(adapter, events)
    count = COUNTERS[method]
    before = _state(persistence)

    counted = _measure(benchmark, lambda: count(persistence))

    assert counted == own_events
    assert _state(persistence) == before
    _record(benchmark, adapter, method, total_events=events, owner_events=own_events,
            owners=1 + len(FOREIGN_OWNERS))


# path -> (wrapper, expected (read snapshot, owner event count + batch lookup))
CAPABILITY_PATHS = {
    "native": (lambda persistence: persistence, (True, True)),
    "generic-event-and-command-scan": (_ReadsWithSnapshot, (True, False)),
    "without-read-snapshot": (_ReadsWithCounting, (False, True)),
    "no-optional-capability": (_Reads, (False, False)),
    "inside-open-snapshot": (lambda persistence: persistence, (True, True)),
}


def _capabilities(observed):
    """The branches ``collect_runtime_diagnostics`` takes for ``observed``."""
    if not isinstance(observed, ReadSnapshot):
        return False, _counts(observed)
    with observed.read_snapshot() as view:
        return True, _counts(view)


def _counts(persistence):
    return (isinstance(persistence, OwnerEventCount)
            and isinstance(persistence, BatchCommandExistence))


@pytest.mark.parametrize("path", list(CAPABILITY_PATHS))
@pytest.mark.parametrize("adapter", SNAPSHOT_ADAPTERS)
def test_diagnostics_capability_paths(benchmark, tmp_path, adapter, path):
    persistence = _open(adapter, tmp_path)
    try:
        _seed(persistence, FAMILIES, CAPABILITY_SIZE)
        _seed_owners(persistence, events=10 * CAPABILITY_SIZE, work=CAPABILITY_SIZE, share=0.1)
        native = collect_runtime_diagnostics(persistence, owner_id=OWNER)
        before = _state(persistence)
        wrap, expected_branches = CAPABILITY_PATHS[path]
        observed = wrap(persistence)
        assert _capabilities(observed) == expected_branches
        with ExitStack() as stack:
            if path == "inside-open-snapshot":
                # Diagnostics reuse the caller's view instead of opening another.
                stack.enter_context(persistence.read_snapshot())

            diagnostics = _measure(benchmark, _diagnose(observed))

        assert diagnostics == native
        assert _state(persistence) == before
        _record(benchmark, adapter, "collect_runtime_diagnostics", path=path,
                read_snapshot=expected_branches[0], owner_event_count=expected_branches[1],
                records_per_kind=CAPABILITY_SIZE, total_events=10 * CAPABILITY_SIZE,
                owner_events=native.counts.events, owners=1 + len(FOREIGN_OWNERS))
    finally:
        _close(persistence)


def _open_snapshot(persistence):
    with persistence.read_snapshot() as view:
        return len(view.resource_demands())


@pytest.mark.parametrize("target", ["read-snapshot", "diagnostics"])
@pytest.mark.parametrize("entities", UNRELATED_ENTITIES, ids=lambda n: f"{n}-entities")
@pytest.mark.parametrize("adapter", SNAPSHOT_ADAPTERS)
def test_read_snapshot_with_unrelated_state(benchmark, tmp_path, adapter, entities, target):
    persistence = _open(adapter, tmp_path)
    try:
        expected = _seed(persistence, FAMILIES, CAPABILITY_SIZE)
        with persistence.transaction() as uow:
            for index in range(entities):
                uow.save_entity(Entity(id=f"unrelated-{index}", entity_type="diag.unrelated",
                                       state="idle", attributes={"index": index}))
        before = _state(persistence)

        if target == "read-snapshot":
            observed = _measure(benchmark, lambda: _open_snapshot(persistence))
            assert observed == expected.resource_demands
        else:
            observed = _measure(benchmark, _diagnose(persistence))
            assert _whole_counts(observed) == expected
        assert _state(persistence) == before
        _record(benchmark, adapter,
                "read_snapshot" if target == "read-snapshot" else "collect_runtime_diagnostics",
                unrelated_entities=entities, records_per_kind=CAPABILITY_SIZE)
    finally:
        _close(persistence)
