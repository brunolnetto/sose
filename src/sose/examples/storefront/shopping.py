"""Shopper sessions step by step (#737), shared by both run modes.

A session starts at a planning boundary (step 0) and then acts once every
``step_interval``: step ``k`` is at ``started_at + k * step_interval``, so the
step index is derived from the logical time and never stored. Each step runs
one ``Action``: canonical mode reads it from the script, workload mode derives
it from sampled decisions (and, on a retry, from the decisions it already took
at that step, never from a state the interrupted run had already changed).
Every effect is idempotent (``checkout.py``) and ending the session is always a
step's last effect, so re-running a step, or recovering one that crashed,
repeats nothing. After ``session_timeout_steps`` steps the shopper leaves.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sose.core.entity_reads import entity_reads_of

from .checkout import abandon, begin, decline, open_checkout
from .entities import StorefrontCart, StorefrontSession
from .foundation import (
    CART,
    CHECKOUT,
    NAMESPACE,
    SESSION,
    act,
    cart_id,
    require,
    save_new,
    session_id,
)
from .orders import place
from .script import Action

# (persistence, session, step) -> the step's action and, for a placed order, what follows it
Choose = Callable[..., tuple[Action, Action | None]]


def start(persistence, engine, shopper: str, attributes: dict | None = None):
    """Create and start the session of ``shopper`` now (idempotent)."""
    now = engine.context.clock.now
    session = engine.context.entities.create(StorefrontSession, key=(NAMESPACE, shopper), state="scheduled",
                                             attributes={
        "shopper": shopper, **(attributes or {}), "started_at": now.isoformat(), "views": [],
        "last_viewed": None})
    save_new(persistence, engine.owner_id, session)
    return act(engine, require(persistence, SESSION, session.id), "start", session=session.id, step=0)


def step_index(session, now: datetime, interval) -> int | None:
    """The step ``session`` takes at ``now``, or ``None`` when it takes none."""
    elapsed = now - datetime.fromisoformat(session.attributes["started_at"])
    if session.state != "browsing" or elapsed % interval:
        return None
    return elapsed // interval


def cart_of(persistence, session_id_: str):
    persistence = entity_reads_of(persistence)
    return persistence.entity(CART, cart_id(session_id_))


def _add(persistence, engine, sid: str, step: int, action: Action) -> None:
    cart = cart_of(persistence, sid)
    if cart is None:
        cart = engine.context.entities.create(StorefrontCart, key=(NAMESPACE, sid), state="open", attributes={
            "session_id": sid, "lines": [], "open_checkout_id": None, "checkout_ids": [], "order_id": None})
        save_new(persistence, engine.owner_id, cart)
    act(engine, cart, "add_item", session=sid, step=step, sku=action.sku, quantity=action.quantity)


def _leave(persistence, engine, sid: str, step: int) -> None:
    cart = cart_of(persistence, sid)
    if cart is not None and cart.state in {"open", "checking_out"}:
        checkout = open_checkout(persistence, cart)
        if checkout is not None and checkout.state in {"awaiting_payment", "abandoned"}:
            abandon(persistence, engine, checkout, step)
        act(engine, cart, "abandon", session=sid, step=step)
    act(engine, require(persistence, SESSION, sid), "end", session=sid, step=step)


def _pay(persistence, engine, config, sid: str, step: int, action: Action, after: Action | None) -> None:
    cart = cart_of(persistence, sid)
    checkouts = [] if cart is None else cart.attributes["checkout_ids"]
    checkout = require(persistence, CHECKOUT, checkouts[-1]) if checkouts else None
    if checkout is None or checkout.state not in {"awaiting_payment", "completed", "declined"}:
        # Nothing awaits payment (the reservation was refused): the shopper gives up.
        _leave(persistence, engine, sid, step)
    elif action.kind == "decline":
        decline(persistence, engine, checkout, step, action.reason)
    else:
        place(persistence, engine, config, checkout, step, after or Action("keep"), action.promised_days)
        act(engine, require(persistence, SESSION, sid), "end", session=sid, step=step)


def perform(persistence, engine, config, sid: str, step: int, action: Action, after: Action | None) -> None:
    kind = action.kind
    if kind == "view":
        act(engine, require(persistence, SESSION, sid), "view", session=sid, step=step, sku=action.sku)
    elif kind == "add":
        _add(persistence, engine, sid, step, action)
    elif kind == "remove":
        act(engine, cart_of(persistence, sid), "remove_item", session=sid, step=step, sku=action.sku,
            at_step=step)
    elif kind == "checkout":
        begin(persistence, engine, sid, step)
    elif kind in {"authorize", "decline"}:
        _pay(persistence, engine, config, sid, step, action, after)
    else:
        _leave(persistence, engine, sid, step)


def step(persistence, engine, config, shopper: str, choose: Choose) -> None:
    """Run the step of ``shopper``'s session that is due now, if any."""
    sid = session_id(shopper)
    index = step_index(require(persistence, SESSION, sid), engine.context.clock.now, config.step_interval)
    if index is None:
        return
    if index >= config.session_timeout_steps:
        action, after = Action("leave"), None
    else:
        action, after = choose(persistence, require(persistence, SESSION, sid), index)
    perform(persistence, engine, config, sid, index, action, after)
