"""#978, ADR-0022: a frozen persistence core plus optional capability protocols.

* The core method sets (``PersistenceCore``, ``UnitOfWorkCore``) are exactly those of
  v0.13.0 and never grow without a major version.
* Each capability protocol is promised by one registry flag; every built-in adapter
  sets the flag and satisfies the protocol.
* Packages that may not import ``persistence`` (ADR-0021) check the capability through
  structural twins; their method sets stay equal to the canonical protocols.
* Callers check the capability instead of assuming it.
"""

from __future__ import annotations

import dataclasses
import inspect
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import pytest

from sose.accounting import durable as accounting_durable
from sose.accounting import r2r
from sose.core import entity_reads, preemption_history, resource_history
from sose.persistence import base
from sose.persistence.capabilities import (
    PERSISTENCE_PROTOCOLS,
    UNIT_OF_WORK_PROTOCOLS,
    verify_unit_of_work,
)
from sose.persistence.registry import (
    CAPABILITY_PROTOCOLS,
    PersistenceCapabilities,
    builtin_persistence_registry,
)

FROZEN_PERSISTENCE_CORE = frozenset({
    "business_effect", "business_effects", "command", "committed_tick", "container_definitions",
    "container_operation_intents", "container_operation_results", "container_states",
    "domain_deliveries", "domain_delivery", "due_scheduled_work", "events", "job_state",
    "job_states", "preemptive_resource_definitions", "preemptive_resource_demands",
    "preemptive_resource_release_intents", "preemptive_resource_reservations",
    "resource_definitions", "resource_demands", "resource_preemption_results",
    "resource_release_intents", "resource_reservations", "scenario_state", "scheduled_work",
    "simulation_position", "sink_checkpoint", "sink_checkpoints", "sink_deliveries",
    "sink_delivery", "store_definitions", "store_get_requests", "store_get_results",
    "store_items", "store_put_intents", "transaction",
})

FROZEN_UNIT_OF_WORK_CORE = frozenset({
    "append_event", "boundary_consumptions", "boundary_deliveries", "boundary_messages",
    "business_effects", "commands", "commit", "delete_command",
    "delete_container_operation_intent", "delete_domain_delivery",
    "delete_preemptive_resource_demand", "delete_preemptive_resource_release_intent",
    "delete_preemptive_resource_reservation", "delete_resource_demand",
    "delete_resource_release_intent", "delete_resource_reservation", "delete_scheduled_work",
    "delete_sink_delivery", "delete_store_get_request", "delete_store_item",
    "delete_store_put_intent", "entities", "events", "get_boundary_consumption",
    "get_boundary_delivery", "get_boundary_message", "get_business_effect", "get_command",
    "get_container_operation_intent", "get_container_operation_result", "get_container_state",
    "get_customer_settlement_binding", "get_domain_delivery", "get_entity", "get_event",
    "get_job_state", "get_preemptive_resource_demand", "get_preemptive_resource_release_intent",
    "get_preemptive_resource_reservation", "get_resource_demand",
    "get_resource_preemption_result", "get_resource_release_intent", "get_resource_reservation",
    "get_scenario_state", "get_scheduled_work", "get_simulation_position",
    "get_sink_checkpoint", "get_sink_delivery", "get_store_get_request", "get_store_get_result",
    "get_store_item", "get_store_put_intent", "resource_definitions", "resource_reservations",
    "rollback", "save_boundary_consumption", "save_boundary_delivery", "save_boundary_message",
    "save_business_effect", "save_command", "save_container_definition",
    "save_container_operation_intent", "save_container_operation_result",
    "save_container_state", "save_customer_settlement_binding", "save_domain_delivery",
    "save_entity", "save_job_state", "save_preemptive_resource_definition",
    "save_preemptive_resource_demand", "save_preemptive_resource_release_intent",
    "save_preemptive_resource_reservation", "save_resource_definition", "save_resource_demand",
    "save_resource_preemption_result", "save_resource_release_intent",
    "save_resource_reservation", "save_scheduled_work", "save_sink_checkpoint",
    "save_sink_delivery", "save_store_definition", "save_store_get_request",
    "save_store_get_result", "save_store_item", "save_store_put_intent", "scheduled_work",
    "set_committed_tick", "set_scenario_state", "set_simulation_position",
})

# Registry flag -> (Persistence-side protocols, UnitOfWork-side protocols).
EXPECTED_FLAGS = {
    "posting_ledger": ((base.PostingLedgerReads,), (base.PostingLedgerUnitOfWork,)),
    "occupancy_history": ((base.OccupancyHistoryReads,), (base.OccupancyHistoryUnitOfWork,)),
    "shared_entity_reads": ((), (base.SharedEntityReads,)),
    "scheduled_sequence_query": ((), (base.ScheduledSequenceQuery,)),
    "entity_reads": ((base.EntityReads,), ()),
    "event_log_reads": ((base.EventLogReads,), ()),
}

# Optional capabilities older than the split: pure optimizations whose callers keep a
# fallback, so no registry flag promises them.
UNFLAGGED_OPTIMIZATIONS = {base.BatchCommandExistence, base.OwnerEventCount, base.ReadSnapshot}

OFFLINE_ADAPTERS = ("memory", "sqlite", "sqlite_incremental", "jsonl")


def methods(protocol: type) -> frozenset[str]:
    """Public members a protocol declares, its protocol bases included."""
    return frozenset(
        name
        for klass in protocol.__mro__
        if klass not in (Protocol, object) and klass.__module__ != "typing"
        for name in vars(klass)
        if not name.startswith("_")
    )


def test_the_core_protocols_are_frozen_at_the_v0_13_0_method_sets() -> None:
    assert methods(base.PersistenceCore) == FROZEN_PERSISTENCE_CORE
    assert methods(base.UnitOfWorkCore) == FROZEN_UNIT_OF_WORK_CORE


# Capabilities split out after the composites were frozen: standalone, never composed.
STANDALONE = {"entity_reads", "event_log_reads"}


def test_the_composites_are_the_core_plus_exactly_the_mapped_capabilities() -> None:
    composed = {flag: sides for flag, sides in EXPECTED_FLAGS.items() if flag not in STANDALONE}
    reads = {p for persistence_side, _ in composed.values() for p in persistence_side}
    writes = {p for _, uow_side in composed.values() for p in uow_side}
    for flag in STANDALONE:
        for protocol in (*EXPECTED_FLAGS[flag][0], *EXPECTED_FLAGS[flag][1]):
            assert protocol not in base.Persistence.__mro__ + base.UnitOfWork.__mro__
    assert methods(base.Persistence) == FROZEN_PERSISTENCE_CORE.union(*map(methods, reads))
    assert methods(base.UnitOfWork) == FROZEN_UNIT_OF_WORK_CORE.union(*map(methods, writes))
    assert set(base.Persistence.__mro__) >= {base.PersistenceCore, *reads}
    assert set(base.UnitOfWork.__mro__) >= {base.UnitOfWorkCore, *writes}


def test_each_capability_protocol_maps_to_its_registry_flag() -> None:
    assert CAPABILITY_PROTOCOLS == {
        flag: persistence_side + uow_side
        for flag, (persistence_side, uow_side) in EXPECTED_FLAGS.items()
    }
    fields = {field.name: field for field in dataclasses.fields(PersistenceCapabilities)}
    for flag, protocols in CAPABILITY_PROTOCOLS.items():
        # An optional flag: a third-party adapter that never heard of it stays valid.
        assert fields[flag].default is False, flag
        for protocol in protocols:
            assert vars(protocol).get("_is_runtime_protocol"), protocol
    # A capability never redeclares a core method of its own side.
    for flag, (persistence_side, uow_side) in EXPECTED_FLAGS.items():
        assert PERSISTENCE_PROTOCOLS[flag] == persistence_side
        assert UNIT_OF_WORK_PROTOCOLS[flag] == uow_side
        for protocol in persistence_side:
            assert not methods(protocol) & FROZEN_PERSISTENCE_CORE, protocol
        for protocol in uow_side:
            assert not methods(protocol) & FROZEN_UNIT_OF_WORK_CORE, protocol
    assert "posting_ledger" in PersistenceCapabilities(*[True] * 8, posting_ledger=True).names()


def test_every_optional_protocol_of_the_port_is_flagged_or_a_known_optimization() -> None:
    flagged = {p for protocols in CAPABILITY_PROTOCOLS.values() for p in protocols}
    runtime = {
        obj for obj in vars(base).values()
        if inspect.isclass(obj) and obj.__module__ == base.__name__
        and vars(obj).get("_is_runtime_protocol")  # decorated here, not inherited
    }
    assert runtime == flagged | UNFLAGGED_OPTIMIZATIONS


def test_registry_flags_and_capability_protocols_agree_for_every_builtin_adapter() -> None:
    registry = builtin_persistence_registry()
    for name in registry.names():
        capabilities = registry.capabilities(name)
        for flag in CAPABILITY_PROTOCOLS:
            assert getattr(capabilities, flag) is True, (name, flag)
            assert flag in capabilities.names()


@pytest.mark.parametrize("name", OFFLINE_ADAPTERS)
def test_builtin_adapters_satisfy_the_protocols_their_flags_promise(name, tmp_path) -> None:
    registry = builtin_persistence_registry()
    persistence = registry.create(name, base_dir=tmp_path)
    try:
        with persistence.transaction() as uow:
            for persistence_side, uow_side in EXPECTED_FLAGS.values():
                for protocol in persistence_side:
                    assert isinstance(persistence, protocol), (name, protocol)
                for protocol in uow_side:
                    assert isinstance(uow, protocol), (name, protocol)
            verify_unit_of_work(name, uow, registry.capabilities(name))
    finally:
        getattr(persistence, "close", lambda: None)()


# Annotation differences a twin cannot avoid: ``accounting`` may not import
# ``domain.entity`` (ADR-0021), so its twin returns ``Any``.
ALLOWED_ANNOTATION_DIFFERENCES = {
    ("get_entity_for_share", "return"): ("Any", "Entity | None"),
    # ``core`` may not import ``domain.entity`` either.
    ("entity", "return"): ("Any", "Entity | None"),
    ("entities", "return"): ("Any", "tuple[Entity, ...]"),
}


def assert_same_signatures(twin: type, canonical: type) -> None:
    assert methods(twin) == methods(canonical)
    for name in methods(canonical):
        mine = inspect.signature(getattr(twin, name))
        theirs = inspect.signature(getattr(canonical, name))
        assert [(p.name, p.kind, p.default) for p in mine.parameters.values()] == [
            (p.name, p.kind, p.default) for p in theirs.parameters.values()
        ], name
        pairs = [(p.name, p.annotation, q.annotation) for p, q in
                 zip(mine.parameters.values(), theirs.parameters.values(), strict=True)]
        pairs.append(("return", mine.return_annotation, theirs.return_annotation))
        for where, ours, canon in pairs:
            if ours != canon:
                assert ALLOWED_ANNOTATION_DIFFERENCES.get((name, where)) == (ours, canon), (
                    name, where, ours, canon)


@pytest.mark.parametrize(
    ("twin", "canonical"),
    [
        (accounting_durable.PostingStore, base.PostingLedgerReads),
        (accounting_durable.PostingUnitOfWork, base.PostingLedgerUnitOfWork),
        (r2r.SharedEntityReader, base.SharedEntityReads),
        (resource_history.OccupancyHistoryWriter, base.OccupancyHistoryUnitOfWork),
        (entity_reads.EntityReader, base.EntityReads),
    ],
)
def test_structural_twins_below_persistence_match_the_canonical_signatures(
    twin, canonical
) -> None:
    assert_same_signatures(twin, canonical)


def test_the_signature_check_catches_a_drifted_twin() -> None:
    class Drifted(Protocol):
        def get_posting_entry(self, entry_id: str, *, extra: int = 0) -> None: ...
        def posting_entries(self) -> tuple: ...
        def save_posting_entry(self, record: int) -> None: ...

    with pytest.raises(AssertionError):
        assert_same_signatures(Drifted, base.PostingLedgerUnitOfWork)


class _CoreOnly:
    """A third-party store or unit of work that implements no capability."""


def test_durable_postings_refuse_a_store_or_unit_of_work_without_the_capability() -> None:
    with pytest.raises(TypeError, match="posting_ledger"):
        accounting_durable.DurablePostingLedger(_CoreOnly(), chart=None)


def test_the_period_gate_refuses_a_unit_of_work_without_shared_reads() -> None:
    gate = r2r.R2RPeriodGate({"2026-09": "p"})

    class _Entry:
        class source:
            period = "2026-09"

    with pytest.raises(TypeError, match="shared_entity_reads"):
        gate.check(_CoreOnly(), _Entry())


def test_stamped_occupancy_history_is_refused_without_the_capability() -> None:
    stamped = type("Reservation", (), {"owner_id": "org"})()
    unstamped = type("Reservation", (), {"owner_id": None})()
    assert resource_history.records_history(_CoreOnly(), None) is False
    at = datetime(2026, 1, 1, tzinfo=UTC)
    for write in (
        lambda: resource_history.record_grant(_CoreOnly(), None, stamped),
        lambda: resource_history.record_release(_CoreOnly(), stamped, at),
        lambda: preemption_history.record_grant(_CoreOnly(), None, stamped),
        lambda: preemption_history.record_preemption(_CoreOnly(), stamped, None),
        lambda: preemption_history.record_release(_CoreOnly(), stamped, at),
    ):
        with pytest.raises(resource_history.OccupancyHistoryUnavailable,
                           match="occupancy_history"):
            write()
    # Unstamped grants never had a history: nothing to refuse.
    resource_history.record_grant(_CoreOnly(), None, unstamped)
    preemption_history.record_release(_CoreOnly(), unstamped, at)


def test_record_in_refuses_a_unit_of_work_without_the_capability(tmp_path: Path) -> None:
    store = builtin_persistence_registry().create("memory", base_dir=tmp_path)
    ledger = accounting_durable.DurablePostingLedger(store, chart=None)
    with pytest.raises(TypeError, match="posting_ledger"):
        ledger.record_in(_CoreOnly(), entry=None)
