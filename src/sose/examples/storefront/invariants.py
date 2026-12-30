"""Invariants of a Storefront run (#737), checked on persisted records only.

- **SF-01** At no time do the reservations of a SKU take more units than its
  allocation (replayed from each reservation's creation and release times).
- **SF-02** Every order has exactly one completed checkout, one authorized
  payment for its value, and a converted cart of the same session.
- **SF-03** A cancelled order's units are released; a released (handed-over)
  order's units are transferred; an order is cancelled only before its release.
- **SF-04** A session has at most one open checkout, and a checkout that did not
  complete holds no unit.
- **SF-07** (opt-in accounts, #1021) An order linked to an account names a
  registered account, the same as its session's, and is not placed before the
  account's creation.
- **SF-08** (opt-in accounts) An account's revisions are numbered 1..n; the first
  takes effect at the registration, each later one at the instant its
  predecessor is superseded, no two at one instant, and only the last is
  effective (or, for a closed account, ended at the closure): no gap and no
  overlap.
- **SF-09**, **SF-10**, **SF-11** (opt-in delivery promise and item returns,
  #1023): returned units never exceed the delivered units of an order item, a
  refund due never exceeds the price of the returned units, and a promise never
  precedes its order (``return_audit.py``).
- **SF-12** (opt-in campaign contacts, #1024): an order is linked, from its
  first transition, to exactly the contacts its account (or, for a guest, its
  visit) recorded before the placement; each linked contact is at or before its
  recording and has the campaign identity of its link (``contact_links.py``).
- **SF-13** (opt-in account closure, #1061): nothing of a closed account starts
  at or after its closure, and nothing of its orders or their returns acts after
  it (``account_closure.py``).
"""

from __future__ import annotations

from collections import Counter, defaultdict

from sose.core.entity_reads import entity_reads_of

from .accounts import account_violations
from .contact_links import contact_violations
from .foundation import CART, CHECKOUT, ORDER, PAYMENT, RESERVATION, SKU, cart_id, payment_id
from .return_audit import return_violations

TRANSITION = "entity.state_transition"
_UNIT_STATES = {"placed": {"committed"}, "cancelled": {"released"}}
_ENDED_UNSOLD = frozenset({"declined", "unavailable", "abandoned"})


def _timeline(persistence) -> dict[str, list[tuple]]:
    persistence = entity_reads_of(persistence)
    released = {e.entity_id: e.occurred_at for e in persistence.events()
                if e.name == TRANSITION and e.entity_type == RESERVATION and e.payload.get("trigger") == "release"}
    moves: dict[str, list[tuple]] = defaultdict(list)
    for entity in persistence.entities():
        if entity.entity_type == RESERVATION:
            quantity, sku = int(entity.attributes["quantity"]), entity.attributes["sku"]
            moves[sku].append((entity.created_at, 1, quantity))
            if entity.id in released:
                moves[sku].append((released[entity.id], 0, -quantity))
    return moves


def _allocation(persistence) -> list[str]:
    persistence = entity_reads_of(persistence)
    limits = {e.attributes["sku_key"]: int(e.attributes["allocation"])
              for e in persistence.entities() if e.entity_type == SKU}
    violations = []
    for sku, moves in _timeline(persistence).items():
        taken = 0
        for at, _order, delta in sorted(moves):  # releases (0) before takes (1) at the same time
            taken += delta
            if taken > limits[sku]:
                violations.append(f"SF-01 {sku} takes {taken} > {limits[sku]} units at {at.isoformat()}")
    return violations


def _payment(persistence, order, checkout) -> list[str]:
    persistence = entity_reads_of(persistence)
    payment = persistence.entity(PAYMENT, payment_id(checkout.id))
    if checkout.state != "completed" or payment is None or payment.state != "authorized":
        return [f"SF-02 order {order.id} lacks a completed checkout or an authorized payment"]
    if payment.attributes["amount_minor"] != order.attributes["merchandise_value_minor"]:
        return [f"SF-02 order {order.id} value differs from its authorization"]
    return []


def _units(persistence, checkout_id_: str) -> list:
    persistence = entity_reads_of(persistence)
    return [r for r in persistence.entities()
            if r.entity_type == RESERVATION and r.attributes["checkout_id"] == checkout_id_]


def _order(persistence, order) -> list[str]:
    persistence = entity_reads_of(persistence)
    checkout = persistence.entity(CHECKOUT, order.attributes["checkout_id"])
    problems = _payment(persistence, order, checkout)
    cart = persistence.entity(CART, cart_id(order.attributes["session_id"]))
    if cart is None or cart.state != "converted" or cart.attributes["order_id"] != order.id:
        problems.append(f"SF-02 order {order.id} has no converted cart")
    states = {r.state for r in _units(persistence, checkout.id)}
    if states != _UNIT_STATES.get(order.state, {"transferred"}):
        problems.append(f"SF-03 order {order.id} ({order.state}) has units {sorted(states)}")
    return problems


def _holds_after_ending(persistence, checkout) -> bool:
    held = [r for r in _units(persistence, checkout.id) if r.state != "released"]
    return checkout.state in _ENDED_UNSOLD and bool(held)


def _checkouts(persistence) -> list[str]:
    persistence = entity_reads_of(persistence)
    checkouts = [e for e in persistence.entities() if e.entity_type == CHECKOUT]
    open_by_session = Counter(c.attributes["session_id"] for c in checkouts
                              if c.state in {"started", "awaiting_payment"})
    problems = [f"SF-04 checkout {c.id} ({c.state}) still holds units" for c in checkouts
                if _holds_after_ending(persistence, c)]
    return problems + [f"SF-04 session {s} has {n} open checkouts" for s, n in open_by_session.items() if n > 1]


def violations(persistence) -> list[str]:
    """Every invariant violation of the persisted run; empty when the run is sound."""
    persistence = entity_reads_of(persistence)
    orders = [e for e in persistence.entities() if e.entity_type == ORDER]
    return [*_allocation(persistence), *(p for o in orders for p in _order(persistence, o)),
            *_checkouts(persistence), *account_violations(persistence), *return_violations(persistence),
            *contact_violations(persistence)]
