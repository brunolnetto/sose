"""#842: reads of boundary records, Commands and job states skip the full deep copy.

The memory unit of work (and every adapter built on it) used to deep-copy each
record it returned, which made the PC6 recovery scans and the trigger lifecycle
cost O(backlog) or O(completed triggers) copies. The shortcuts are safe only
while the records stay deeply immutable apart from the one field that is still
copied. These tests fail first if a mutable field is added, and check that a
caller cannot change committed state through what a read returned.
"""
from __future__ import annotations

import dataclasses
import typing
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from sose.composition.model import (
    BoundaryConsumption,
    BoundaryDelivery,
    BoundaryMessage,
    DeliveryStatus,
)
from sose.core.events import Command
from sose.jobs.model import CompletedJobTrigger, OrganizationJobAttestation, SimulationJobState
from sose.persistence.memory import MemoryPersistence
from sose.persistence.memory_uow_boundary import copy_job_state
from sose.persistence.memory_uow_core import copy_command

NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)
SCALARS = {
    str, int, bool, datetime, DeliveryStatus,
    str | None, int | None, datetime | None,
}
FROZEN_RECORDS = {CompletedJobTrigger, OrganizationJobAttestation}
IMMUTABLE = SCALARS | {
    tuple[str, ...],
    tuple[CompletedJobTrigger, ...],
    OrganizationJobAttestation | None,
}
# The one field each record still copies on read; every other field is shared.
COPIED = {
    BoundaryMessage: None, BoundaryDelivery: None, BoundaryConsumption: None,
    Command: "payload", SimulationJobState: "bootstrap_state",
    CompletedJobTrigger: None, OrganizationJobAttestation: None,
}


@pytest.mark.parametrize("record", list(COPIED), ids=lambda record: record.__name__)
def test_record_is_frozen_and_immutable_except_its_copied_field(record):
    assert dataclasses.is_dataclass(record)
    assert record.__dataclass_params__.frozen
    hints = typing.get_type_hints(record)
    mutable = [
        field.name for field in dataclasses.fields(record)
        if hints[field.name] not in IMMUTABLE
    ]
    assert mutable == ([] if COPIED[record] is None else [COPIED[record]])
    for nested in FROZEN_RECORDS:
        assert nested in COPIED  # every nested record is itself checked above


def _message(index: int = 0) -> BoundaryMessage:
    return BoundaryMessage.create(
        contract_name="accounting.entry_requested", contract_version=1,
        source_domain="cards_payments", source_identity=f"source-{index}",
        destination_domain="record_to_report", occurrence_key=f"occurrence-{index}",
        correlation_id="corr", causation_id=None, produced_at=NOW,
        payload={"journal_id": f"journal-{index}"},
    )


def _job(bootstrap) -> SimulationJobState:
    return SimulationJobState(
        job_id="job", domain_name="demo", config_json="{}", config_revision=1,
        status="ready", initialized=True, logical_time=NOW, next_tick=2,
        bootstrap_state=bootstrap,
        completed_batch_triggers=(CompletedJobTrigger(
            trigger_id="t-1", requested_ticks=1, start_tick=0, end_tick=1,
            config_revision=1, logical_time=NOW, run_count=1,
        ),),
    )


def test_copies_equal_a_deep_copy_and_detach_the_mutable_field():
    command = Command("c", "advance", "demo", "e", NOW, payload={"nested": {"values": [1]}})
    copied = copy_command(command)
    assert copied == deepcopy(command) and copied is not command
    assert copied.payload is not command.payload
    assert copied.payload["nested"] is not command.payload["nested"]

    state = _job({"nested": [1, 2]})
    detached = copy_job_state(state)
    assert detached == deepcopy(state) and detached is not state
    assert detached.bootstrap_state is not state.bootstrap_state
    assert detached.completed_batch_triggers is state.completed_batch_triggers
    assert copy_job_state(_job(None)) == _job(None)


def test_reads_cannot_change_committed_or_staged_state():
    store = MemoryPersistence()
    message = _message()
    delivery = replace(
        BoundaryDelivery.pending(message), status=DeliveryStatus.CONSUMED,
        consumed_at=NOW, consumer_effect_id="effect",
    )
    consumption = BoundaryConsumption.create(
        delivery=delivery, consumer_effect_id="effect", consumed_at=NOW,
    )
    command = Command("effect", "advance", "demo", "e", NOW, payload={"values": [1]})
    with store.transaction() as uow:
        uow.save_boundary_message(message)
        uow.save_boundary_delivery(delivery)
        uow.save_boundary_consumption(consumption)
        uow.save_command(command)
        uow.save_job_state(_job({"values": [1]}))

    with store.transaction() as uow:
        read = uow.get_boundary_delivery(delivery.delivery_id)
        with pytest.raises(dataclasses.FrozenInstanceError):
            read.status = DeliveryStatus.PENDING  # type: ignore[misc]
        uow.get_command("effect").payload["values"].append(2)
        uow.commands()[0].payload["values"].append(3)
        uow.get_job_state("job").bootstrap_state["values"].append(4)
    store.command("effect").payload["values"].append(5)
    store.job_state("job").bootstrap_state["values"].append(6)
    store.job_states()[0].bootstrap_state["values"].append(7)

    with store.transaction() as uow:
        assert uow.get_boundary_message(message.message_id) == message
        assert uow.boundary_messages() == (message,)
        assert uow.boundary_deliveries() == (delivery,)
        assert uow.get_boundary_consumption(delivery.delivery_id) == consumption
        assert uow.boundary_consumptions() == (consumption,)
        assert uow.get_command("effect").payload == {"values": [1]}
        assert uow.get_job_state("job").bootstrap_state == {"values": [1]}
    assert store.command("effect") == command
    assert store.job_state("job") == _job({"values": [1]})


def test_a_rolled_back_transaction_leaves_committed_boundary_records_untouched():
    store = MemoryPersistence()
    message = _message()
    delivery = BoundaryDelivery.pending(message)
    with store.transaction() as uow:
        uow.save_boundary_message(message)
        uow.save_boundary_delivery(delivery)
        uow.save_job_state(_job(None))
    with pytest.raises(RuntimeError), store.transaction() as uow:
        uow.save_boundary_delivery(replace(
            delivery, status=DeliveryStatus.CONSUMED, consumed_at=NOW, consumer_effect_id="e",
        ))
        uow.save_job_state(replace(_job(None), next_tick=9))
        raise RuntimeError("roll back")
    with store.transaction() as uow:
        assert uow.boundary_deliveries() == (delivery,)
        assert uow.get_job_state("job").next_tick == 2
    # A caller's own object is never the stored one.
    staged = _job({"values": [1]})
    with store.transaction() as uow:
        uow.save_job_state(staged)
    staged.bootstrap_state["values"].append(2)
    assert store.job_state("job").bootstrap_state == {"values": [1]}
