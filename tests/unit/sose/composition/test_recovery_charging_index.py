"""#842 finding 2: restart charging reads the delivery backlog once, not once per enrolled item.

``charge_committed_work`` matched every enrolled publication, ACK and certified
effect against a fresh ``boundary_deliveries()`` scan, so it cost backlog x
enrolled actions. It now groups the same snapshot's deliveries by message once.
These tests pin the count it returns and the refusals it raises, and that the
backlog is read once per charge.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from sose.composition.effects import BusinessEffectApplied
from sose.composition.model import (
    BoundaryConsumption,
    BoundaryDelivery,
    BoundaryMessage,
    DeliveryStatus,
)
from sose.composition.recovery_charging import charge_committed_work
from sose.core.events import Command
from sose.jobs.model import SimulationJobState
from sose.persistence import memory_uow_boundary
from sose.persistence.memory import MemoryPersistence

NOW = datetime(2026, 1, 1, tzinfo=UTC)
JOB = "recover:charging-index"


def _message(index: int) -> BoundaryMessage:
    return BoundaryMessage.create(
        contract_name="accounting.entry_requested", contract_version=1,
        source_domain="cards_payments", source_identity=f"source-{index}",
        destination_domain="record_to_report", occurrence_key=f"occurrence-{index}",
        correlation_id="corr", causation_id=None, produced_at=NOW,
        payload={"journal_id": f"journal-{index}"},
    )


def _consumed(uow, index: int, effect_id: str) -> BoundaryMessage:
    message = _message(index)
    delivery = replace(
        BoundaryDelivery.pending(message), status=DeliveryStatus.CONSUMED,
        consumed_at=NOW, consumer_effect_id=effect_id,
    )
    uow.save_boundary_message(message)
    uow.save_boundary_delivery(delivery)
    uow.save_boundary_consumption(BoundaryConsumption.create(
        delivery=delivery, consumer_effect_id=effect_id, consumed_at=NOW,
    ))
    return message


def _store(*, backlog: int, acks: int, publications: int, certified: int):
    """``backlog`` unrelated consumed deliveries plus the enrolled ones."""
    store = MemoryPersistence()
    with store.transaction() as uow:
        for index in range(backlog):
            effect = f"backlog-effect-{index}"
            _consumed(uow, index, effect)
            uow.save_command(Command(effect, "composition.post_customer_journal",
                                     "journal_entry", f"journal-{index}", NOW))
        ack_ids, publication_ids, effect_ids = [], [], []
        for index in range(acks):
            effect = f"ack-effect-{index}"
            ack_ids.append(_consumed(uow, 10_000 + index, effect).message_id)
            uow.save_command(Command(effect, "composition.post_customer_journal",
                                     "journal_entry", f"ack-journal-{index}", NOW))
        for index in range(publications):
            message = _message(20_000 + index)
            uow.save_boundary_message(message)
            uow.save_boundary_delivery(BoundaryDelivery.pending(message))
            publication_ids.append(message.message_id)
        for index in range(certified):
            effect = f"certified-effect-{index}"
            message = _consumed(uow, 30_000 + index, effect)
            uow.save_business_effect(BusinessEffectApplied.from_applied(
                effect_id=effect, boundary_message_id=message.message_id,
                correlation_id="corr", entity_type="journal_entry",
                entity_id=f"certified-journal-{index}", terminal_state="posted",
                entity_version=1, completed_at=NOW,
            ))
            effect_ids.append(effect)
        uow.save_job_state(SimulationJobState(
            job_id=JOB, domain_name="trading_company_composition", config_json="{}",
            config_revision=1, status="running", initialized=True, logical_time=NOW,
            next_tick=0, active_trigger_id="trigger:recovery", phase="reconcile",
            active_publication_message_ids=tuple(publication_ids),
            active_boundary_message_ids=tuple(ack_ids),
            active_effect_ids=tuple(effect_ids),
        ))
    return store


def _runner(max_actions: int = 1_000):
    return SimpleNamespace(job_id=JOB, max_actions=max_actions)


@pytest.fixture
def delivery_reads(monkeypatch):
    calls = []
    original = memory_uow_boundary.BoundaryRecordsUnitOfWorkMixin.boundary_deliveries

    def counting(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(
        memory_uow_boundary.BoundaryRecordsUnitOfWorkMixin, "boundary_deliveries", counting,
    )
    return calls


@pytest.mark.parametrize(("acks", "publications", "certified"), [
    (0, 0, 0), (3, 0, 0), (0, 3, 0), (0, 0, 3), (4, 2, 3),
])
def test_charging_counts_every_enrolled_action_from_one_backlog_read(
    delivery_reads, acks, publications, certified,
):
    store = _store(backlog=50, acks=acks, publications=publications, certified=certified)
    actions, trigger = charge_committed_work(_runner(), store)
    assert (actions, trigger) == (acks + publications + certified, "trigger:recovery")
    assert len(delivery_reads) == (1 if acks + publications + certified else 0)


def test_a_duplicated_delivery_of_an_enrolled_message_is_still_refused():
    store = _store(backlog=5, acks=1, publications=0, certified=0)
    with store.transaction() as uow:
        message_id = uow.get_job_state(JOB).active_boundary_message_ids[0]
        message = uow.get_boundary_message(message_id)
        uow.save_boundary_delivery(BoundaryDelivery.pending(
            replace(message, destination_domain="another_domain"),
        ))
    with pytest.raises(RuntimeError, match="enrolled recovery ACK lost its durable delivery"):
        charge_committed_work(_runner(), store)


def test_the_budget_is_still_enforced():
    store = _store(backlog=5, acks=2, publications=1, certified=1)
    with pytest.raises(RuntimeError, match="exceed trigger budget"):
        charge_committed_work(_runner(max_actions=3), store)
