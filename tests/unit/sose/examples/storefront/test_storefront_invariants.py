"""#737: the storefront invariant checker accepts a sound run and names each broken invariant."""
from __future__ import annotations

import pytest

from sose.examples.storefront.foundation import (
    CHECKOUT,
    ORDER,
    PAYMENT,
    RESERVATION,
    checkout_id,
    order_id,
    payment_id,
    reservation_id,
    session_id,
)
from sose.examples.storefront.invariants import violations
from sose.examples.storefront.simulation import run_happy_path
from tests.support.storefront import COMPRESSED

BUYER = checkout_id(session_id("buyer"), 6)
CANCELLER = checkout_id(session_id("canceller"), 2)
COLLECTOR = checkout_id(session_id("collector"), 2)
LATECOMER = checkout_id(session_id("latecomer"), 2)


@pytest.fixture
def store():
    return run_happy_path(ticks=60, config=COMPRESSED)


def _edit(store, entity_type, entity_id, *, state=None, created_at=None, **attributes):
    entity = store.entity(entity_type, entity_id)
    entity.state = state or entity.state
    entity.created_at = created_at or entity.created_at
    entity.attributes.update(attributes)
    with store.transaction() as uow:
        uow.save_entity(entity)


def test_a_sound_run_has_no_violation(store):
    assert violations(store) == []


def test_two_overlapping_holds_on_a_single_unit_break_sf01(store):
    # The latecomer's refused checkout pretends to hold the poster while the collector's is committed.
    from sose.examples.storefront.entities import StorefrontReservation

    held = StorefrontReservation(id=reservation_id(LATECOMER, "poster"), state="held", attributes={
        "checkout_id": LATECOMER, "session_id": session_id("latecomer"), "sku": "poster", "quantity": 1})
    held.created_at = held.updated_at = store.entity(CHECKOUT, LATECOMER).created_at
    with store.transaction() as uow:
        uow.save_entity(held)
    found = violations(store)
    assert any(v.startswith("SF-01 poster takes 2 > 1") for v in found)
    assert any(v.startswith("SF-04") for v in found)


def test_two_open_checkouts_in_one_session_break_sf04(store):
    # Exactly two open checkouts: one more than allowed, so a bound of "more than two"
    # would miss it.
    import copy

    latecomer = session_id("latecomer")
    _edit(store, CHECKOUT, LATECOMER, state="started")
    second = copy.deepcopy(store.entity(CHECKOUT, LATECOMER))
    second.id = checkout_id(latecomer, 3)
    with store.transaction() as uow:
        uow.save_entity(second)
    assert f"SF-04 session {latecomer} has 2 open checkouts" in violations(store)


def test_an_order_whose_value_differs_from_its_authorization_breaks_sf02(store):
    _edit(store, PAYMENT, payment_id(BUYER), amount_minor=1)
    assert violations(store) == [f"SF-02 order {order_id(BUYER)} value differs from its authorization"]


def test_an_order_without_an_authorized_payment_breaks_sf02(store):
    _edit(store, PAYMENT, payment_id(COLLECTOR), state="declined")
    message = f"SF-02 order {order_id(COLLECTOR)} lacks a completed checkout or an authorized payment"
    assert violations(store) == [message]


def test_a_cancelled_order_that_keeps_its_units_breaks_sf03(store):
    _edit(store, RESERVATION, reservation_id(CANCELLER, "mug"), state="committed")
    assert violations(store) == [f"SF-03 order {order_id(CANCELLER)} (cancelled) has units ['committed']"]


def test_a_converted_cart_of_another_order_breaks_sf02(store):
    _edit(store, ORDER, order_id(COLLECTOR), session_id=session_id("buyer"))
    assert any("has no converted cart" in v for v in violations(store))
