"""Order placement and the order's storefront lifecycle (#737).

An authorized payment places the order. What the shopper then does with it is
known at placement (a script in canonical mode, a sampled decision in workload
mode) and is turned into durable scheduled work at once, at exact times:

- ``keep``: the order is ``released`` to fulfilment when the cancellation
  window ends, ``delivered`` after the delivery lead time, and ``closed`` when
  the return window ends;
- ``cancel``: the order is ``cancelled`` (with its reason) ``cancel_after`` the
  placement, inside the window, and its reserved units are released;
- ``return``: as ``keep`` up to delivery, then a return is ``requested`` (with
  its reason) ``return_after`` the delivery and ``returned`` after the transit;
- ``return_items`` (workload mode with the opt-in item returns, #1023): as
  ``keep``; the returns are ``storefront_return`` records that ``item_returns.py``
  requests at their time, and the order still closes when the window ends.

The intention is never stored on the order: only its scheduled commands carry
it, and the metrics read the transitions they produce. ``release`` is the
bridge to ``order_to_cash`` (its sales order starts there); ``deliver`` stands in
for the delivery notice that fulfilment sends back after an assumed lead time.
An order placed by a session signed in to a customer account (#1021, opt-in)
carries its ``account_id``; a guest order has no such attribute. With the
opt-in delivery promise (#1023), an order placed with a promise carries its
``promised_delivery_at``; an order without one has no such attribute (null in
the export).
"""

from __future__ import annotations

from datetime import timedelta

from .checkout import request_payment, reservations
from .entities import StorefrontOrder
from .foundation import CART, NAMESPACE, ORDER, SESSION, act, order_id, require, save_new, schedule
from .script import Action


def _schedule_reservations(persistence, engine, checkout, event: str, due_at) -> None:
    session = checkout.attributes["session_id"]
    for reservation in reservations(persistence, checkout):
        schedule(engine, reservation, event, due_at, session=session)


def _schedule_after(persistence, engine, config, checkout, order, after: Action) -> None:
    session = checkout.attributes["session_id"]
    placed_at = engine.context.clock.now
    if after.kind == "cancel":
        cancel_at = placed_at + config.cancel_after
        schedule(engine, order, "cancel", cancel_at, session=session, reason=after.reason)
        _schedule_reservations(persistence, engine, checkout, "release", cancel_at)
        return
    released_at = placed_at + config.cancellation_window
    delivered_at = released_at + config.delivery_lead_time
    schedule(engine, order, "release", released_at, session=session)
    _schedule_reservations(persistence, engine, checkout, "transfer", released_at)
    schedule(engine, order, "deliver", delivered_at, session=session)
    if after.kind == "return":
        requested_at = delivered_at + config.return_after
        schedule(engine, order, "request_return", requested_at, session=session, reason=after.reason)
        schedule(engine, order, "receive_return", requested_at + config.return_transit, session=session)
    else:
        schedule(engine, order, "close", delivered_at + config.return_window, session=session)


def _promise(now, promised_days: int | None) -> dict[str, str]:
    return {} if promised_days is None else {
        "promised_delivery_at": (now + timedelta(days=promised_days)).isoformat()}


def place(persistence, engine, config, checkout, step: int, after: Action, promised_days: int | None = None):
    """Authorize the payment, place the order and schedule what becomes of it."""
    session = checkout.attributes["session_id"]
    act(engine, request_payment(persistence, engine, checkout), "authorize", session=session, step=step)
    account = require(persistence, SESSION, session).attributes.get("account_id")
    order = engine.context.entities.create(StorefrontOrder, key=(NAMESPACE, checkout.id), state="placed",
                                           attributes={
        "session_id": session, "checkout_id": checkout.id, "lines": checkout.attributes["lines"],
        "merchandise_value_minor": checkout.attributes["merchandise_value_minor"],
        "units": checkout.attributes["units"], "placed_at": engine.context.clock.now.isoformat(),
        **({} if account is None else {"account_id": account}),
        **_promise(engine.context.clock.now, promised_days)})
    save_new(persistence, engine.owner_id, order)
    for reservation in reservations(persistence, checkout):
        act(engine, reservation, "commit", session=session, step=step)
    act(engine, checkout, "complete", session=session, step=step, order_id=order.id)
    act(engine, require(persistence, CART, checkout.attributes["cart_id"]), "convert", session=session,
        step=step, order_id=order.id)
    order = require(persistence, ORDER, order_id(checkout.id))
    _schedule_after(persistence, engine, config, checkout, order, after)
    return order
