"""#1025: the Storefront intake's configuration, draws and boundary consumption edges."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

import pytest
from pydantic import ValidationError

from sose.backends.simpy import SimPyBackend
from sose.composition.boundary import BoundaryService
from sose.composition.model import BoundaryMessage, DeliveryStatus
from sose.examples.warehouse_fulfillment import storefront_intake as intake
from sose.examples.warehouse_fulfillment.config import WarehouseFulfillmentConfig
from sose.examples.warehouse_fulfillment.definition import definition
from sose.examples.warehouse_fulfillment.intake_chart import INTAKE_ORDER_TYPE, SHIPMENT_TYPE
from sose.examples.warehouse_fulfillment.intake_config import StorefrontIntake
from sose.examples.warehouse_fulfillment.storefront_intake import (
    backorder_delay,
    reconcile_intake,
    split_items,
)
from sose.jobs.runner import SimulationJob
from sose.persistence.memory import MemoryPersistence

H = timedelta(hours=1)


def test_the_intake_is_omitted_from_the_canonical_configuration():
    canonical = WarehouseFulfillmentConfig()
    assert "storefront_intake" not in canonical.model_dump(mode="json")
    assert "storefront_intake" not in canonical.model_dump_json()
    opted = WarehouseFulfillmentConfig(storefront_intake={})
    assert opted.model_dump(mode="json")["storefront_intake"]["origin_warehouse"] == "dc-main"
    assert definition.describe_config()["defaults"]["storefront_intake"] is None


@pytest.mark.parametrize("values", [
    {"backorder_delay_min": "PT3H", "backorder_delay_max": "PT2H"},
    {"handling_time": "PT12H", "backorder_delay_min": "PT12H"},
    {"split_probability": 1.5},
    {"origin_warehouse": "Main DC"},
])
def test_inconsistent_intakes_are_rejected(values):
    with pytest.raises(ValidationError):
        StorefrontIntake(**values)


def _items(*quantities):
    return [{"line": line, "sku": "tee", "quantity": quantity} for line, quantity in enumerate(quantities)]


def test_single_units_are_never_split_and_split_lines_keep_every_unit():
    always = StorefrontIntake(split_probability=1.0)
    first, later = split_items(_items(1, 2, 5), storefront_order_id="o", intake=always, seed=3)
    assert first[0]["quantity"] == 1 and [item["line"] for item in later] == [1, 2]
    for head, rest, total in zip(first[1:], later, (2, 5), strict=True):
        assert 1 <= head["quantity"] <= total - 1 and head["quantity"] + rest["quantity"] == total
    never = StorefrontIntake(split_probability=0.0)
    assert split_items(_items(4), storefront_order_id="o", intake=never, seed=3) == (_items(4), [])


def test_split_draws_are_keyed_by_seed_order_and_line_only():
    intake = StorefrontIntake(split_probability=0.5)
    draws = {seed: split_items(_items(*[3] * 12), storefront_order_id="o", intake=intake, seed=seed)
             for seed in (1, 2)}
    assert draws[1] == split_items(_items(*[3] * 12), storefront_order_id="o", intake=intake, seed=1)
    assert draws[1] != draws[2]


def test_the_backorder_delay_stays_in_its_range():
    intake = StorefrontIntake(backorder_delay_min=3 * H, backorder_delay_max=5 * H)
    delays = {backorder_delay(intake, storefront_order_id=f"o{i}", seed=9) for i in range(20)}
    assert all(3 * H <= delay <= 5 * H for delay in delays) and len(delays) > 1


def test_the_intake_does_not_run_with_a_workload():
    job = SimulationJob(job_id="wf", definition=definition, persistence=MemoryPersistence(),
                        backend_factory=lambda at: SimPyBackend(origin=at))
    with pytest.raises(ValueError, match="storefront_intake replaces"):
        job.initialize({"storefront_intake": {}},
                       workload={"arrival": {"kind": "poisson", "rate": 1.0}, "horizon": {"max_cases": 2}})


def _message(key: str, *, at, destination="warehouse_fulfillment", contract="storefront.order_released",
             source="storefront"):
    return BoundaryMessage.create(
        contract_name=contract, contract_version=1, source_domain=source, source_identity=key,
        destination_domain=destination, occurrence_key="release", correlation_id=f"flow-{key}",
        causation_id=None, produced_at=at,
        payload={"storefront_order_id": key, "released_at": at.isoformat(),
                 "items": [{"line": 0, "sku": "mug", "quantity": 1}]})


def test_reconcile_receives_due_releases_resumes_its_own_claim_and_skips_a_foreign_one():
    store = MemoryPersistence()
    config = definition.parse_config({"storefront_intake": {}})
    now = config.start_at + H
    _, engine = definition.build_runtime(store, config, now, 1, "wf")
    service = BoundaryService(store)
    messages = {key: _message(key, at=now - H / 2) for key in ("fresh", "mine", "foreign")}
    for message in (*messages.values(), _message("later", at=now + H),
                    _message("elsewhere", at=now, destination="logistics"),
                    _message("other-contract", at=now, contract="storefront.order_placed"),
                    _message("other-source", at=now, source="marketplace")):
        service.publish(message)
    for owner, key in (("wf", "mine"), ("someone-else", "foreign")):
        assert service.claim_next(owner_id=owner, now=now, lease_duration=H,
                                  message_id=messages[key].message_id) is not None

    assert reconcile_intake(store, engine, config) == 2
    received = sorted(e.attributes["storefront_order_id"] for e in store.entities()
                      if e.entity_type == INTAKE_ORDER_TYPE)
    assert received == ["fresh", "mine"]
    assert len([e for e in store.entities() if e.entity_type == SHIPMENT_TYPE]) == 2
    # A second pass at the same time receives nothing new; the foreign claim is still live.
    assert reconcile_intake(store, engine, config) == 0


def test_a_non_positive_quantity_is_refused():
    with pytest.raises(ValueError, match="line 1 has a non-positive quantity: 0"):
        split_items(_items(2, 0), storefront_order_id="o", intake=StorefrontIntake(), seed=3)


def test_the_intake_refuses_a_paused_job():
    with pytest.raises(ValidationError, match="auto_progress_fulfillment"):
        WarehouseFulfillmentConfig(storefront_intake={}, auto_progress_fulfillment=False)


def test_the_message_identity_is_derived_without_reading_the_order():
    from sose.examples.storefront.release_handoff import release_message_id

    at = WarehouseFulfillmentConfig().start_at
    assert release_message_id("order-1") == _message("order-1", at=at).message_id


def _one_release():
    store = MemoryPersistence()
    config = definition.parse_config({"storefront_intake": {}})
    now = config.start_at + H
    _, engine = definition.build_runtime(store, config, now, 1, "wf")
    message = _message("crash", at=now - H / 2)
    BoundaryService(store).publish(message)
    return store, engine, config, message


def _received(store):
    kinds = Counter(e.entity_type for e in store.entities())
    return kinds[INTAKE_ORDER_TYPE], kinds[SHIPMENT_TYPE], len(store.scheduled_work())


def test_a_crash_inside_the_consumption_rolls_back_and_the_retry_receives_once(monkeypatch):
    store, engine, config, _ = _one_release()
    original = intake._Receive.__call__

    def crash_after_partial_work(self, message, uow):
        original(self, message, uow)  # entities saved and commands scheduled in the open transaction
        raise RuntimeError("worker died before the acknowledgement")

    monkeypatch.setattr(intake._Receive, "__call__", crash_after_partial_work)
    with pytest.raises(RuntimeError, match="worker died"):
        reconcile_intake(store, engine, config)
    assert _received(store) == (0, 0, 0)
    with store.transaction() as uow:
        (delivery,) = uow.boundary_deliveries()
    assert delivery.status is DeliveryStatus.CLAIMED and delivery.claim_owner_id == "wf"

    monkeypatch.setattr(intake._Receive, "__call__", original)
    assert reconcile_intake(store, engine, config) == 1  # resumes its own live claim
    assert _received(store) == (1, 1, 4)  # receive, plan (#1029), ship and ship_fully
    with store.transaction() as uow:
        (delivery,) = uow.boundary_deliveries()
    assert (delivery.status, delivery.attempts) == (DeliveryStatus.CONSUMED, 1)


def test_a_crash_after_the_acknowledgement_is_not_received_again(monkeypatch):
    store, engine, config, _ = _one_release()
    consume = BoundaryService.consume

    def consume_then_crash(self, **kwargs):
        consume(self, **kwargs)
        raise RuntimeError("tick died before it committed")

    monkeypatch.setattr(BoundaryService, "consume", consume_then_crash)
    with pytest.raises(RuntimeError, match="tick died"):
        reconcile_intake(store, engine, config)
    monkeypatch.setattr(BoundaryService, "consume", consume)
    assert reconcile_intake(store, engine, config) == 0  # the retried tick finds it consumed
    assert _received(store) == (1, 1, 4)  # receive, plan (#1029), ship and ship_fully
