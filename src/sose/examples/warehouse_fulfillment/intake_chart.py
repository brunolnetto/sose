r"""Charts of the Storefront order intake (#1025).

Registered only by jobs whose configuration sets ``storefront_intake``, so the
canonical chart registry and its bytes stay unchanged.

- ``warehouse_storefront_order``: a storefront order this warehouse received.
  Created ``pending`` and ``receive``\ d at the receipt instant (#1029), so the
  export carries it from then; ``received`` until its first shipment leaves;
  then ``partially_shipped`` while a back-ordered part waits, or ``shipped``
  once every unit has left.
- ``warehouse_shipment``: one parcel of an order, from the origin warehouse.
  Created ``pending`` at the order's receipt and ``plan``\ ned at that same
  instant (#1029), so the export carries every shipment its order names, then
  ``planned`` until it leaves (``ship``).
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

INTAKE_ORDER_TYPE = "warehouse_storefront_order"
SHIPMENT_TYPE = "warehouse_shipment"


@probabilistic_transitions({}, excluded_events={"receive", "ship_partially", "ship_fully"})
class StorefrontIntakeOrderChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    received = State()
    partially_shipped = State()
    shipped = State(final=True)

    receive = pending.to(received)
    ship_partially = received.to(partially_shipped)
    ship_fully = received.to(shipped) | partially_shipped.to(shipped)


@probabilistic_transitions({}, excluded_events={"plan", "ship"})
class ShipmentChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    planned = State()
    shipped = State(final=True)

    plan = pending.to(planned)
    ship = planned.to(shipped)


INTAKE_ENTITY_TYPES = (
    EntityType(INTAKE_ORDER_TYPE, StorefrontIntakeOrderChart),
    EntityType(SHIPMENT_TYPE, ShipmentChart),
)


def register_intake_types(registry) -> None:
    """Register the intake charts on a freshly built runtime registry."""
    for entity_type in INTAKE_ENTITY_TYPES:
        registry.register(entity_type)
