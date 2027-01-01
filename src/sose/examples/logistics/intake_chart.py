"""Charts of the opt-in population mode (#1026).

Registered only by jobs whose configuration sets ``fulfillment_intake``, so the
canonical chart registry and its bytes stay unchanged. Every record is created
``pending`` and enters its first real state in the same step, so the run's
transitions name it and the canonical export carries it.

- ``logistics_delivery``: one fulfillment shipment in the carrier's hands.
  ``handed_over`` when the shipment's boundary message is received, then
  ``in_transit`` (pickup reading), ``out_for_delivery`` (last-mile reading) and
  ``delivered`` (delivery reading).
- ``logistics_route_reading``: one reading of a delivery's route, ``recorded``
  in the tick that first reaches its observation time.
- ``logistics_freight_charge``: the carrier's freight bill of one delivery,
  ``billed`` in the tick that first reaches its billing time.
"""

from __future__ import annotations

from statemachine import State, StateChart

from sose.domain.registry import EntityType
from sose.export import AttributeColumn
from sose.probability import probabilistic_transitions

DELIVERY = "logistics_delivery"
READING = "logistics_route_reading"
FREIGHT = "logistics_freight_charge"


@probabilistic_transitions({}, excluded_events={"hand_over", "pick_up", "send_out", "deliver"})
class DeliveryChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    handed_over = State()
    in_transit = State()
    out_for_delivery = State()
    delivered = State(final=True)

    hand_over = pending.to(handed_over)
    pick_up = handed_over.to(in_transit)
    send_out = in_transit.to(out_for_delivery)
    deliver = out_for_delivery.to(delivered)


@probabilistic_transitions({}, excluded_events={"record"})
class RouteReadingChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    recorded = State(final=True)

    record = pending.to(recorded)


@probabilistic_transitions({}, excluded_events={"bill"})
class FreightChargeChart(StateChart):
    allow_event_without_transition = False

    pending = State(initial=True)
    billed = State(final=True)

    bill = pending.to(billed)


INTAKE_ENTITY_TYPES = (
    EntityType(DELIVERY, DeliveryChart),
    EntityType(READING, RouteReadingChart),
    EntityType(FREIGHT, FreightChargeChart),
)


def register_intake_types(registry) -> None:
    """Register the population charts on a freshly built runtime registry."""
    for entity_type in INTAKE_ENTITY_TYPES:
        registry.register(entity_type)


def _column(entity_type: str, name: str, column_type: str, meaning: str, value_kind: str) -> AttributeColumn:
    return AttributeColumn(entity_type, name, column_type, meaning=meaning, value_kind=value_kind)


# The logical instants and the freight amount, typed for the export (the values
# are timezone-aware ISO texts and integer minor units).
INTAKE_EXPORT_ATTRIBUTES = (
    _column(DELIVERY, "handed_at", "timestamp",
            "when the shipment left the warehouse and passed to the carrier", "timestamp"),
    _column(DELIVERY, "received_at", "timestamp",
            "the tick the shipment's boundary message reached the logistics job", "timestamp"),
    _column(DELIVERY, "promised_at", "timestamp",
            "the delivery instant the carrier promised at the hand-over", "timestamp"),
    _column(READING, "observed_at", "timestamp",
            "the logical instant the route reading was observed; the export's state entry "
            "gives the tick it was recorded", "timestamp"),
    # Declared in the order inference gave them, so an export keeps its columns: ``reason``
    # is written only on an ``exception`` reading (#1058), and a run with route exceptions
    # exports it at every cut, all null before its first problem (#1067).
    _column(READING, "carrier", "string", "carrier that holds the shipment at the reading", "category"),
    _column(READING, "causation_id", "string", "id of the reading or message that caused this one",
            "identifier"),
    _column(READING, "delivery_id", "string", "delivery the reading belongs to", "identifier"),
    _column(READING, "kind", "string", "kind of route reading: a stop of the route or exception", "category"),
    _column(READING, "location", "string", "hub or stop where the reading was observed", "category"),
    AttributeColumn(READING, "reason", "string", nullable=True, value_kind="category", emit="when_observed",
                    meaning="why an exception reading's shipment was held up; null for any other reading"),
    _column(FREIGHT, "billed_at", "timestamp", "when the carrier's freight bill arrived", "timestamp"),
    _column(FREIGHT, "amount_minor", "integer",
            "the freight amount in integer minor units of currency", "quantity"),
)


def configured_columns(config, _workload: bool) -> tuple[tuple[str, str], ...]:
    """The opt-in columns a run of ``config`` exports at every cut (#1067)."""
    intake = config.fulfillment_intake
    return ((READING, "reason"),) if intake is not None and intake.route_exceptions is not None else ()
