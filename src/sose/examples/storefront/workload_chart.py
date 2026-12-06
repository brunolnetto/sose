"""The workload visit chart and its decision points (#737, ADR-0012).

The visit is ``shopping`` from its arrival until its session ends; every
decision is a self-transition, so the chart records each choice as an ordinary
transition and never encodes an outcome in its state. A decision command
carries its ``visit`` (the session step), and the chart keeps ``[visit, event]``
in ``choices``: a step retried after a crash replays the decisions it already
took instead of reading a state the interrupted run changed. No metric reads
the visit. Weights are assumed.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.api import probabilistic_transitions
from sose.workload.decisions import DecisionPoint

CASE_TYPE = "storefront_workload_visit"

WEIGHTS = {
    "view_product": 0.55, "add_to_cart": 0.25, "leave": 0.2,
    "keep_browsing": 0.25, "add_viewed": 0.1, "remove_item": 0.1, "checkout": 0.35, "abandon_cart": 0.2,
    "submit_payment": 0.85, "abandon_checkout": 0.15,
    "authorize": 0.9, "decline": 0.1,
    "keep_order": 0.82, "cancel_order": 0.06, "return_order": 0.12,
}


@probabilistic_transitions(WEIGHTS, excluded_events={"arrive", "depart"})
class StorefrontVisitChart(StateChart):
    pending = State(initial=True)
    shopping = State()
    departed = State(final=True)

    arrive = pending.to(shopping)
    depart = shopping.to(departed)

    view_product = shopping.to.itself()
    add_to_cart = shopping.to.itself()
    leave = shopping.to.itself()
    keep_browsing = shopping.to.itself()
    add_viewed = shopping.to.itself()
    remove_item = shopping.to.itself()
    checkout = shopping.to.itself()
    abandon_cart = shopping.to.itself()
    submit_payment = shopping.to.itself()
    abandon_checkout = shopping.to.itself()
    authorize = shopping.to.itself()
    decline = shopping.to.itself()
    keep_order = shopping.to.itself()
    cancel_order = shopping.to.itself()
    return_order = shopping.to.itself()

    def on_transition(self, event, visit: object = None, **_kwargs: object) -> None:
        if visit is not None:
            self.model.attributes["choices"] = [*self.model.attributes.get("choices", []), [visit, str(event)]]


def _point(name: str, *events: str) -> DecisionPoint:
    return DecisionPoint(name, frozenset(events), always_enabled=True)


BROWSE = _point("browse", "view_product", "add_to_cart", "leave")
CART = _point("cart", "keep_browsing", "add_viewed", "remove_item", "checkout", "abandon_cart")
PAY = _point("pay", "submit_payment", "abandon_checkout")
AUTHORIZATION = _point("authorization", "authorize", "decline")
AFTER_PURCHASE = _point("after_purchase", "keep_order", "cancel_order", "return_order")

POINT_OF = {event: point for point in (BROWSE, CART, PAY, AUTHORIZATION, AFTER_PURCHASE) for event in point.candidates}
