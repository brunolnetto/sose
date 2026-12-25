"""Charts of the opt-in campaign contacts (#1024).

Both charts are registered only when ``StorefrontConfig.campaign_contacts`` is
set, so canonical runs keep their chart registry and their bytes.

- ``storefront_campaign_contact``: one contact of a campaign that led to a
  visit, ``recorded`` when the visit's session starts (``pending`` only inside
  that step, so the export, which carries the entities a transition names,
  holds it). Its ``contacted_at`` is the contact's own instant, at or before
  the recording.
- ``storefront_order_contact``: one contact that preceded an order, ``linked``
  at the order's first transition (``release`` or ``cancel``), so it is exported
  only with its order. The pair (``order_id``, ``contact_id``) is the link.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

CONTACT = "storefront_campaign_contact"
ORDER_CONTACT = "storefront_order_contact"


@probabilistic_transitions({}, excluded_events={"record"})
class StorefrontCampaignContactChart(StateChart):
    """A campaign contact of a visit, recorded when the visit's session starts."""

    allow_event_without_transition = False

    pending = State(initial=True)
    recorded = State(final=True)

    record = pending.to(recorded)


@probabilistic_transitions({}, excluded_events={"link"})
class StorefrontOrderContactChart(StateChart):
    """The link of an order to a campaign contact that preceded it."""

    allow_event_without_transition = False

    pending = State(initial=True)
    linked = State(final=True)

    link = pending.to(linked)
