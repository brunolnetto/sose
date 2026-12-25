"""Opt-in campaign contacts of workload mode, linked to the orders (#1024).

With ``StorefrontConfig.campaign_contacts`` set, a visit records the campaign
contacts that led to it when its session starts. Without it nothing here runs,
so canonical runs and workload runs without contacts are unchanged.

- A visit draws its number of contacts ``n`` from ``count_weights`` (0 leaves
  it unattributed) and, for each, a campaign from ``campaigns``. Contact ``n``
  (``touch`` ``arrival``) is the one that brought the visit, at its session
  start; the earlier ones (``prior``) fall within ``prior_window`` before it,
  in whole seconds, numbered in time order. A contact carries the campaign's
  identity as ``marketing_funnel`` exports it (``campaign_key``, ``channel``),
  the visit, its session and its account (null for a guest).
- When the visit places an order, the order is linked to every contact that
  precedes it: the contacts recorded before the placement by visits of the
  order's account, or by its own visit for a guest. Each link is a
  ``storefront_order_contact``, ``linked`` at the placement. An order may have
  no link, one, or several; no contact is later than its order.

No attribution weight is computed (ADR-0023): the export holds the facts
(campaign, channel, account, instant) and the consumer attributes.

Draws are keyed by the visit's workload index (``sose.workload.arrivals.draw``),
never by tick or worker. Every record has a deterministic identity, is saved at
most once and transitions at most once, so a restarted or recovered run equals
a continuous one.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta
from itertools import accumulate

from sose.core.entity_reads import entity_reads_of
from sose.workload.arrivals import draw

from .accounts import choose
from .contact_chart import CONTACT, ORDER_CONTACT
from .contact_config import CampaignContacts
from .entities import StorefrontCampaignContact, StorefrontOrderContact
from .foundation import (
    CART,
    NAMESPACE,
    ORDER,
    act,
    cart_id,
    entity_id,
    require,
    save_new,
    session_id,
)

ARRIVAL = "arrival"
PRIOR = "prior"


def contact_id(visit: str, sequence: int) -> str:
    """Contact ``sequence`` (1-based, in time order) of a workload visit."""
    return entity_id(CONTACT, visit, sequence)


def order_contact_id(order: str, contact: str) -> str:
    return entity_id(ORDER_CONTACT, order, contact)


def contact_count(u: float, weights: tuple[float, ...]) -> int:
    """The number of contacts ``u`` selects: ``weights[n]`` is the weight of ``n``."""
    cumulative = list(accumulate(weights))
    return min(bisect_right(cumulative, u * cumulative[-1]), len(weights) - 1)


def plan(run, contacts: CampaignContacts, index: int, start: datetime) -> list[tuple[str, str, datetime]]:
    """The (campaign key, channel, instant) of each contact of visit ``index``, in time order."""

    def u(mechanism: str) -> float:
        return draw(run.spec, domain=run.domain, index=index, mechanism=mechanism)

    count = contact_count(u("contact_count"), contacts.count_weights)
    window = int(contacts.prior_window.total_seconds())
    earlier = sorted(start - timedelta(seconds=int(u(f"contact_offset:{n}") * window)) for n in range(1, count))
    channels = {campaign.key: campaign.channel for campaign in contacts.campaigns}
    weights = {campaign.key: campaign.weight for campaign in contacts.campaigns}
    keys = [choose(u(f"contact_campaign:{n}"), weights) for n in range(1, count + 1)]
    return [(key, channels[key], at) for key, at in zip(keys, [*earlier, start][:count], strict=True)]


def record_contacts(persistence, engine, contacts: CampaignContacts | None, run, case,
                    account: str | None) -> None:
    """Record the contacts that led to the visit, before its session starts (idempotent)."""
    if contacts is None:
        return
    session = session_id(case.id)
    planned = plan(run, contacts, int(case.attributes["workload_index"]), engine.context.clock.now)
    created = [engine.context.entities.create(
        StorefrontCampaignContact, key=(NAMESPACE, case.id, sequence), state="pending", attributes={
            "visit_id": case.id, "session_id": session, "account_id": account, "sequence": sequence,
            "touch": ARRIVAL if sequence == len(planned) else PRIOR, "campaign_key": key, "channel": channel,
            "contacted_at": at.isoformat()})
        for sequence, (key, channel, at) in enumerate(planned, start=1)]
    save_new(persistence, engine.owner_id, *created)
    for contact in created:
        act(engine, require(persistence, CONTACT, contact.id), "record", session=session, step=0)


def _visit_contacts(reads, visit: str) -> list:
    found, sequence = [], 1
    while (contact := reads.entity(CONTACT, contact_id(visit, sequence))) is not None:
        found.append(contact)
        sequence += 1
    return found


def preceding_contacts(reads, order, visit: str) -> list:
    """The contacts recorded before ``order``'s placement, of its account or (a guest) its visit."""
    account = order.attributes.get("account_id")
    candidates = _visit_contacts(reads, visit) if account is None else [
        entity for entity in reads.entities()
        if entity.entity_type == CONTACT and entity.attributes["account_id"] == account]
    placed = datetime.fromisoformat(order.attributes["placed_at"])
    return sorted((c for c in candidates if c.created_at < placed),
                  key=lambda c: (c.attributes["contacted_at"], c.id))


def link_order_contacts(persistence, engine, contacts: CampaignContacts | None, case) -> None:
    """Link the order the visit placed, if any, to the contacts that precede it (idempotent)."""
    if contacts is None:
        return
    reads = entity_reads_of(persistence)
    cart = reads.entity(CART, cart_id(session_id(case.id)))
    if cart is None or cart.attributes.get("order_id") is None:
        return
    order = require(reads, ORDER, cart.attributes["order_id"])
    links = [engine.context.entities.create(
        StorefrontOrderContact, key=(NAMESPACE, order.id, contact.id), state="pending", attributes={
            "order_id": order.id, "contact_id": contact.id, "campaign_key": contact.attributes["campaign_key"],
            "channel": contact.attributes["channel"], "contacted_at": contact.attributes["contacted_at"]})
        for contact in preceding_contacts(reads, order, case.id)]
    save_new(persistence, engine.owner_id, *links)
    for link in links:
        act(engine, require(persistence, ORDER_CONTACT, link.id), "link", session=order.attributes["session_id"],
            step=0)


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


def contact_violations(persistence) -> list[str]:
    """SF-12 (opt-in campaign contacts): every linked contact precedes its order and is its own."""
    reads = entity_reads_of(persistence)
    return [problem for entity in reads.entities() if entity.entity_type == ORDER_CONTACT
            for problem in _link_problems(reads, entity)]
