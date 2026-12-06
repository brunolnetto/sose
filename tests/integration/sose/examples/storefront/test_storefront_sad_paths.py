"""#737: sad paths of the storefront: abandonment, refusals, contention, late cancellation, replay."""
from __future__ import annotations

import pytest
from statemachine.exceptions import TransitionNotAllowed

from sose.examples.storefront import shopping
from sose.examples.storefront.config import ORIGIN
from sose.examples.storefront.foundation import (
    CART,
    CHECKOUT,
    ORDER,
    RESERVATION,
    act,
    cart_id,
    checkout_id,
    order_id,
    reservation_id,
    session_id,
)
from sose.examples.storefront.invariants import violations
from sose.examples.storefront.simulation import delist
from sose.examples.storefront.stock import available
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, M, data, job, run, runtime, transitions


def _sessions(*sessions):
    return {**COMPRESSED, "sessions": [
        {"key": key, "start_offset": f"PT{offset}M", "actions": list(actions)} for key, offset, actions in sessions]}


POSTER = ("view:poster", "add:poster", "checkout")


def test_leaving_during_payment_abandons_the_checkout_and_releases_its_units():
    store = MemoryPersistence()
    run(store, config=_sessions(("quitter", 10, ("view:tee", "add:tee:2", "checkout", "leave"))), ticks=12)
    sid = session_id("quitter")
    checkout = checkout_id(sid, 2)
    assert transitions(store, checkout) == [("reserve", ORIGIN + 20 * M), ("abandon", ORIGIN + 25 * M)]
    assert transitions(store, reservation_id(checkout, "tee")) == [("release", ORIGIN + 25 * M)]
    assert store.entity(CART, cart_id(sid)).state == "abandoned"
    assert available(store, "tee") == 500
    assert violations(store) == []


def test_a_held_unit_refuses_a_rival_and_its_release_serves_a_later_one():
    store = MemoryPersistence()
    config = _sessions(("a-first", 10, (*POSTER, "pay:decline:card_expired")),
                       ("b-rival", 10, (*POSTER, "pay:authorize")),
                       ("c-later", 15, (*POSTER, "pay:authorize")))
    run(store, config=config, ticks=14)
    first, rival, later = (checkout_id(session_id(k), 2) for k in ("a-first", "b-rival", "c-later"))
    assert transitions(store, first) == [("reserve", ORIGIN + 20 * M), ("decline", ORIGIN + 25 * M)]
    # Same boundary, (offset, key) order: a-first reserved the only unit, so b-rival is refused.
    assert transitions(store, rival) == [("reject", ORIGIN + 20 * M)]
    assert store.entity(CHECKOUT, rival).attributes["reason"] == "out_of_stock"
    # At 09:25 a-first's decline releases the unit before c-later reserves it.
    assert transitions(store, later) == [("reserve", ORIGIN + 25 * M), ("complete", ORIGIN + 30 * M)]
    assert store.entity(ORDER, order_id(later)) is not None
    assert available(store, "poster") == 0
    assert violations(store) == []


def test_with_two_units_the_rival_is_served_too():
    store = MemoryPersistence()
    skus = [{"key": "poster", "unit_price_minor": 3000, "allocation": 2}]
    config = {**_sessions(("a-first", 10, (*POSTER, "pay:authorize")), ("b-rival", 10, (*POSTER, "pay:authorize"))),
              "skus": skus}
    run(store, config=config, ticks=10)
    assert [t for t, _ in transitions(store, checkout_id(session_id("b-rival"), 2))] == ["reserve", "complete"]


def test_a_delisted_sku_is_refused_at_checkout():
    store = MemoryPersistence()
    config = _sessions(("late-fan", 10, (*POSTER, "pay:authorize")))
    current = run(store, config=config, ticks=3)
    engine, _, _ = runtime(store, config=config)
    assert delist(store, engine, "poster").state == "delisted"
    for index in range(3, 8):
        current.run_trigger(trigger_id=f"t{index}")
    refused = checkout_id(session_id("late-fan"), 2)
    assert store.entity(CHECKOUT, refused).state == "unavailable"
    assert store.entity(CHECKOUT, refused).attributes["reason"] == "delisted"
    assert store.entity(RESERVATION, reservation_id(refused, "poster")) is None


def test_an_order_handed_to_fulfilment_can_no_longer_be_cancelled():
    store = MemoryPersistence()
    config = _sessions(("buyer", 10, ("view:mug", "add:mug", "checkout", "pay:authorize")))
    run(store, config=config, ticks=12)
    order = store.entity(ORDER, order_id(checkout_id(session_id("buyer"), 2)))
    assert order.state == "released"
    engine, _, _ = runtime(store, config=config)
    before = data(store)
    with pytest.raises(TransitionNotAllowed):
        act(engine, order, "cancel", session="late", step=0, reason="changed_mind")
    assert data(store) == before


@pytest.mark.parametrize(("event", "payload"), [
    ("cancel", {"reason": "no_reason_given"}), ("cancel", {}),
])
def test_a_cancellation_needs_a_known_reason(event, payload):
    store = MemoryPersistence()
    config = _sessions(("buyer", 10, ("view:mug", "add:mug", "checkout", "pay:authorize")))
    run(store, config=config, ticks=7)
    order = store.entity(ORDER, order_id(checkout_id(session_id("buyer"), 2)))
    assert order.state == "placed"
    engine, _, _ = runtime(store, config=config)
    with pytest.raises(TransitionNotAllowed):
        act(engine, order, event, session="x", step=0, **payload)
    assert store.entity(ORDER, order.id).state == "placed"


def test_a_script_that_runs_out_leaves_at_its_next_step():
    store = MemoryPersistence()
    run(store, config=_sessions(("glancer", 10, ("view:tee", "add:tee"))), ticks=6)
    sid = session_id("glancer")
    assert transitions(store, sid)[-1] == ("end", ORIGIN + 20 * M)
    assert transitions(store, cart_id(sid))[-1] == ("abandon", ORIGIN + 20 * M)


def test_performing_every_step_twice_changes_nothing(monkeypatch):
    reference = MemoryPersistence()
    run(reference, config=COMPRESSED, ticks=60)
    original = shopping.perform

    def twice(*args):
        original(*args)
        original(*args)

    monkeypatch.setattr(shopping, "perform", twice)
    replayed = MemoryPersistence()
    run(replayed, config=COMPRESSED, ticks=60)
    assert data(replayed) == data(reference)


def test_a_crash_after_a_steps_effects_recovers_to_the_same_data(monkeypatch):
    """The retry re-runs the step: its effects are idempotent, so nothing happens twice."""
    reference = MemoryPersistence()
    run(reference, config=COMPRESSED, ticks=60)
    store = MemoryPersistence()
    current = job(store)
    current.initialize(COMPRESSED)
    original, crashed = shopping.perform, []

    def crash_after(persistence, engine, config, sid, step, action, after):
        original(persistence, engine, config, sid, step, action, after)
        if action.kind in {"checkout", "authorize", "decline"} and (sid, step) not in crashed:
            crashed.append((sid, step))
            raise RuntimeError("process died after the step's effects")

    monkeypatch.setattr(shopping, "perform", crash_after)
    for index in range(60):
        recover = False
        while True:  # several sessions may crash at the same boundary
            try:
                current.run_trigger(trigger_id=f"t{index}", recover=recover)
                break
            except RuntimeError as exc:
                assert "process died" in str(exc)
                current, recover = job(store), True
    assert len(crashed) >= 8
    assert data(store) == data(reference)
