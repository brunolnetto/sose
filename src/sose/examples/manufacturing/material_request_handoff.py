"""Raw material a production order waits for, requested from Procure-to-Pay (#1077).

Opt-in and outside the Manufacturing job's own tick: nothing here runs unless a
composition calls :func:`publish_material_requests`, so manufacturing runs keep
their bytes. It is meant for a job without ``auto_seed_material``, whose released
production order waits for raw material.

A production order's ``wait_for_material`` transition becomes one
``p2p.material_requested`` v1 message (:mod:`sose.examples.p2p.material_request`)
from ``manufacturing``: the demand id is the production order, the material the
raw material SKU, and the quantity the order's quantity in whole units. An order
that waits again later is the same demand, so it is requested once.
"""

from __future__ import annotations

from datetime import datetime

from sose.composition.model import BoundaryMessage

from ..p2p import material_request
from ..p2p.material_request import DESTINATION, MaterialDemand, MaterialDemandSource
from .simulation_runtime import RAW_SKU

SOURCE_DOMAIN = "manufacturing"
ORDER_TYPE = "production_order"
TRIGGER = "wait_for_material"

__all__ = ["SOURCE", "publish_material_requests"]


def production_order_demand(uow, order, event) -> MaterialDemand:
    """The raw material ``order`` waits for: its quantity, in whole units."""
    quantity = order.attributes["quantity"]
    if float(quantity) != int(quantity):
        raise ValueError(f"production order {order.id} waits for {quantity} units of {RAW_SKU}: "
                         "a material request asks for whole units")
    return MaterialDemand(material=RAW_SKU, quantity=int(quantity))


SOURCE = MaterialDemandSource(domain=SOURCE_DOMAIN, entity_type=ORDER_TYPE, trigger=TRIGGER,
                              demand=production_order_demand)


def publish_material_requests(persistence, *, owner_id: str, until: datetime,
                              destination: str = DESTINATION) -> tuple[BoundaryMessage, ...]:
    """Publish the material request of every production order of job ``owner_id`` that waited by ``until``."""
    return material_request.publish_material_requests(persistence, SOURCE, owner_id=owner_id, until=until,
                                                      destination=destination)
