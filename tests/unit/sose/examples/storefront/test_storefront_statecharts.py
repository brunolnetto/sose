"""#737: the storefront StateCharts, their guards and their registration."""
from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.examples.catalog import metric_domain_catalog
from sose.examples.storefront.config import ORIGIN
from sose.examples.storefront.entities import StorefrontCart, StorefrontOrder
from sose.examples.storefront.foundation import REGISTERED_ENTITY_TYPES, act, build_runtime
from sose.examples.storefront.statecharts import (
    StorefrontCartChart,
    StorefrontCategoryChart,
    StorefrontCheckoutChart,
    StorefrontOrderChart,
    StorefrontPaymentChart,
    StorefrontReservationChart,
    StorefrontSessionChart,
    StorefrontSkuChart,
)
from sose.examples.storefront.workload_chart import POINT_OF, StorefrontVisitChart
from sose.persistence.memory import MemoryPersistence
from sose.statecharts.topology import graph_from_statechart


def _edges(chart):
    return {(e.source, e.event, t) for e in graph_from_statechart(chart()).edges for t in e.targets}


def test_the_domain_registers_every_canonical_chart_and_no_workload_chart():
    definition = metric_domain_catalog().get("storefront")
    names = {entry.name for entry in definition.registered_entity_types}
    assert names == {entry.name for entry in REGISTERED_ENTITY_TYPES}
    assert "storefront_workload_visit" not in names
    assert definition.workload.case_entity_type.name == "storefront_workload_visit"


@pytest.mark.parametrize(("chart", "edges"), [
    (StorefrontSkuChart, {("listed", "delist", "delisted"), ("listed", "classify", "listed")}),
    (StorefrontCategoryChart, {("drafted", "publish", "published")}),
    (StorefrontSessionChart, {("scheduled", "start", "browsing"), ("browsing", "view", "browsing"),
                              ("browsing", "end", "ended")}),
    (StorefrontCartChart, {("open", "add_item", "open"), ("open", "remove_item", "open"),
                           ("open", "begin_checkout", "checking_out"), ("checking_out", "resume", "open"),
                           ("checking_out", "convert", "converted"), ("open", "abandon", "abandoned"),
                           ("checking_out", "abandon", "abandoned")}),
    (StorefrontCheckoutChart, {("started", "reserve", "awaiting_payment"), ("started", "reject", "unavailable"),
                               ("awaiting_payment", "complete", "completed"),
                               ("awaiting_payment", "decline", "declined"),
                               ("awaiting_payment", "abandon", "abandoned")}),
    (StorefrontPaymentChart, {("requested", "authorize", "authorized"), ("requested", "decline", "declined")}),
    (StorefrontReservationChart, {("held", "commit", "committed"), ("held", "release", "released"),
                                  ("committed", "release", "released"), ("committed", "transfer", "transferred")}),
    (StorefrontOrderChart, {("placed", "cancel", "cancelled"), ("placed", "release", "released"),
                            ("released", "deliver", "delivered"), ("delivered", "request_return", "returning"),
                            ("returning", "receive_return", "returned"), ("delivered", "close", "closed")}),
])
def test_each_chart_has_exactly_its_specified_transitions(chart, edges):
    assert _edges(chart) == edges


def test_the_visit_chart_samples_only_its_decision_events():
    edges = _edges(StorefrontVisitChart)
    assert ("pending", "arrive", "shopping") in edges and ("shopping", "depart", "departed") in edges
    decisions = {e for _, e, _ in edges} - {"arrive", "depart"}
    assert decisions == set(POINT_OF)
    policy = StorefrontVisitChart.sose_transition_policy
    assert not policy.is_probabilistically_eligible("arrive")
    assert not policy.is_probabilistically_eligible("depart")


def _machine(chart, **attributes):
    machine = chart()
    machine.model.attributes = dict(attributes)
    return machine


@pytest.mark.parametrize(("event", "payload"), [
    ("add_item", {"sku": "tee", "quantity": 0}), ("add_item", {"sku": "tee", "quantity": 1.5}),
    ("add_item", {"sku": "", "quantity": 1}), ("remove_item", {"sku": "mug"}),
    ("begin_checkout", {"checkout_id": "c"}),
])
def test_cart_guards_refuse_invalid_lines_and_empty_checkouts(event, payload):
    machine = _machine(StorefrontCartChart, lines=[], checkout_ids=[])
    if event == "remove_item":
        machine.send("add_item", sku="tee", quantity=1)
    with pytest.raises(TransitionNotAllowed):
        machine.send(event, **payload)


def test_a_cart_merges_quantities_and_removes_whole_lines():
    machine = _machine(StorefrontCartChart, lines=[], checkout_ids=[])
    machine.send("add_item", sku="tee", quantity=1)
    machine.send("add_item", sku="mug", quantity=2)
    machine.send("add_item", sku="tee", quantity=2)
    assert machine.model.attributes["lines"] == [["tee", 3], ["mug", 2]]
    machine.send("remove_item", sku="tee", at_step=4)
    assert machine.model.attributes["lines"] == [["mug", 2]]
    assert machine.model.attributes["last_removal"] == [4, "tee"]
    with pytest.raises(TransitionNotAllowed):
        machine.send("begin_checkout")
    machine.send("begin_checkout", checkout_id="c1")
    machine.send("resume")
    assert machine.model.attributes["open_checkout_id"] is None
    assert machine.model.attributes["checkout_ids"] == ["c1"]


@pytest.mark.parametrize(("chart", "path", "event", "payload"), [
    (StorefrontCheckoutChart, [], "reject", {"reason": "card_expired"}),
    (StorefrontCheckoutChart, ["reserve"], "decline", {"reason": "out_of_stock"}),
    (StorefrontCheckoutChart, ["reserve"], "complete", {}),
    (StorefrontPaymentChart, [], "decline", {"reason": "changed_mind"}),
    (StorefrontOrderChart, [], "cancel", {"reason": "wrong_size"}),
    (StorefrontOrderChart, ["release", "deliver"], "request_return", {"reason": "found_cheaper"}),
    (StorefrontOrderChart, ["release"], "cancel", {"reason": "changed_mind"}),
    (StorefrontReservationChart, ["release"], "commit", {}),
    (StorefrontSessionChart, ["start"], "view", {}),
])
def test_reasons_come_from_their_own_vocabulary_and_states_are_enforced(chart, path, event, payload):
    machine = _machine(chart)
    for step in path:
        machine.send(step)
    with pytest.raises(TransitionNotAllowed):
        machine.send(event, **payload)


def test_an_order_records_its_cancel_and_return_reasons_separately():
    cancelled = _machine(StorefrontOrderChart)
    cancelled.send("cancel", reason="ordered_by_mistake")
    assert cancelled.model.attributes == {"cancel_reason": "ordered_by_mistake"}
    returned = _machine(StorefrontOrderChart)
    for step in ("release", "deliver"):
        returned.send(step)
    returned.send("request_return", reason="damaged")
    returned.send("receive_return")
    assert returned.model.attributes == {"return_reason": "damaged"}


def test_a_refused_command_leaves_the_entity_and_the_event_log_unchanged():
    persistence = MemoryPersistence()
    context, engine = build_runtime(persistence, owner_id="charts", now=ORIGIN)
    order = context.entities.create(StorefrontOrder, key=("charts",), state="placed", attributes={})
    cart = context.entities.create(StorefrontCart, key=("charts",), state="open",
                                   attributes={"lines": [], "checkout_ids": []})
    with persistence.transaction() as uow:
        uow.save_entity(order)
        uow.save_entity(cart)
    with pytest.raises(TransitionNotAllowed):
        act(engine, order, "close", session="charts", step=0)
    with pytest.raises(TransitionNotAllowed):
        act(engine, cart, "begin_checkout", session="charts", step=0, checkout_id="c")
    assert persistence.entity("storefront_order", order.id).state == "placed"
    assert persistence.entity("storefront_cart", cart.id).version == 0
    assert persistence.events() == ()
