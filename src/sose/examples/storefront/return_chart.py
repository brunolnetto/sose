"""Charts of the opt-in returns by order item (#1023).

Both charts are registered only when ``StorefrontConfig.item_returns`` is set, so
canonical runs keep their chart registry and their bytes.

- ``storefront_return``: one return request of an order, ``requested`` at the
  instant it is created (``pending`` only inside that step, so the export, which
  carries the entities a transition names, holds it) and ``received`` when its
  parcel arrives back, ``return_transit`` later. An order can have more than one.
- ``storefront_return_line``: one order item of a return, with its quantity,
  refund due and optional reason, ``requested`` and ``received`` with its
  return. The item is the pair (``order_id``, ``line``), as in the
  ``storefront.order_released`` contract (#1025).
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.probability import probabilistic_transitions

RETURN = "storefront_return"
RETURN_LINE = "storefront_return_line"


@probabilistic_transitions({}, excluded_events={"request", "receive"})
class StorefrontReturnChart(StateChart):
    """A return request of some items of one order."""

    allow_event_without_transition = False

    pending = State(initial=True)
    requested = State()
    received = State(final=True)

    request = pending.to(requested)
    receive = requested.to(received)


@probabilistic_transitions({}, excluded_events={"request", "receive"})
class StorefrontReturnLineChart(StateChart):
    """One returned order item, received back with its return."""

    allow_event_without_transition = False

    pending = State(initial=True)
    requested = State()
    received = State(final=True)

    request = pending.to(requested)
    receive = requested.to(received)
