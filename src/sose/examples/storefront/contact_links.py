"""Links of the orders to the campaign contacts that preceded them (#1024).

With ``StorefrontConfig.campaign_contacts`` set, an order is linked to every
contact recorded before its placement: by the visits of the order's account,
or by its own visit for a guest. Each link is a ``storefront_order_contact``.
An order may have no link, one or several; no linked contact is later than the
order.

The links are created and ``linked`` at the order's **first transition**
(``release`` when the cancellation window ends, or ``cancel``), in the same tick,
not at the placement: the export carries the entities a transition names, and
an order has no transition before then, so every exported link names an
exported order. Which contacts precede an order is fixed at its placement
(their recording instant is before it), so linking later changes nothing.

Finding the orders due reads only the visits that arrived within one session
lifetime and one tick before ``now`` minus the transition's offset (as the item
returns do). Linking an account's order reads the run's contacts once per tick
that links one (an O(state) scan, like the boundary scans of #1042); a guest's
contacts are read by identity. Every link has a deterministic identity, is saved
at most once and transitions at most once, so a restarted or recovered run
equals a continuous one.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from sose.core.entity_reads import entity_reads_of

from .campaign_contacts import contact_id
from .contact_chart import CONTACT, ORDER_CONTACT
from .entities import StorefrontOrderContact
from .foundation import (
    CART,
    NAMESPACE,
    ORDER,
    SESSION,
    act,
    cart_id,
    entity_id,
    require,
    save_new,
    session_id,
)
from .item_returns import _Cases


def order_contact_id(order: str, contact: str) -> str:
    return entity_id(ORDER_CONTACT, order, contact)


class ContactIndex:
    """The contacts of a run: an account's by one scan (on first use), a visit's by identity."""

    def __init__(self, reads) -> None:
        self.reads = reads
        self._by_account: dict[str, list] | None = None

    def of_account(self, account: str) -> list:
        if self._by_account is None:
            self._by_account = defaultdict(list)
            for entity in self.reads.entities():
                if entity.entity_type == CONTACT and entity.attributes["account_id"] is not None:
                    self._by_account[entity.attributes["account_id"]].append(entity)
        return self._by_account.get(account, [])

    def of_visit(self, visit: str) -> list:
        found, sequence = [], 1
        while (contact := self.reads.entity(CONTACT, contact_id(visit, sequence))) is not None:
            found.append(contact)
            sequence += 1
        return found


def preceding_contacts(index: ContactIndex, order, visit: str) -> list:
    """The contacts recorded before ``order``'s placement, of its account or (a guest) its visit."""
    account = order.attributes.get("account_id")
    candidates = index.of_visit(visit) if account is None else index.of_account(account)
    placed = datetime.fromisoformat(order.attributes["placed_at"])
    return sorted((c for c in candidates if c.created_at < placed),
                  key=lambda c: (c.attributes["contacted_at"], c.id))


def _link(persistence, engine, index: ContactIndex, order, visit: str) -> None:
    links = [engine.context.entities.create(
        StorefrontOrderContact, key=(NAMESPACE, order.id, contact.id), state="pending", attributes={
            "order_id": order.id, "contact_id": contact.id, "campaign_key": contact.attributes["campaign_key"],
            "channel": contact.attributes["channel"], "contacted_at": contact.attributes["contacted_at"]})
        for contact in preceding_contacts(index, order, visit)]
    save_new(persistence, engine.owner_id, *links)
    for link in links:
        act(engine, require(persistence, ORDER_CONTACT, link.id), "link", session=order.attributes["session_id"],
            step=0)


def first_transition_offset(config, order):
    """How long after its placement an order first transitions: ``cancel`` or ``release``."""
    return config.cancel_after if order.state == "cancelled" else config.cancellation_window


def _order_of(reads, case):
    cart = reads.entity(CART, cart_id(session_id(case.id)))
    if cart is None or cart.attributes.get("order_id") is None:
        return None
    return require(reads, ORDER, cart.attributes["order_id"])


def link_due_orders(persistence, engine, config, run) -> None:
    """Link every order whose first transition happened in this tick (idempotent)."""
    if config.campaign_contacts is None:
        return
    reads = entity_reads_of(persistence)
    now, step = engine.context.clock.now, config.tick_step
    # A visit places its order at most one session lifetime after its arrival.
    lifetime = step + (config.session_timeout_steps + 1) * config.step_interval
    cases, index = _Cases(reads, engine, run), ContactIndex(reads)
    for offset in (config.cancel_after, config.cancellation_window):
        for case in cases.arrived_between(now - offset - step - lifetime, now - offset):
            order = _order_of(reads, case)
            if order is None or order.state == "placed" or first_transition_offset(config, order) != offset:
                continue
            if now - step < datetime.fromisoformat(order.attributes["placed_at"]) + offset <= now:
                _link(persistence, engine, index, order, case.id)


def _link_problems(reads, link) -> list[str]:
    order = reads.entity(ORDER, link.attributes["order_id"])
    contact = reads.entity(CONTACT, link.attributes["contact_id"])
    if order is None or contact is None:
        return [f"SF-12 link {link.id} names a missing order or contact"]
    problems = []
    if not datetime.fromisoformat(contact.attributes["contacted_at"]) <= contact.created_at \
            < datetime.fromisoformat(order.attributes["placed_at"]):
        problems.append(f"SF-12 contact {contact.id} does not precede order {order.id}")
    account = order.attributes.get("account_id")
    owner, expected = ("account_id", account) if account is not None else ("session_id", order.attributes["session_id"])
    if contact.attributes[owner] != expected:
        problems.append(f"SF-12 contact {contact.id} belongs to neither the account nor the visit of {order.id}")
    if (link.attributes["campaign_key"], link.attributes["channel"]) != (
            contact.attributes["campaign_key"], contact.attributes["channel"]):
        problems.append(f"SF-12 link {link.id} names another campaign than its contact")
    return problems


def _expected_links(reads, index: ContactIndex, order) -> set[str]:
    """The links an order must have: none before its first transition, then one per preceding contact."""
    if order.state == "placed":
        return set()
    visit = require(reads, SESSION, order.attributes["session_id"]).attributes["case_id"]
    return {order_contact_id(order.id, contact.id) for contact in preceding_contacts(index, order, visit)}


def _completeness_problems(reads, orders: list, links: dict[str, set[str]]) -> list[str]:
    index = ContactIndex(reads)
    problems = []
    for order in orders:
        expected, actual = _expected_links(reads, index, order), links.get(order.id, set())
        if actual != expected:
            problems.append(f"SF-12 order {order.id} ({order.state}) is linked to {len(actual)} contacts, "
                            f"not the {len(expected)} recorded before its placement")
    return problems


def contact_violations(persistence) -> list[str]:
    """SF-12 (opt-in campaign contacts): each order is linked to exactly the contacts that precede it."""
    reads = entity_reads_of(persistence)
    problems, orders, contacts = [], [], False
    links: dict[str, set[str]] = defaultdict(set)
    for entity in reads.entities():
        if entity.entity_type == ORDER_CONTACT:
            problems.extend(_link_problems(reads, entity))
            links[entity.attributes["order_id"]].add(entity.id)
        elif entity.entity_type == ORDER:
            orders.append(entity)
        contacts = contacts or entity.entity_type == CONTACT
    return problems + (_completeness_problems(reads, orders, links) if contacts else [])
