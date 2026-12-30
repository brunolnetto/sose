"""Workload mode of the Storefront domain (#737, ADR-0012): a population of visits.

Each workload case is one visit, of its own entity type and chart, so the
canonical charts and bytes stay unchanged. A case arrives (``pending ->
shopping``) at its sampled arrival time; its session starts at the next planning
boundary with a view of a sampled SKU, and then each step takes one decision at
the point the session's observable state calls for:

- ``browse`` (no line in the cart): ``view_product``, ``add_to_cart`` (the SKU
  last viewed) or ``leave``;
- ``cart`` (a non-empty open cart): ``keep_browsing``, ``add_viewed``,
  ``remove_item`` (the last line), ``checkout`` or ``abandon_cart``;
- ``pay`` (a checkout awaiting payment): ``submit_payment`` or
  ``abandon_checkout``; a submitted payment then gets the provider's answer at
  ``authorization`` (``authorize`` or ``decline``), and a placed order the
  shopper's ``after_purchase`` intention (``keep_order``, ``cancel_order``,
  ``return_order``).

Every candidate of a point is enabled whenever the point is reached. Draws are
keyed by the case and the session step (ADR-0012 §3), never by tick or worker;
each decision command is consumed at most once. The visit ``departs`` when its
session ends. The weights are assumed model parameters (EvidenceClass
``assumed``); the ``authorization`` weights stand for the payment provider.
With the opt-in customer accounts (#1021), a visit may sign in to an account
before its session starts (``accounts.py``), and (#1061) the order it places
may change the account's profile at its placement. With
``accounts.closed_account_visits`` ``"leave"``, a visit that picked a closed
account records it as ``closed_account_id`` and leaves at its first step. With the opt-in delivery promise
(#1023), an authorized order is promised a sampled number of days (or none);
with the opt-in item returns, a ``return_order`` intention becomes returns by
order item, requested at their time (``item_returns.py``). With the opt-in
campaign contacts (#1024), a visit records the contacts that led to it before
its session starts, and an order is linked to the contacts that preceded its
placement at its first transition (``campaign_contacts.py``, ``contact_links.py``).
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from itertools import accumulate

from sose.api import Entity, EntityType
from sose.core.entity_reads import entity_reads_of
from sose.workload.arrivals import draw
from sose.workload.decisions import decide
from sose.workload.driver import CURSOR_TYPE, cursor_id
from sose.workload.driver import case_id as workload_case_id
from sose.workload.support import WorkloadSupport

from .account_closure import LEAVES_CLOSED
from .accounts import link_account, revise_at_checkout
from .assortment import seed_assortment
from .campaign_contacts import record_contacts
from .contact_links import link_due_orders
from .foundation import SESSION, act, seed_listings, session_id
from .item_returns import request_due_returns
from .script import Action
from .shopping import cart_of, start, step
from .workload_chart import (
    AFTER_PURCHASE,
    AUTHORIZATION,
    BROWSE,
    CART,
    CASE_TYPE,
    PAY,
    POINT_OF,
    StorefrontVisitChart,
)


def create_case(context, *, key, index, arrived_at, attributes) -> Entity:
    return context.entities.create(Entity, key=key, entity_type=CASE_TYPE, state="pending",
                                   attributes=dict(attributes))


def seed(persistence, config, *, owner_id: str) -> None:
    seed_listings(persistence, owner_id=owner_id, now=config.start_at, skus=config.skus)
    seed_assortment(persistence, owner_id=owner_id, config=config)


def _pick(run, index: int, mechanism: str, weights: dict[str, float]) -> str:
    keys = [key for key, weight in weights.items() if weight > 0]
    cumulative = list(accumulate(weights[key] for key in keys))
    u = draw(run.spec, domain=run.domain, index=index, mechanism=mechanism)
    return keys[min(bisect_right(cumulative, u * cumulative[-1]), len(keys) - 1)]


def _removed(cart, index: int) -> str:
    """The last line, or the line this step already removed (a retried step)."""
    removal = cart.attributes.get("last_removal")
    return removal[1] if removal is not None and removal[0] == index else cart.attributes["lines"][-1][0]


class _Visit:
    """The decisions of one case, at one session step."""

    def __init__(self, persistence, engine, config, run, case_id: str):
        self.persistence, self.engine, self.config, self.run = persistence, engine, config, run
        self.case_id = case_id

    def _decide(self, point, visit: int) -> str:
        case = self.persistence.entity(CASE_TYPE, self.case_id)
        chosen = decide(self.engine, case, point=point, spec=self.run.spec, domain=self.run.domain, visit=visit)
        command = self.engine.context.commands.create(
            chosen.event, target=case, correlation_id=case.id, payload={"visit": visit},
            key=("sose.workload.decision", case.id, point.name, visit))
        self.engine.dispatch(command, once=True)
        return chosen.event

    def _pick(self, mechanism: str, weights: dict[str, float]) -> str:
        case = self.persistence.entity(CASE_TYPE, self.case_id)
        return _pick(self.run, int(case.attributes["workload_index"]), mechanism, weights)

    def _sku(self, index: int) -> str:
        return self._pick(f"sku:{index}", {sku.key: sku.weight for sku in self.config.skus})

    def _browse(self, session, index: int) -> Action:
        event = self._decide(BROWSE, index)
        if event == "view_product":
            return Action("view", sku=self._sku(index))
        if event == "add_to_cart":
            return Action("add", sku=session.attributes["last_viewed"])
        return Action("leave")

    def _cart(self, session, cart, index: int) -> Action:
        event = self._decide(CART, index)
        actions = {"keep_browsing": lambda: Action("view", sku=self._sku(index)),
                   "add_viewed": lambda: Action("add", sku=session.attributes["last_viewed"]),
                   "remove_item": lambda: Action("remove", sku=_removed(cart, index)),
                   "checkout": lambda: Action("checkout"), "abandon_cart": lambda: Action("leave")}
        return actions[event]()

    def _after(self, index: int) -> Action:
        event = self._decide(AFTER_PURCHASE, index)
        if event == "cancel_order":
            return Action("cancel", reason=self._pick(f"cancel_reason:{index}", self.config.cancel_reasons))
        if event == "return_order" and self.config.item_returns is not None:
            return Action("return_items")
        if event == "return_order":
            return Action("return", reason=self._pick(f"return_reason:{index}", self.config.return_reasons))
        return Action("keep")

    def _pay(self, index: int) -> tuple[Action, Action | None]:
        if self._decide(PAY, index) == "abandon_checkout":
            return Action("leave"), None
        if self._decide(AUTHORIZATION, index) == "decline":
            reason = self._pick(f"decline_reason:{index}", self.config.decline_reasons)
            return Action("decline", reason=reason), None
        return Action("authorize", promised_days=self._promised_days()), self._after(index)

    def _promised_days(self) -> int | None:
        """The whole days the order is promised for, ``None`` without a promise (#1023)."""
        promise = self.config.delivery_promise
        if promise is None:
            return None
        case = self.persistence.entity(CASE_TYPE, self.case_id)
        index = int(case.attributes["workload_index"])
        if draw(self.run.spec, domain=self.run.domain, index=index, mechanism="promise_missing") \
                < promise.missing_probability:
            return None
        low, high = promise.days
        u = draw(self.run.spec, domain=self.run.domain, index=index, mechanism="promise_days")
        return min(low + int(u * (high - low + 1)), high)

    def _point(self, persistence, session, index: int):
        """The point this step decides at: the one it already used, or the one its state calls for."""
        persistence = entity_reads_of(persistence)
        case = persistence.entity(CASE_TYPE, self.case_id)
        taken = [event for visit, event in case.attributes.get("choices", []) if visit == index]
        if taken:
            return POINT_OF[taken[0]]
        cart = cart_of(persistence, session.id)
        if cart is not None and cart.state == "checking_out":
            return PAY
        return CART if cart is not None and cart.attributes["lines"] else BROWSE

    def choose(self, persistence, session, index: int) -> tuple[Action, Action | None]:
        if index == 0 and LEAVES_CLOSED in session.attributes:  # #1061: it picked a closed account
            return Action("leave"), None
        if index == 0:
            return Action("view", sku=self._sku(0)), None
        point = self._point(persistence, session, index)
        if point is PAY:
            return self._pay(index)
        if point is CART:
            return self._cart(session, cart_of(persistence, session.id), index), None
        return self._browse(session, index), None


def _advance(persistence, engine, config, case, run) -> None:
    persistence = entity_reads_of(persistence)
    session = persistence.entity(SESSION, session_id(case.id))
    if session is None or session.state == "scheduled":
        account, closed = link_account(persistence, engine, config.accounts, run, case)
        record_contacts(persistence, engine, config.campaign_contacts, run, case, account)
        signed_in = {} if account is None else {"account_id": account}
        if closed is not None and config.accounts.closed_account_visits == "leave":
            signed_in[LEAVES_CLOSED] = closed
        start(persistence, engine, case.id, {"case_id": case.id, **signed_in})
    step(persistence, engine, config, case.id, _Visit(persistence, engine, config, run, case.id).choose)
    revise_at_checkout(persistence, engine, config.accounts, run, case)
    session = persistence.entity(SESSION, session_id(case.id))
    if session.state == "ended":
        act(engine, case, "depart", session=session.id, step=0)


def _recent_cases(persistence, engine, config, run) -> list[Entity]:
    """Cases whose session may still act: arrivals of the last session lifetime."""
    persistence = entity_reads_of(persistence)
    cursor = persistence.entity(CURSOR_TYPE, cursor_id(engine.owner_id))
    created = 0 if cursor is None else int(cursor.attributes["next_index"])
    cutoff = engine.context.clock.now - config.tick_step - (config.session_timeout_steps + 1) * config.step_interval
    cases = []
    for index in range(created - 1, -1, -1):
        case = persistence.entity(CASE_TYPE, workload_case_id(engine.owner_id, run.domain, run.spec,
                                                              run.support, index))
        if datetime.fromisoformat(case.attributes["arrived_at"]) < cutoff:
            break
        cases.append(case)
    return cases[::-1]


def reconcile_cases(persistence, engine, backend, config, case_ids, run) -> None:
    """Advance every visit that has arrived and not departed, in arrival order."""
    for case in _recent_cases(persistence, engine, config, run):
        if case.state == "shopping":
            _advance(persistence, engine, config, case, run)
    if config.item_returns is not None:
        request_due_returns(persistence, engine, config, run)
    link_due_orders(persistence, engine, config, run)


workload_support = WorkloadSupport(
    case_entity_type=EntityType(CASE_TYPE, StorefrontVisitChart),
    arrival_command="arrive",
    create_case=create_case,
    reconcile_cases=reconcile_cases,
    attributes={
        # A label carried for attribution joins with the marketing funnel (#733); no behaviour.
        "traffic_source": frozenset({"categorical", "constant"}),
    },
    seed=seed,
    decision_points={point.name: point for point in (BROWSE, CART, PAY, AUTHORIZATION, AFTER_PURCHASE)},
)
