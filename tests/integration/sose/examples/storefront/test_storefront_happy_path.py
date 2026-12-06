"""#737: the canonical storefront sessions, from the first view to the order's last outcome."""
from __future__ import annotations

from datetime import timedelta

import pytest

from sose.examples.storefront.config import ORIGIN
from sose.examples.storefront.foundation import (
    CART,
    CHECKOUT,
    ORDER,
    PAYMENT,
    SESSION,
    cart_id,
    checkout_id,
    order_id,
    payment_id,
    reservation_id,
    session_id,
)
from sose.examples.storefront.invariants import violations
from sose.examples.storefront.simulation import run_happy_path
from tests.support.storefront import COMPRESSED, M, transitions

H = timedelta(hours=1)


@pytest.fixture(scope="module")
def store():
    return run_happy_path(ticks=60, config=COMPRESSED)


def _at(minutes: int):
    return ORIGIN + minutes * M


def _get(store, entity_type, entity_id):
    entity = store.entity(entity_type, entity_id)
    assert entity is not None
    return entity


def test_every_session_ends_and_no_work_is_left(store):
    shoppers = ["browser", "abandoner", "buyer", "collector", "latecomer", "canceller"]
    assert [_get(store, SESSION, session_id(s)).state for s in shoppers] == ["ended"] * 6
    assert store.scheduled_work() == ()
    assert violations(store) == []


def test_a_session_starts_at_its_offset_and_acts_once_a_step(store):
    browser = session_id("browser")
    assert transitions(store, browser) == [("start", _at(10)), ("view", _at(10)), ("view", _at(15)),
                                           ("end", _at(20))]
    assert _get(store, SESSION, browser).attributes["views"] == ["tee", "mug"]
    assert store.entity(CART, cart_id(browser)) is None


def test_a_cart_records_adds_and_removals_and_is_abandoned_when_the_shopper_leaves(store):
    cart = _get(store, CART, cart_id(session_id("abandoner")))
    assert transitions(store, cart.id) == [("add_item", _at(15)), ("add_item", _at(25)),
                                           ("remove_item", _at(30)), ("abandon", _at(35))]
    assert cart.state == "abandoned" and cart.attributes["lines"] == [["tee", 1]]


def test_a_declined_payment_reopens_the_cart_and_a_second_checkout_places_the_order(store):
    buyer = session_id("buyer")
    first, second = checkout_id(buyer, 4), checkout_id(buyer, 6)
    assert transitions(store, first) == [("reserve", _at(35)), ("decline", _at(40))]
    assert _get(store, CHECKOUT, first).attributes["reason"] == "insufficient_funds"
    assert transitions(store, payment_id(first)) == [("decline", _at(40))]
    assert [t for t, _ in transitions(store, reservation_id(first, "hoodie"))] == ["release"]
    assert transitions(store, second) == [("reserve", _at(45)), ("complete", _at(50))]
    assert transitions(store, cart_id(buyer))[-3:] == [("resume", _at(40)), ("begin_checkout", _at(45)),
                                                     ("convert", _at(50))]
    order = _get(store, ORDER, order_id(second))
    assert order.attributes["lines"] == [["hoodie", 2, 6000], ["tee", 1, 2500]]
    assert (order.attributes["merchandise_value_minor"], order.attributes["units"]) == (14500, 3)
    assert _get(store, PAYMENT, payment_id(second)).attributes["amount_minor"] == 14500
    assert order.attributes["placed_at"] == _at(50).isoformat()


def test_the_returned_order_follows_the_windows_to_the_minute(store):
    order = order_id(checkout_id(session_id("buyer"), 6))
    placed = _at(50)
    assert transitions(store, order) == [
        ("release", placed + 30 * M), ("deliver", placed + 30 * M + H),
        ("request_return", placed + 30 * M + 2 * H), ("receive_return", placed + 30 * M + 2 * H + 30 * M)]
    assert _get(store, ORDER, order).attributes["return_reason"] == "wrong_size"
    assert [t for t, _ in transitions(store, reservation_id(checkout_id(session_id("buyer"), 6), "tee"))] == [
        "commit", "transfer"]


def test_a_kept_order_closes_when_its_return_window_ends(store):
    order = order_id(checkout_id(session_id("collector"), 2))
    placed = _at(35)
    assert transitions(store, order)[-1] == ("close", placed + 30 * M + H + 2 * H)
    assert _get(store, ORDER, order).state == "closed"


def test_the_last_poster_goes_to_the_collector_and_the_latecomer_is_refused(store):
    collector, latecomer = session_id("collector"), session_id("latecomer")
    assert transitions(store, reservation_id(checkout_id(collector, 2), "poster"))[0] == ("commit", _at(35))
    refused = checkout_id(latecomer, 2)
    assert transitions(store, refused) == [("reject", _at(35))]
    assert _get(store, CHECKOUT, refused).attributes["reason"] == "out_of_stock"
    # The scripted payment is then inapplicable: the shopper gives up and the cart is abandoned.
    assert transitions(store, cart_id(latecomer))[-2:] == [("resume", _at(35)), ("abandon", _at(40))]
    assert transitions(store, latecomer)[-1] == ("end", _at(40))


def test_a_cancelled_order_returns_its_units_inside_the_cancellation_window(store):
    checkout = checkout_id(session_id("canceller"), 2)
    order = _get(store, ORDER, order_id(checkout))
    assert transitions(store, order.id) == [("cancel", _at(45) + 10 * M)]
    assert order.attributes["cancel_reason"] == "found_cheaper"
    assert transitions(store, reservation_id(checkout, "mug")) == [("commit", _at(45)), ("release", _at(55))]
