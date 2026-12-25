"""#1023: the promise and item-return configuration, the keyed return plan and SF-09 to SF-11."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from sose.examples.storefront.config import DeliveryPromise, ItemReturns, StorefrontConfig
from sose.examples.storefront.foundation import ORDER
from sose.examples.storefront.item_returns import (
    partial_refund,
    plan_lines,
    return_id,
    return_line_id,
)
from sose.examples.storefront.orders import _promise
from sose.examples.storefront.return_audit import return_violations
from sose.examples.storefront.return_chart import RETURN, RETURN_LINE
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, WORKLOAD, of_type, run

QUICK = {**COMPRESSED, "item_returns": {"second_return_after": "PT30M"}}


def test_the_promise_and_the_item_returns_are_opt_in_with_assumed_defaults():
    config = StorefrontConfig()
    assert config.delivery_promise is None and config.item_returns is None
    dumped = config.model_dump()
    assert "delivery_promise" not in dumped and "item_returns" not in dumped
    configured = StorefrontConfig(**QUICK, delivery_promise={})
    assert configured.delivery_promise == DeliveryPromise() and configured.delivery_promise.days == (3, 6)
    assert configured.item_returns.second_return_after == timedelta(minutes=30)
    assert configured.item_returns.model_dump(exclude={"second_return_after"}) == ItemReturns().model_dump(
        exclude={"second_return_after"})
    assert {"delivery_promise", "item_returns"} <= set(configured.model_dump())


@pytest.mark.parametrize(("config", "message"), [
    ({"delivery_promise": {"days": (5, 2)}}, "ordered pair"),
    ({"delivery_promise": {"days": (-1, 2)}}, "ordered pair"),
    ({"delivery_promise": {"days": (1, 400)}}, "ordered pair"),
    ({"delivery_promise": {"missing_probability": 1.5}}, "less than or equal"),
    ({"item_returns": {"line_probability": -0.1}}, "greater than or equal"),
    ({"item_returns": {"unknown": 1}}, "Extra inputs"),
    ({"item_returns": {}}, "fit in the return window"),
    ({"item_returns": {"second_return_after": "PT1M"}}, "at least one tick_step"),
])
def test_an_inconsistent_promise_or_return_policy_is_refused(config, message):
    with pytest.raises(ValidationError, match=message):
        StorefrontConfig(**COMPRESSED, **config)


def test_the_promise_is_placement_plus_whole_days_or_absent():
    now = datetime(2027, 6, 7, 10, 25, tzinfo=UTC)
    assert _promise(now, None) == {}
    assert _promise(now, 0) == {"promised_delivery_at": now.isoformat()}
    assert _promise(now, 2) == {"promised_delivery_at": "2027-06-09T10:25:00+00:00"}


class _Fixed:
    """Draws by mechanism prefix; ``default`` for any other mechanism."""

    def __init__(self, default: float = 0.0, **prefixes: float) -> None:
        self.default, self.prefixes = default, prefixes
        self.asked: list[str] = []

    def __call__(self, mechanism: str) -> float:
        self.asked.append(mechanism)
        return self.prefixes.get(mechanism.split(":")[0], self.default)


LINES = [["tee", 3, 2500], ["mug", 1, 1200]]


def _config(**returns):
    return StorefrontConfig(**COMPRESSED, item_returns={"second_return_after": "PT30M", **returns})


def test_a_partial_return_takes_some_units_of_some_items():
    draws = _Fixed(return_line=0.9, return_pick=0.0, return_quantity=0.4, refund_partial=0.9,
                   return_reason_missing=0.9, return_line_reason=0.0)
    [line] = plan_lines(_config(line_probability=0.5), draws, LINES, {}, 1)
    assert line == {"line": 0, "sku": "tee", "quantity": 2, "unit_price_minor": 2500,
                    "refund_due_minor": 5000, "reason": "changed_mind"}
    assert "return_pick:1" in draws.asked  # no line drew in: the pick chose one


def test_the_refund_may_be_partial_and_the_reason_missing():
    draws = _Fixed(return_line=0.0, return_quantity=0.99, refund_partial=0.0, return_reason_missing=0.0)
    lines = plan_lines(_config(partial_refund_probability=0.5, partial_refund_share=0.3), draws, LINES, {}, 1)
    assert [(x["line"], x["quantity"], x["refund_due_minor"], x["reason"]) for x in lines] == [
        (0, 3, 2250, None), (1, 1, 360, None)]
    assert not [m for m in draws.asked if m.startswith("return_line_reason")]


@pytest.mark.parametrize(("value", "share", "due"), [
    (700, 0.57, 399),  # a float product gives 398.99999999999994
    (100, 0.29, 29), (1000, 0.07, 70), (300, 0.1, 30), (3, 1 / 3, 0),
    (999, 0.5, 499), (12345, 1.0, 12345), (12345, 0.0, 0), (1, 0.999999, 0),
])
def test_a_partial_refund_is_floored_exactly(value, share, due):
    assert partial_refund(value, share) == due


def test_a_second_return_takes_only_units_not_yet_returned():
    draws = _Fixed(item_return_second=0.0, return_line=0.0, return_quantity=0.99, refund_partial=0.9,
                   return_reason_missing=0.9)
    [line] = plan_lines(_config(second_return_probability=0.5), draws, LINES, {0: 1, 1: 1}, 2)
    assert (line["line"], line["quantity"], line["refund_due_minor"]) == (0, 2, 5000)
    assert plan_lines(_config(second_return_probability=0.5), draws, LINES, {0: 3, 1: 1}, 2) == []
    skipped = _Fixed(item_return_second=0.7)
    assert plan_lines(_config(second_return_probability=0.5), skipped, LINES, {}, 2) == []
    assert skipped.asked == ["item_return_second"]


def test_the_return_identities_key_the_order_item():
    first, second = return_id("order", 1), return_id("order", 2)
    assert first != second and return_line_id(first, 0) != return_line_id(first, 1) != return_line_id(second, 1)


@pytest.fixture(scope="module")
def sound():
    store = MemoryPersistence()
    workload = {**WORKLOAD, "decisions": {"after_purchase": {"keep_order": 0.3, "cancel_order": 0.1,
                                                             "return_order": 0.6}}}
    run(store, config={**QUICK, "item_returns": {"second_return_after": "PT30M", "second_return_probability": 1.0},
                       "delivery_promise": {"days": (0, 1)}}, ticks=40, workload=workload)
    assert of_type(store, RETURN_LINE) and return_violations(store) == []
    return store


def _copy(store, change) -> MemoryPersistence:
    copied = MemoryPersistence()
    with copied.transaction() as uow:
        for item in store.entities():
            uow.save_entity(change(item))
        for event in store.events():
            uow.append_event(event)
    return copied


def _set(target, **attributes):
    def change(entity):
        if entity.id == target.id:
            entity.attributes = {**entity.attributes, **attributes}
        return entity
    return change


def test_sf09_more_units_returned_than_delivered_is_reported(sound):
    line = of_type(sound, RETURN_LINE)[0]
    order = sound.entity(ORDER, line.attributes["order_id"])
    quantity = order.attributes["lines"][line.attributes["line"]][1]
    broken = _copy(sound, _set(line, quantity=quantity + 1, refund_due_minor=0))
    assert [p for p in return_violations(broken) if p.startswith("SF-09")] and all(
        order.id in p for p in return_violations(broken))


def test_sf09_a_return_before_the_delivery_is_reported(sound):
    line = of_type(sound, RETURN_LINE)[0]
    order_id = line.attributes["order_id"]
    early = MemoryPersistence()
    with early.transaction() as uow:
        for item in sound.entities():
            uow.save_entity(item)
        for event in sound.events():
            if not (event.entity_id == order_id and event.payload.get("trigger") == "deliver"):
                uow.append_event(event)
    problems = return_violations(early)
    assert problems and all(p.startswith(f"SF-09 order {order_id}") and "0 delivered" in p for p in problems)


def test_sf10_a_refund_above_the_price_or_a_foreign_item_is_reported(sound):
    line = of_type(sound, RETURN_LINE)[0]
    price = line.attributes["quantity"] * line.attributes["unit_price_minor"]
    assert return_violations(_copy(sound, _set(line, refund_due_minor=price + 1))) == [
        f"SF-10 return line {line.id} refunds {price + 1} for {line.attributes['quantity']} units"]
    assert return_violations(_copy(sound, _set(line, refund_due_minor=-1)))[0].startswith("SF-10")
    assert return_violations(_copy(sound, _set(line, sku="nothing"))) == [
        f"SF-10 return line {line.id} names no item of order {line.attributes['order_id']}"]
    assert return_violations(_copy(sound, _set(line, line=99)))[0].startswith("SF-10")


def test_sf11_a_promise_before_the_placement_is_reported(sound):
    order = next(o for o in of_type(sound, ORDER) if o.attributes.get("promised_delivery_at"))
    early = (datetime.fromisoformat(order.attributes["placed_at"]) - timedelta(seconds=1)).isoformat()
    assert return_violations(_copy(sound, _set(order, promised_delivery_at=early))) == [
        f"SF-11 order {order.id} is promised before its placement"]


def test_the_return_charts_are_registered_only_with_item_returns():
    from sose.examples.catalog import metric_domain_catalog
    from sose.examples.storefront.return_chart import (
        StorefrontReturnChart,
        StorefrontReturnLineChart,
    )
    from sose.statecharts.topology import graph_from_statechart

    def edges(chart):
        return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}

    assert edges(StorefrontReturnChart) == {("pending", "request", "requested"), ("requested", "receive", "received")}
    assert edges(StorefrontReturnLineChart) == {("pending", "request", "requested"), ("requested", "receive", "received")}
    definition = metric_domain_catalog().get("storefront")
    assert not {entry.name for entry in definition.registered_entity_types} & {RETURN, RETURN_LINE}
    plain, configured = StorefrontConfig(), StorefrontConfig(**QUICK)
    _, engine = definition.build_runtime(MemoryPersistence(), plain, plain.start_at, 0, "x")
    assert not engine.registry.supports(RETURN)
    _, engine = definition.build_runtime(MemoryPersistence(), configured, configured.start_at, 0, "x")
    assert engine.registry.supports(RETURN) and engine.registry.supports(RETURN_LINE)


def test_the_due_window_reads_cases_by_arrival_not_all_of_them():
    from types import SimpleNamespace

    from sose.examples.storefront.item_returns import _Cases

    start = datetime(2027, 6, 7, 9, tzinfo=UTC)
    arrivals = [start + timedelta(minutes=10 * index) for index in range(64)]
    read: list[int] = []
    cases = _Cases.__new__(_Cases)
    cases.created = len(arrivals)
    cases.at = lambda index: read.append(index) or SimpleNamespace(
        attributes={"arrived_at": arrivals[index].isoformat()})
    found = [case.attributes["arrived_at"] for case in cases.arrived_between(arrivals[40], arrivals[43])]
    assert found == [at.isoformat() for at in arrivals[41:44]]
    assert len(read) < 16  # a binary search, then the window and one case past it
    assert list(cases.arrived_between(arrivals[-1], arrivals[-1] + timedelta(hours=1))) == []


def test_returned_units_add_up_the_earlier_returns_of_each_line():
    from types import SimpleNamespace

    from sose.examples.storefront.item_returns import returned_units

    order = SimpleNamespace(id="order", attributes={"lines": LINES})
    first, second = return_id("order", 1), return_id("order", 2)
    stored = {return_line_id(first, 0): 1, return_line_id(second, 0): 1}
    reads = SimpleNamespace(entity=lambda _type, entity_id: None if entity_id not in stored else SimpleNamespace(
        attributes={"quantity": stored[entity_id]}))
    assert returned_units(reads, order, 1) == {}
    assert returned_units(reads, order, 2) == {0: 1}
    assert returned_units(reads, order, 3) == {0: 2}
