"""A core-only adapter (#978, ADR-0022): capability absence is visible, never silent.

``CoreOnlyPersistence`` offers ``PersistenceCore`` and nothing else, like an
out-of-tree adapter written against v0.13.0. Owner-stamped grant history is
refused (#705), the export refuses a run whose history it cannot read, the
projector reads through a unit of work, and the registry refuses flags that the
adapter does not back.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sose.accounting.financial_report import read_period_states
from sose.backends.simpy import SimPyBackend
from sose.core.entity_reads import TransactionEntityReads, entity_reads_of
from sose.core.resource_history import OccupancyHistoryUnavailable
from sose.core.resources import DurableResourceManager
from sose.core.runtime import (
    PreemptiveResourceDefinition,
    PreemptiveResourceReservation,
    ResourceDefinition,
    ResourceReservation,
)
from sose.domain.entity import Entity
from sose.domain.projector import DomainWarehouseProjector
from sose.export import ExportContractError
from sose.persistence import base
from sose.persistence.capabilities import verify_unit_of_work
from sose.persistence.memory import MemoryPersistence
from sose.persistence.registry import (
    PersistenceAdapter,
    PersistenceCapabilities,
    PersistenceRegistry,
)
from sose.sinks.canonical_export.occupancy_datasets import occupancy_rows
from sose.sinks.canonical_export.preemption_datasets import preemption_rows
from sose.unit_economics.sources import stored_entities
from sose.workload.driver import tick_case_ids
from tests.support.core_only_persistence import CoreOnlyPersistence, protocol_methods

T0 = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = "org-job"


def _store() -> CoreOnlyPersistence:
    store = CoreOnlyPersistence()
    with store.transaction() as uow:
        uow.save_resource_definition(ResourceDefinition(name="dock", capacity=1))
    return store


def _request(store, owner):
    backend = SimPyBackend(origin=T0)
    manager = DurableResourceManager(store, owner_id=owner)
    manager.rebuild_backend(backend)
    return manager.ensure_requested(backend, resource_name="dock", request_id="a",
                                    requested_at=T0, priority=1)


def test_the_core_only_adapter_satisfies_the_core_and_no_capability() -> None:
    store = _store()
    assert all(hasattr(store, name) for name in protocol_methods(base.PersistenceCore))
    for protocol in (base.PostingLedgerReads, base.OccupancyHistoryReads, base.EntityReads):
        assert not isinstance(store, protocol)
    with store.transaction() as uow:
        for protocol in (base.PostingLedgerUnitOfWork, base.OccupancyHistoryUnitOfWork,
                         base.SharedEntityReads, base.ScheduledSequenceQuery):
            assert not isinstance(uow, protocol)


def test_an_unstamped_grant_needs_no_history() -> None:
    store = _store()
    reservation = _request(store, owner=None)
    assert reservation is not None and reservation.owner_id is None
    assert [r.request_id for r in store.resource_reservations()] == ["a"]


def test_a_stamped_grant_is_refused_and_leaves_no_reservation() -> None:
    store = _store()
    with pytest.raises(OccupancyHistoryUnavailable, match="occupancy_history"):
        _request(store, owner=OWNER)
    assert store.resource_reservations() == ()


def _held(store, *, preemptive: bool) -> None:
    common = {"reservation_id": "r", "request_id": "a", "resource_name": "dock",
              "owner_id": OWNER, "sequence": 1, "acquired_at": T0}
    with store.transaction() as uow:
        if preemptive:
            uow.save_preemptive_resource_definition(
                PreemptiveResourceDefinition(name="dock", capacity=1))
            uow.save_preemptive_resource_reservation(
                PreemptiveResourceReservation(**common, priority=1))
        else:
            uow.save_resource_reservation(ResourceReservation(**common))


def test_the_export_has_no_history_rows_for_a_core_only_run_without_stamped_grants() -> None:
    store = _store()
    assert occupancy_rows(store, OWNER) == {}
    assert preemption_rows(store, OWNER) == {}


@pytest.mark.parametrize(("preemptive", "rows"),
                         [(False, occupancy_rows), (True, preemption_rows)])
def test_the_export_refuses_stamped_grants_it_has_no_history_for(preemptive, rows) -> None:
    store = _store()
    _held(store, preemptive=preemptive)
    with pytest.raises(ExportContractError, match="occupancy_history"):
        rows(store, OWNER)
    assert rows(store, "another-owner") == {}


class _Warehouse:
    def __init__(self) -> None:
        self.prepared = []


@pytest.mark.parametrize("store", [CoreOnlyPersistence, MemoryPersistence])
def test_the_projector_reads_committed_entities_with_or_without_entity_reads(store) -> None:
    store = store()
    with store.transaction() as uow:
        uow.save_entity(Entity(id="e1", entity_type="order", state="open"))
    projector = DomainWarehouseProjector(store, warehouse=_Warehouse())
    committed = projector._committed((("order", "e1"), ("order", "missing")))
    assert [found and found.id for found in committed] == ["e1", None]


def _registry(**flags) -> PersistenceRegistry:
    registry = PersistenceRegistry()
    registry.register(PersistenceAdapter(
        "core_only",
        lambda options, base_dir: CoreOnlyPersistence(),
        capabilities=PersistenceCapabilities(*[False] * 8, **flags),
    ))
    return registry


def test_the_registry_creates_a_core_only_adapter_that_claims_nothing(tmp_path) -> None:
    store = _registry().create("core_only", base_dir=tmp_path)
    assert isinstance(store, CoreOnlyPersistence) and not store.closed


@pytest.mark.parametrize("flag", ["posting_ledger", "occupancy_history", "entity_reads"])
def test_the_registry_refuses_a_flag_the_adapter_does_not_back(flag, tmp_path) -> None:
    created = []
    registry = PersistenceRegistry()

    def factory(options, base_dir):
        created.append(CoreOnlyPersistence())
        return created[-1]

    registry.register(PersistenceAdapter(
        "liar", factory, capabilities=PersistenceCapabilities(*[False] * 8, **{flag: True})))
    with pytest.raises(TypeError, match=f"'liar' declares capabilities .* {flag}"):
        registry.create("liar", base_dir=tmp_path)
    assert created[0].closed


@pytest.mark.parametrize("flag", ["shared_entity_reads", "scheduled_sequence_query"])
def test_unit_of_work_flags_are_verified_on_a_unit_of_work(flag) -> None:
    capabilities = PersistenceCapabilities(*[False] * 8, **{flag: True})
    with CoreOnlyPersistence().transaction() as uow:
        with pytest.raises(TypeError, match=f"unit of work .* {flag}"):
            verify_unit_of_work("core_only", uow, capabilities)
    with MemoryPersistence().transaction() as uow:
        verify_unit_of_work("memory", uow, capabilities)


# --- entity_reads callers (#978 re-review): a fallback, never an AttributeError ---


def _with_entities(store):
    with store.transaction() as uow:
        uow.save_entity(Entity(id="e1", entity_type="order", state="open"))
        uow.save_entity(Entity(id="p1", entity_type="accounting_period", state="open",
                               attributes={"period": "2026-09"}))
    return store


def test_entity_reads_of_keeps_a_capable_store_and_wraps_a_core_only_one() -> None:
    memory = _with_entities(MemoryPersistence())
    assert entity_reads_of(memory) is memory
    view = entity_reads_of(_with_entities(CoreOnlyPersistence()))
    assert isinstance(view, TransactionEntityReads)
    assert isinstance(view, base.EntityReads) and entity_reads_of(view) is view
    assert view.entity("order", "e1").id == "e1" and view.entity("order", "x") is None
    assert sorted(e.id for e in view.entities()) == sorted(e.id for e in memory.entities())
    assert view.events() == ()  # everything else is the wrapped store's
    with pytest.raises(AttributeError):
        object.__new__(TransactionEntityReads).anything


def test_a_partial_entity_reader_keeps_the_method_it_has() -> None:
    class EntityOnly(CoreOnlyPersistence):
        def entity(self, entity_type, entity_id):
            return ("own", entity_type, entity_id)

    store = _with_entities(EntityOnly())
    view = entity_reads_of(store)
    assert isinstance(view, TransactionEntityReads)
    assert view.entity("order", "e1") == ("own", "order", "e1")
    assert sorted(e.id for e in view.entities()) == ["e1", "p1"]


@pytest.mark.parametrize("store", [CoreOnlyPersistence, MemoryPersistence])
def test_entity_reading_helpers_work_on_a_core_only_store(store) -> None:
    store = _with_entities(store())
    assert tick_case_ids(store, owner_id=OWNER, spec=None, support=None, domain="d") == ()
    assert read_period_states(store, {"2026-09": "p1", "2026-10": "absent"}) == {
        "2026-09": "open"}
    assert sorted(e.id for e in stored_entities(store)) == ["e1", "p1"]


def test_a_workload_job_runs_on_a_core_only_adapter_like_on_memory() -> None:
    from tests.unit.sose.workload.test_workload_ground_truth import _job, _observation

    core = _observation(_job(store=CoreOnlyPersistence(), triggers=2))
    memory = _observation(_job(triggers=2))
    assert core.created == memory.created > 0
    assert [case.case_id for case in core.cases] == [case.case_id for case in memory.cases]
