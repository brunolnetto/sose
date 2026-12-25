"""Charts of the opt-in supplier population of Procure-to-Pay (#1028).

Registered only by jobs whose configuration sets ``population``, so the canonical
chart registry and its bytes stay unchanged. Every record is saved ``pending``
and announced by its first transition (``BIRTH``), which places it in the run the
canonical export selects.

- ``p2p_supplier``: one supplier of the population (``registered``).
- ``p2p_supply_contract``: one contract between a supplier and a SKU
  (``signed``).
- ``p2p_purchase_order``: the purchase of one warehouse reorder, ``placed`` with
  the contracted supplier until it is ``received``; ``unsourced`` when no
  contract for the SKU is in force at the purchase instant (no purchase).
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.domain.registry import EntityType
from sose.probability import probabilistic_transitions

SUPPLIER_TYPE = "p2p_supplier"
CONTRACT_TYPE = "p2p_supply_contract"
PURCHASE_TYPE = "p2p_purchase_order"

PENDING = "pending"
BIRTH = {SUPPLIER_TYPE: "register", CONTRACT_TYPE: "sign"}


@probabilistic_transitions({}, excluded_events={"register"})
class SupplierChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    registered = State(final=True)

    register = pending.to(registered)


@probabilistic_transitions({}, excluded_events={"sign"})
class ContractChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    signed = State(final=True)

    sign = pending.to(signed)


@probabilistic_transitions({}, excluded_events={"place", "decline", "receive"})
class PurchaseChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    placed = State()
    received = State(final=True)
    unsourced = State(final=True)

    place = pending.to(placed)
    decline = pending.to(unsourced)
    receive = placed.to(received)


POPULATION_ENTITY_TYPES = (
    EntityType(SUPPLIER_TYPE, SupplierChart),
    EntityType(CONTRACT_TYPE, ContractChart),
    EntityType(PURCHASE_TYPE, PurchaseChart),
)


def register_population_types(registry) -> None:
    """Register the population charts on a freshly built runtime registry."""
    for entity_type in POPULATION_ENTITY_TYPES:
        registry.register(entity_type)
