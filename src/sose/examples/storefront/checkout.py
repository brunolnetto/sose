"""Checkout, reservation and the payment attempt (#737), shared by both run modes.

Every step is idempotent. Records have deterministic identities and are saved
only when absent; every transition is dispatched at most once per (record,
event, shopper step). A step re-run after a crash therefore completes what the
interrupted run left undone and repeats nothing. Steps touching several
records are ordered so that the record a retry inspects is written last:

- **begin:** save the checkout with its quoted lines, freeze the cart, then
  reserve every line in one transaction (or refuse it) and move the checkout;
- **authorize:** authorize the payment, save the order, commit the
  reservations, complete the checkout, convert the cart (``orders.place``);
- **decline / abandon:** end the payment and the checkout, release the
  reservations, reopen (or abandon) the cart.
"""

from __future__ import annotations

from sose.core.entity_reads import entity_reads_of

from .entities import StorefrontCheckout, StorefrontPayment, StorefrontReservation
from .foundation import (
    CART,
    CHECKOUT,
    NAMESPACE,
    RESERVATION,
    SKU,
    act,
    cart_id,
    checkout_id,
    payment_id,
    require,
    reservation_id,
    save_new,
    sku_id,
)
from .stock import refusal


def open_checkout(persistence, cart):
    """The checkout the cart is frozen for, or ``None``."""
    checkout = cart.attributes.get("open_checkout_id")
    return None if checkout is None else require(persistence, CHECKOUT, checkout)


def _quote(persistence, cart) -> list[list]:
    lines = []
    for sku, quantity in cart.attributes["lines"]:
        listing = require(persistence, SKU, sku_id(sku))
        lines.append([sku, quantity, int(listing.attributes["unit_price_minor"])])
    return lines


def reservations(persistence, checkout) -> list:
    persistence = entity_reads_of(persistence)
    return [require(persistence, RESERVATION, reservation_id(checkout.id, sku))
            for sku, _q, _p in checkout.attributes["lines"]
            if persistence.entity(RESERVATION, reservation_id(checkout.id, sku)) is not None]


def _reserve(persistence, engine, checkout, step: int):
    session = checkout.attributes["session_id"]
    lines = checkout.attributes["lines"]
    if len(reservations(persistence, checkout)) < len(lines):
        reason = refusal(persistence, lines)
        if reason is not None:
            return act(engine, checkout, "reject", session=session, step=step, reason=reason)
        save_new(persistence, engine.owner_id, *(
            engine.context.entities.create(StorefrontReservation, key=(NAMESPACE, checkout.id, sku),
                                           state="held", attributes={
                                               "checkout_id": checkout.id, "session_id": session,
                                               "sku": sku, "quantity": quantity})
            for sku, quantity, _price in lines))
    return act(engine, checkout, "reserve", session=session, step=step)


def begin(persistence, engine, session: str, step: int):
    """Open a checkout of the cart at this step and reserve its lines (or refuse them)."""
    persistence = entity_reads_of(persistence)
    cart = require(persistence, CART, cart_id(session))
    checkout = persistence.entity(CHECKOUT, checkout_id(session, step))
    if checkout is None:
        lines = _quote(persistence, cart)
        checkout = engine.context.entities.create(
            StorefrontCheckout, key=(NAMESPACE, session, step), state="started", attributes={
                "session_id": session, "cart_id": cart.id, "step": step, "lines": lines,
                "merchandise_value_minor": sum(q * p for _s, q, p in lines),
                "units": sum(q for _s, q, _p in lines)})
        save_new(persistence, engine.owner_id, checkout)
    act(engine, cart, "begin_checkout", session=session, step=step, checkout_id=checkout.id)
    if checkout.state == "started":
        checkout = _reserve(persistence, engine, checkout, step)
    if checkout.state == "unavailable":
        act(engine, require(persistence, CART, cart.id), "resume", session=session, step=step)
    return checkout


def request_payment(persistence, engine, checkout):
    """The one authorization request of a checkout awaiting payment."""
    payment = engine.context.entities.create(
        StorefrontPayment, key=(NAMESPACE, checkout.id), state="requested", attributes={
            "checkout_id": checkout.id, "session_id": checkout.attributes["session_id"],
            "amount_minor": checkout.attributes["merchandise_value_minor"]})
    save_new(persistence, engine.owner_id, payment)
    return require(persistence, payment.entity_type, payment_id(checkout.id))


def release_all(persistence, engine, checkout, step: int) -> None:
    session = checkout.attributes["session_id"]
    for reservation in reservations(persistence, checkout):
        if reservation.state in {"held", "committed"}:
            act(engine, reservation, "release", session=session, step=step)


def decline(persistence, engine, checkout, step: int, reason: str) -> None:
    """The provider declined: the checkout fails, its units return, the cart reopens."""
    session = checkout.attributes["session_id"]
    act(engine, request_payment(persistence, engine, checkout), "decline", session=session, step=step,
        reason=reason)
    act(engine, checkout, "decline", session=session, step=step, reason=reason)
    release_all(persistence, engine, checkout, step)
    act(engine, require(persistence, CART, checkout.attributes["cart_id"]), "resume", session=session,
        step=step)


def abandon(persistence, engine, checkout, step: int) -> None:
    """The shopper left during payment: the checkout is abandoned and its units return."""
    act(engine, checkout, "abandon", session=checkout.attributes["session_id"], step=step)
    release_all(persistence, engine, checkout, step)
