"""Charts of the opt-in warehouse network (#1027).

Registered only by jobs whose configuration sets ``network``, so the canonical
chart registry and its bytes stay unchanged. Every record is saved ``pending``
and announced by its first transition (``BIRTH``), which places it in the run
the canonical export selects. A replenishment's or transfer's announcement is
scheduled, due at once, in the transaction that places it, ahead of its arrival.

- ``warehouse_network_site`` and ``warehouse_network_route``: the configured
  network (``operational``, ``open``).
- ``warehouse_stock_position``: the stock of one SKU at one warehouse, with its
  opening units (``tracked``).
- ``warehouse_stock_movement``: one signed change of a position (``recorded``).
- ``warehouse_replenishment``: units ordered from the supplier, ``ordered`` until
  they are ``received``; with ``purchasing`` (#1028), ``cancelled`` when P2P finds
  no supplier under contract.
- ``warehouse_transfer``: units moving along a leg, ``in_transit`` until they
  ``arrived``.
- ``warehouse_stock_pick``: the picks of one fulfillment shipment (``picked``).
- ``warehouse_stock_count``: one count of a position (``counted``); registered
  only when the network sets ``count_calendars`` (#1062).
- ``warehouse_stock_ledger``: the job's movement sequence, cycle-count
  watermark and open orders; internal, never announced.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

SITE_TYPE = "warehouse_network_site"
ROUTE_TYPE = "warehouse_network_route"
POSITION_TYPE = "warehouse_stock_position"
MOVEMENT_TYPE = "warehouse_stock_movement"
REPLENISHMENT_TYPE = "warehouse_replenishment"
TRANSFER_TYPE = "warehouse_transfer"
PICK_TYPE = "warehouse_stock_pick"
LEDGER_TYPE = "warehouse_stock_ledger"
COUNT_TYPE = "warehouse_stock_count"


PENDING = "pending"
# The announcing transition of each record type, out of ``pending``.
BIRTH = {SITE_TYPE: "commission", ROUTE_TYPE: "commission", POSITION_TYPE: "track",
         MOVEMENT_TYPE: "record", REPLENISHMENT_TYPE: "order", TRANSFER_TYPE: "depart", PICK_TYPE: "pick",
         COUNT_TYPE: "record"}


@probabilistic_transitions({}, excluded_events={"commission"})
class SiteChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    operational = State(final=True)

    commission = pending.to(operational)


@probabilistic_transitions({}, excluded_events={"commission"})
class RouteChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    open = State(final=True)

    commission = pending.to(open)


@probabilistic_transitions({}, excluded_events={"track"})
class PositionChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    tracked = State(final=True)

    track = pending.to(tracked)


@probabilistic_transitions({}, excluded_events={"record"})
class MovementChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    recorded = State(final=True)

    record = pending.to(recorded)


@probabilistic_transitions({}, excluded_events={"pick"})
class PickChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    picked = State(final=True)

    pick = pending.to(picked)


@probabilistic_transitions({}, excluded_events={"record"})
class CountChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    counted = State(final=True)

    record = pending.to(counted)


@probabilistic_transitions({}, excluded_events={"order", "receive", "cancel"})
class ReplenishmentChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    ordered = State()
    received = State(final=True)
    # Only with purchasing (#1028): P2P found no supplier under contract.
    cancelled = State(final=True)

    order = pending.to(ordered)
    receive = ordered.to(received)
    cancel = ordered.to(cancelled)


@probabilistic_transitions({}, excluded_events={"depart", "arrive"})
class TransferChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    in_transit = State()
    arrived = State(final=True)

    depart = pending.to(in_transit)
    arrive = in_transit.to(arrived)


@probabilistic_transitions({})
class LedgerChart(StateChart):
    open = State(initial=True, final=True)


NETWORK_ENTITY_TYPES = (
    EntityType(SITE_TYPE, SiteChart),
    EntityType(ROUTE_TYPE, RouteChart),
    EntityType(POSITION_TYPE, PositionChart),
    EntityType(MOVEMENT_TYPE, MovementChart),
    EntityType(REPLENISHMENT_TYPE, ReplenishmentChart),
    EntityType(TRANSFER_TYPE, TransferChart),
    EntityType(PICK_TYPE, PickChart),
    EntityType(LEDGER_TYPE, LedgerChart),
)


COUNT_ENTITY_TYPE = EntityType(COUNT_TYPE, CountChart)


def register_network_types(registry, *, counts: bool = False) -> None:
    """Register the network charts on a freshly built runtime registry; with ``counts``, the count's too."""
    for entity_type in (*NETWORK_ENTITY_TYPES, *((COUNT_ENTITY_TYPE,) if counts else ())):
        registry.register(entity_type)
