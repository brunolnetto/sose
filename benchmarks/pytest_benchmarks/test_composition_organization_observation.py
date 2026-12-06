"""Owner-qualified organization observation and isolation (#728).

``observe_organization_events`` admits one ``OrganizationDefinition`` against the
built-in catalog, audited manifests and boundary consumers, then projects the
durable event tuple onto its components' owners. Workload: a two-component
organization (warehouse fulfillment owned by ``org:a``, warehouse management
owned by ``org:b``) with a fixed number of StateChart transitions per owner,
interleaved deterministically.

- ``test_observation_by_owned_events`` grows the organization's own history.
- ``test_observation_with_foreign_organizations`` keeps it fixed and adds other
  organizations' owners writing the same entity types into the same store.
  Their events must never appear in the evidence, which must equal the
  evidence read from a store holding the organization alone.

Timed region: one ``observe_organization_events`` call, admission included (it
runs on every observation). Catalog, manifests and seeding are built outside it.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from sose.composition.boundary import BoundaryConsumerRegistry
from sose.composition.observation import observe_organization_events
from sose.composition.organization import (
    OrganizationDefinition,
    ProcessComponent,
    ScheduledJob,
)
from sose.core.events import DomainEvent
from sose.examples.catalog import builtin_catalog
from sose.examples.process_manifest import builtin_process_manifests
from sose.persistence.memory import MemoryPersistence
from sose.persistence.sqlite_incremental import SQLiteIncrementalPersistence

QUICK = os.getenv("SOSE_BENCHMARK_MODE", "full") == "quick"
MODE = "quick" if QUICK else "full"
OWNED_EVENTS = [10, 100] if QUICK else [10, 100, 1_000]
FOREIGN = [0, 4] if QUICK else [0, 4, 16]
FIXED_EVENTS = 20 if QUICK else 100
ROUNDS = 3 if QUICK else 7
NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)
OWNERS = ("org:a", "org:b")

ADAPTERS = (
    pytest.param(None, id="memory"),
    pytest.param(".sqlite3", id="sqlite-incremental"),
)

DEFINITION = OrganizationDefinition(
    organization_id="organization:benchmark-observation",
    version=1,
    components=(
        ProcessComponent("fulfillment", "warehouse_fulfillment", "org:a",
                         ("FulfillmentOrderChart",)),
        ProcessComponent("warehouse", "warehouse_management", "org:b",
                         ("WarehouseSiteChart",)),
    ),
    jobs=(
        ScheduledJob("job:fulfillment", "fulfillment", "trigger:fulfillment"),
        ScheduledJob("job:warehouse", "warehouse", "trigger:warehouse"),
    ),
)


def _open(tmp_path, suffix, name):
    if suffix is None:
        return MemoryPersistence()
    return SQLiteIncrementalPersistence(tmp_path / f"{name}{suffix}")


def _close(persistence):
    close = getattr(persistence, "close", None)
    if callable(close):
        close()


def _entity_types(catalog) -> dict[str, str]:
    """Owner -> the registered entity type of its component's StateChart."""
    types = {}
    for component in DEFINITION.components:
        [chart] = component.statechart_types
        types[component.owner_id] = next(
            entry.name for entry in catalog.get(component.domain).registered_entity_types
            if entry.chart_factory.__name__ == chart
        )
    return types


def _seed(persistence, entity_types, *, owner_prefix, events, foreign=0):
    """``events`` transitions per owner, interleaved; foreign owners mirror them."""
    groups = [("", OWNERS)] + [
        (f"{owner_prefix}{index}:", tuple(f"org:f{index}-{o[-1]}" for o in OWNERS))
        for index in range(foreign)
    ]
    for prefix, owners in groups:
        for ordinal in range(events):
            for kind_owner, owner in zip(OWNERS, owners, strict=True):
                with persistence.transaction(owner_id=owner) as uow:
                    uow.append_event(DomainEvent(
                        event_id=f"{prefix}{owner}:{ordinal:06d}",
                        name="entity.state_transition",
                        entity_type=entity_types[kind_owner],
                        entity_id=f"entity:{owner}:{ordinal:06d}",
                        occurred_at=NOW, owner_id=owner,
                        payload={"trigger": "assign", "from_state": "eligible",
                                 "to_state": "active"},
                    ))


def _observer(catalog, manifests):
    consumers = BoundaryConsumerRegistry()

    def observe(store):
        return observe_organization_events(
            DEFINITION, store, catalog=catalog, manifests=manifests, consumers=consumers,
        )
    return observe


def _check(evidence, events):
    assert evidence.organization_id == DEFINITION.organization_id
    assert evidence.definition_fingerprint == DEFINITION.fingerprint()
    for component in evidence.components:
        assert component.event_ids == tuple(
            f"{component.owner_id}:{ordinal:06d}" for ordinal in range(events))


def _record(benchmark, suffix, **cardinalities):
    benchmark.extra_info.update({
        "benchmark_mode": MODE,
        "persistence_adapter": "memory" if suffix is None else "sqlite-incremental",
        "components": len(DEFINITION.components),
        "timed_region": "observation.observe_organization_events",
        **cardinalities,
    })


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("events", OWNED_EVENTS, ids=lambda size: f"{size}-per-owner")
def test_observation_by_owned_events(benchmark, tmp_path, suffix, events):
    catalog, manifests = builtin_catalog(), builtin_process_manifests()
    observe = _observer(catalog, manifests)
    persistence = _open(tmp_path, suffix, "owned")
    try:
        _seed(persistence, _entity_types(catalog), owner_prefix="unused", events=events)
        before = tuple(persistence.events())
        evidence = benchmark.pedantic(observe, args=(persistence,), rounds=ROUNDS, iterations=1)
        _check(evidence, events)
        assert observe(persistence) == evidence
        assert tuple(persistence.events()) == before
        _record(benchmark, suffix, events_per_owner=events, stored_events=len(before))
    finally:
        _close(persistence)


@pytest.mark.parametrize("suffix", ADAPTERS)
@pytest.mark.parametrize("foreign", FOREIGN, ids=lambda count: f"{count}-foreign-orgs")
def test_observation_with_foreign_organizations(benchmark, tmp_path, suffix, foreign):
    catalog, manifests = builtin_catalog(), builtin_process_manifests()
    observe = _observer(catalog, manifests)
    types = _entity_types(catalog)
    alone = _open(tmp_path, suffix, "alone")
    shared = _open(tmp_path, suffix, "shared")
    try:
        _seed(alone, types, owner_prefix="foreign", events=FIXED_EVENTS)
        _seed(shared, types, owner_prefix="foreign", events=FIXED_EVENTS, foreign=foreign)
        reference = observe(alone)
        evidence = benchmark.pedantic(observe, args=(shared,), rounds=ROUNDS, iterations=1)
        assert evidence == reference
        _check(evidence, FIXED_EVENTS)
        _record(
            benchmark, suffix, events_per_owner=FIXED_EVENTS, foreign_organizations=foreign,
            stored_events=len(shared.events()),
        )
    finally:
        _close(alone)
        _close(shared)
