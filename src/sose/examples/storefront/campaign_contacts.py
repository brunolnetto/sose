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
- An order is linked to every contact that precedes it (``contact_links.py``).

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

from sose.workload.arrivals import draw

from .accounts import choose
from .contact_chart import CONTACT
from .contact_config import CampaignContacts
from .entities import StorefrontCampaignContact
from .foundation import NAMESPACE, act, entity_id, require, save_new, session_id

ARRIVAL = "arrival"
PRIOR = "prior"


def contact_id(visit: str, sequence: int) -> str:
    """Contact ``sequence`` (1-based, in time order) of a workload visit."""
    return entity_id(CONTACT, visit, sequence)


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
