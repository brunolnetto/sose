"""Domain Warehouse and entity projection (#725, #610 P1).

Three warehouse adapters run the same deterministic workloads:
``MemoryDomainWarehouse``, ``SQLiteDomainWarehouse`` (a WAL file under
``tmp_path``) and ``PostgresDomainWarehouse``. PostgreSQL is opt-in: its cases
run only when ``SOSE_BENCHMARK_POSTGRES_DSN`` names a database in a controlled
environment and are skipped otherwise. Its numbers include the round trips to
that server, so compare it with the local adapters with that in mind. Every
PostgreSQL warehouse gets its own namespace, dropped after the test.

The Engine OLTP side (the pending ``DomainDelivery`` backlog) is always a
``MemoryPersistence``, so the adapter is the only thing that changes between
the rows of a comparison. Warehouse state is seeded through ``apply`` itself,
with the mutation identities the Engine derives
(``deterministic_id("domain-entity-version", type, id, version)``); deliveries
are written with ``save_domain_delivery`` in one transaction. Seeding is outside
the timed region.

Timed regions (``pedantic(iterations=1)``):

- ``apply``: one ``DomainWarehouse.apply`` over ``entities`` entities seeded at
  version 2, per outcome: first application of a new entity, the next version
  of an existing one (monotonic), an identical replay of a recorded mutation, a
  superseded older version under a new identity, and the two conflicts (a
  recorded identity with a different payload, the current version with a
  different payload). Each round's mutation is built in the untimed setup. The
  result (or the rejection) of every call is asserted, and so is the final
  entity state: a conflict or a superseded version must leave it untouched.
- ``lookup``: one point read, either straight from the warehouse or through
  ``WarehouseBackedEntityStore`` (the Engine's read-your-writes view), which
  also scans the ``backlog`` pending deliveries. Pending deliveries carry
  version 2 of the first ``backlog`` entities, so the view must return the
  pending version for those and the warehouse version for the others.
- ``enumeration``: ``warehouse.entities()``, or ``DomainPersistence.entities()``
  which merges the warehouse with the pending backlog; the number of entities
  and of pending versions it returns are asserted.
- ``flush``: ``DomainMutationOutbox.flush()`` over a fresh backlog of ``backlog``
  deliveries built in the untimed setup: a quarter first applications, a
  quarter next versions, a quarter already applied before a crash (replayed)
  and a quarter superseded by a newer warehouse version. The warehouse is
  wrapped to count each ``apply`` result; the counts, the empty backlog and
  every final version are asserted.

Every case records the adapter, mode and cardinalities in ``extra_info``; the
JSON report also carries the commit SHA (``commit_info``) and the runtime and
machine (``machine_info``).
"""
from __future__ import annotations

import os
from collections import Counter
from datetime import UTC, datetime
from itertools import count
from uuid import uuid4

import pytest

from sose.core.identity import deterministic_id
from sose.domain.delivery import DomainDelivery
from sose.domain.entity import Entity
from sose.domain.entity_store import WarehouseBackedEntityStore
from sose.domain.outbox import DomainMutationOutbox
from sose.domain.sqlite import SQLiteDomainWarehouse
from sose.domain.storage import DomainPersistence
from sose.domain.warehouse import DomainApplyResult, DomainMutation, MemoryDomainWarehouse
from sose.persistence.memory import MemoryPersistence

MODE = os.getenv("SOSE_BENCHMARK_MODE", "full")
QUICK = MODE == "quick"
DSN = os.getenv("SOSE_BENCHMARK_POSTGRES_DSN", "")
ENTITIES = [100, 1_000] if QUICK else [100, 1_000, 10_000]
BACKLOG = [0, 100] if QUICK else [0, 100, 1_000]
FLUSH_BACKLOG = [40, 400] if QUICK else [400, 4_000]
ROUNDS = 3 if QUICK else 7
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
ENTITY_TYPE = "work_order"

ADAPTERS = [
    pytest.param("memory", id="memory"),
    pytest.param("sqlite", id="sqlite"),
    pytest.param("postgres", id="postgres", marks=pytest.mark.skipif(
        not DSN, reason="opt-in: set SOSE_BENCHMARK_POSTGRES_DSN to a controlled PostgreSQL")),
]
ADAPTER_NAMES = {
    "memory": "MemoryDomainWarehouse",
    "sqlite": "SQLiteDomainWarehouse",
    "postgres": "PostgresDomainWarehouse",
}


class _Warehouses:
    """Opens warehouses of one adapter and closes (and drops) all of them afterwards."""

    def __init__(self, tmp_path) -> None:
        self.tmp_path = tmp_path
        self.opened: list = []
        self.namespaces: list[str] = []

    def open(self, adapter: str):
        if adapter == "memory":
            warehouse = MemoryDomainWarehouse()
        elif adapter == "sqlite":
            warehouse = SQLiteDomainWarehouse(self.tmp_path / f"domain-{len(self.opened)}.sqlite3")
        else:
            from sose.domain.postgres import PostgresDomainWarehouse

            namespace = f"bench_{uuid4().hex[:12]}"
            self.namespaces.append(namespace)
            warehouse = PostgresDomainWarehouse(DSN, namespace=namespace)
        self.opened.append(warehouse)
        return warehouse

    def close(self) -> None:
        for warehouse in self.opened:
            close = getattr(warehouse, "close", None)
            if callable(close):
                close()
        if self.namespaces:
            import psycopg
            from psycopg import sql

            with psycopg.connect(DSN, autocommit=True) as connection:
                for namespace in self.namespaces:
                    for suffix in ("entity", "mutation"):
                        connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(
                            sql.Identifier(f"{namespace}_{suffix}")))


@pytest.fixture
def warehouses(tmp_path):
    opener = _Warehouses(tmp_path)
    try:
        yield opener
    finally:
        opener.close()


def _entity_id(index: int) -> str:
    return f"wo-{index:06d}"


def _entity(entity_id: str, version: int, **attributes) -> Entity:
    return Entity(
        id=entity_id, entity_type=ENTITY_TYPE, state=f"v{version}",
        attributes={"version": version, **attributes},
        created_at=NOW, updated_at=NOW, version=version,
    )


def _mutation(entity: Entity, mutation_id: str | None = None) -> DomainMutation:
    return DomainMutation(
        mutation_id or deterministic_id(
            "domain-entity-version", entity.entity_type, entity.id, entity.version),
        entity,
    )


def _version(index: int, version: int, **attributes) -> DomainMutation:
    return _mutation(_entity(_entity_id(index), version, **attributes))


def _seed_warehouse(warehouse, mutations) -> None:
    for mutation in mutations:
        assert warehouse.apply(mutation) is DomainApplyResult.APPLIED


def _seed_backlog(persistence, mutations) -> None:
    with persistence.transaction() as uow:
        for mutation in mutations:
            uow.save_domain_delivery(DomainDelivery(mutation))


def _attempt(warehouse, mutation):
    """One apply; a rejection is returned as its message so conflicts can be counted."""
    try:
        return warehouse.apply(mutation)
    except ValueError as exc:
        return str(exc)


# outcome: (expected result or rejection fragment, round n -> mutation, final target version)
def _apply_outcomes(target: int):
    return {
        "first-application": (
            DomainApplyResult.APPLIED, lambda n: _version(1_000_000 + n, 1), lambda calls: 2),
        "next-version": (
            DomainApplyResult.APPLIED, lambda n: _version(target, 2 + n), lambda calls: 2 + calls),
        "identical-replay": (
            DomainApplyResult.REPLAYED, lambda n: _version(target, 2), lambda calls: 2),
        "superseded": (
            DomainApplyResult.SUPERSEDED,
            lambda n: _mutation(_entity(_entity_id(target), 1), f"stale-{n}"), lambda calls: 2),
        "identity-conflict": (
            "domain mutation identity conflict",
            lambda n: _mutation(_entity(_entity_id(target), 2, changed=n),
                                _version(target, 2).mutation_id),
            lambda calls: 2),
        "version-conflict": (
            "conflicting domain entity version",
            lambda n: _mutation(_entity(_entity_id(target), 2, changed=n), f"conflict-{n}"),
            lambda calls: 2),
    }


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("entities", ENTITIES)
@pytest.mark.parametrize("outcome", list(_apply_outcomes(0)))
def test_warehouse_apply(benchmark, warehouses, adapter, entities, outcome):
    """One ``apply`` per round with the given outcome, over ``entities`` entities at v2."""
    warehouse = warehouses.open(adapter)
    _seed_warehouse(warehouse, (_version(index, 2) for index in range(entities)))
    target = entities // 2
    expected, build, final_version = _apply_outcomes(target)[outcome]
    rounds = count(1)
    results = []

    def setup():
        return (build(next(rounds)),), {}

    def run(mutation):
        results.append(_attempt(warehouse, mutation))

    benchmark.pedantic(run, setup=setup, rounds=ROUNDS, iterations=1)
    calls = next(rounds) - 1
    assert len(results) == calls >= 1
    if isinstance(expected, str):
        assert all(isinstance(result, str) and expected in result for result in results)
    else:
        assert results == [expected] * calls
    current = warehouse.entity(ENTITY_TYPE, _entity_id(target))
    assert current == _version(target, final_version(calls)).entity
    assert len(warehouse.entities()) == entities + (
        calls if outcome == "first-application" else 0)
    benchmark.extra_info.update(
        benchmark_mode=MODE, warehouse_adapter=ADAPTER_NAMES[adapter], outcome=outcome,
        entities=entities, timed_region="DomainWarehouse.apply", applies=calls,
    )


def _projection_cases():
    yield pytest.param("warehouse", 0, id="warehouse")
    for backlog in BACKLOG:
        yield pytest.param("read-your-writes", backlog, id=f"read-your-writes-{backlog}")


def _projection(warehouses, adapter, entities, backlog):
    """``entities`` warehouse entities at v1 and v2 of the first ``backlog`` pending."""
    warehouse = warehouses.open(adapter)
    _seed_warehouse(warehouse, (_version(index, 1) for index in range(entities)))
    engine = MemoryPersistence()
    _seed_backlog(engine, (_version(index, 2) for index in range(backlog)))
    assert len(engine.domain_deliveries()) == backlog
    return warehouse, engine


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("entities", ENTITIES)
@pytest.mark.parametrize(("view", "backlog"), list(_projection_cases()))
def test_entity_point_lookup(benchmark, warehouses, adapter, entities, view, backlog):
    """One point read from the warehouse or through the read-your-writes view."""
    warehouse, engine = _projection(warehouses, adapter, entities, backlog)
    store = WarehouseBackedEntityStore(engine, warehouse)
    read = warehouse.entity if view == "warehouse" else store.entity
    target = entities // 2
    result = benchmark.pedantic(read, args=(ENTITY_TYPE, _entity_id(target)),
                                rounds=ROUNDS, iterations=1)
    assert result == _version(target, 2 if target < backlog else 1).entity
    if backlog:  # the pending version overrides the delivered one
        assert read(ENTITY_TYPE, _entity_id(0)) == _version(0, 2).entity
    assert read(ENTITY_TYPE, "missing") is None
    benchmark.extra_info.update(
        benchmark_mode=MODE, warehouse_adapter=ADAPTER_NAMES[adapter],
        engine_persistence="MemoryPersistence", view=view, entities=entities,
        backlog=backlog, timed_region=f"{type(read.__self__).__name__}.entity",
    )


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("entities", ENTITIES)
@pytest.mark.parametrize(("view", "backlog"), list(_projection_cases()))
def test_entity_enumeration(benchmark, warehouses, adapter, entities, view, backlog):
    """Every entity, from the warehouse or merged with the pending backlog."""
    warehouse, engine = _projection(warehouses, adapter, entities, backlog)
    enumerate_all = (warehouse.entities if view == "warehouse"
                     else DomainPersistence(engine, warehouse).entities)
    result = benchmark.pedantic(enumerate_all, rounds=ROUNDS, iterations=1)
    versions = Counter(entity.version for entity in result)
    assert len(result) == max(entities, backlog)
    assert versions[2] == backlog
    assert sorted(entity.id for entity in result) == [
        _entity_id(index) for index in range(max(entities, backlog))]
    benchmark.extra_info.update(
        benchmark_mode=MODE, warehouse_adapter=ADAPTER_NAMES[adapter],
        engine_persistence="MemoryPersistence", view=view, entities=entities,
        backlog=backlog, timed_region=f"{type(enumerate_all.__self__).__name__}.entities",
    )


class _Recording:
    """Delegating warehouse that counts the result of every ``apply``."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.results: Counter = Counter()

    def entity(self, entity_type, entity_id):
        return self.inner.entity(entity_type, entity_id)

    def entities(self, entity_type=None):
        return self.inner.entities(entity_type)

    def apply(self, mutation):
        result = self.inner.apply(mutation)
        self.results[result] += 1
        return result


FLUSH_KINDS = ("first-application", "next-version", "replayed-after-crash", "superseded")
FLUSH_FINAL = {"first-application": 1, "next-version": 2,
               "replayed-after-crash": 1, "superseded": 3}


def _flush_state(warehouse, backlog: int):
    """The same deterministic backlog for every adapter; returns the pending deliveries."""
    kinds = [FLUSH_KINDS[index % 4] for index in range(backlog)]
    seeded, pending = [], []
    for index, kind in enumerate(kinds):
        if kind == "next-version":
            seeded.append(_version(index, 1))
            pending.append(_version(index, 2))
        elif kind == "replayed-after-crash":
            seeded.append(_version(index, 1))
            pending.append(_version(index, 1))
        elif kind == "superseded":
            seeded.append(_version(index, 3))
            pending.append(_version(index, 2))
        else:
            pending.append(_version(index, 1))
    _seed_warehouse(warehouse, seeded)
    return pending


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("backlog", FLUSH_BACKLOG)
def test_delivery_backlog_flush(benchmark, warehouses, adapter, backlog):
    """``DomainMutationOutbox.flush()`` draining a fresh mixed backlog each round."""
    rounds = []

    def setup():
        warehouse = _Recording(warehouses.open(adapter))
        engine = MemoryPersistence()
        _seed_backlog(engine, _flush_state(warehouse.inner, backlog))
        outbox = DomainMutationOutbox(engine, warehouse)
        rounds.append((engine, warehouse))
        return (outbox,), {}

    delivered = benchmark.pedantic(lambda outbox: outbox.flush(), setup=setup,
                                   rounds=ROUNDS, iterations=1)
    assert delivered == backlog
    engine, warehouse = rounds[-1]
    assert engine.domain_deliveries() == ()
    assert warehouse.results == Counter({
        DomainApplyResult.APPLIED: backlog // 2,
        DomainApplyResult.REPLAYED: backlog // 4,
        DomainApplyResult.SUPERSEDED: backlog // 4,
    })
    final = {entity.id: entity.version for entity in warehouse.entities()}
    assert final == {_entity_id(index): FLUSH_FINAL[FLUSH_KINDS[index % 4]]
                     for index in range(backlog)}
    benchmark.extra_info.update(
        benchmark_mode=MODE, warehouse_adapter=ADAPTER_NAMES[adapter],
        engine_persistence="MemoryPersistence", backlog=backlog, rounds=len(rounds),
        timed_region="DomainMutationOutbox.flush",
        mix={kind: backlog // 4 for kind in FLUSH_KINDS},
    )
