"""Storefront metrics of a run (#737), from persisted records only.

Inputs are the persisted ``entity.state_transition`` events (``trigger``,
logical ``occurred_at``) of sessions, carts, checkouts, payments and orders,
plus identifying and valuation attributes fixed when a record is created: a
cart's and an order's session, an order's ``placed_at``, merchandise value and
units. Nothing reads a reason, a workload decision, or any attribute that says
how a record ended: every outcome is counted from its transition. No
wall-clock time is read.

The window is ``[start_at, observed_until)``. A metric whose population is
empty is ``not_computable`` with a reason; a metric the domain cannot derive is
``not_derivable``. Neither is reported as 0. A metric derived downstream from
the export (ADR-0023) is ``downstream``: SOSE computes no new metric.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sose.core.entity_reads import entity_reads_of

from .foundation import CART, CHECKOUT, ORDER, PAYMENT, SESSION
from .metric_catalog import BY_ID, METRICS

TRANSITION = "entity.state_transition"
CHECKOUT_ENDS = ("complete", "decline", "reject", "abandon")


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: str  # "value", "not_computable", "not_derivable" or "downstream" (ADR-0023)
    value: object = None
    sample_size: int | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class Order:
    session_id: str
    placed_at: datetime
    value: int
    units: int


@dataclass(slots=True)
class StoreRecords:
    """What one run persisted, reduced to the facts the metrics read."""

    start_at: datetime
    observed_until: datetime
    cart_session: dict[str, str] = field(default_factory=dict)
    orders: dict[str, Order] = field(default_factory=dict)
    # (entity type, trigger) -> {entity id: first occurred_at}
    times: dict[tuple[str, str], dict[str, datetime]] = field(default_factory=lambda: defaultdict(dict))

    def in_window(self, at: datetime) -> bool:
        return self.start_at <= at < self.observed_until

    def at(self, entity_type: str, trigger: str) -> dict[str, datetime]:
        return self.times.get((entity_type, trigger), {})

    def ended(self, entity_type: str, trigger: str) -> set[str]:
        """Records whose ``trigger`` transition happened inside the window."""
        return {i for i, t in self.at(entity_type, trigger).items() if self.in_window(t)}


def _read_entity(records: StoreRecords, entity) -> None:
    attributes = entity.attributes
    if entity.entity_type == CART:
        records.cart_session[entity.id] = attributes["session_id"]
    elif entity.entity_type == ORDER:
        records.orders[entity.id] = Order(attributes["session_id"],
                                          datetime.fromisoformat(attributes["placed_at"]),
                                          int(attributes["merchandise_value_minor"]), int(attributes["units"]))


def read_records(persistence, *, start_at: datetime, observed_until: datetime) -> StoreRecords:
    persistence = entity_reads_of(persistence)
    records = StoreRecords(start_at=start_at, observed_until=observed_until)
    for entity in persistence.entities():
        _read_entity(records, entity)
    kinds = {SESSION, CART, CHECKOUT, PAYMENT, ORDER}
    for event in persistence.events():
        if event.name == TRANSITION and event.entity_type in kinds and event.occurred_at < observed_until:
            records.times[(event.entity_type, event.payload.get("trigger"))].setdefault(
                event.entity_id, event.occurred_at)
    return records


def _value(metric_id, value, sample_size, detail=None) -> MetricResult:
    if value is None:
        return MetricResult(metric_id, "not_computable", sample_size=sample_size, detail=detail)
    return MetricResult(metric_id, "value", value, sample_size)


def _share(metric_id, numerator: int, denominator: int, empty: str) -> MetricResult:
    return _value(metric_id, numerator / denominator if denominator else None, denominator, empty)


def _sessions(records: StoreRecords) -> list[MetricResult]:
    ended = records.ended(SESSION, "end")
    adding = {records.cart_session[c] for c in records.at(CART, "add_item")}
    ordering = {order.session_id for order in records.orders.values() if order.placed_at < records.observed_until}
    empty = "no session ended in the window"
    return [_share("ecommerce.cart_add_rate", len(ended & adding), len(ended), empty),
            _share("ecommerce.conversion_rate", len(ended & ordering), len(ended), empty)]


def _carts_and_checkouts(records: StoreRecords) -> list[MetricResult]:
    abandoned, converted = records.ended(CART, "abandon"), records.ended(CART, "convert")
    ends = {trigger: records.ended(CHECKOUT, trigger) for trigger in CHECKOUT_ENDS}
    attempts = sum(len(ids) for ids in ends.values())
    authorized, declined = records.ended(PAYMENT, "authorize"), records.ended(PAYMENT, "decline")
    no_checkout = "no checkout ended in the window"
    return [
        _share("ecommerce.cart_abandonment_rate", len(abandoned), len(abandoned) + len(converted),
               "no cart was resolved in the window"),
        _share("ecommerce.checkout_completion_rate", len(ends["complete"]), attempts, no_checkout),
        _share("storefront.stock_refusal_rate", len(ends["reject"]), attempts, no_checkout),
        _share("storefront.payment_authorization_rate", len(authorized), len(authorized) + len(declined),
               "no payment attempt was answered in the window"),
    ]


def _placed(records: StoreRecords) -> dict[str, Order]:
    return {i: order for i, order in records.orders.items() if records.in_window(order.placed_at)}


def _order_values(records: StoreRecords) -> list[MetricResult]:
    placed = _placed(records)
    gmv, units, count = sum(o.value for o in placed.values()), sum(o.units for o in placed.values()), len(placed)
    gone = set(records.at(ORDER, "cancel")) | set(records.at(ORDER, "receive_return"))
    net = gmv - sum(order.value for i, order in placed.items() if i in gone)
    empty = "no order was placed in the window"
    return [
        _value("ecommerce.orders", count, count),
        _value("ecommerce.gross_merchandise_value", gmv, count),
        _value("ecommerce.net_merchandise_value", net, count),
        _value("ecommerce.average_order_value", gmv / count if count else None, count, empty),
        _value("ecommerce.items_per_order", units / count if count else None, count, empty),
    ]


def _cohort_rates(records: StoreRecords, cancellation_window: timedelta,
                  return_window: timedelta) -> list[MetricResult]:
    closed = [i for i, o in _placed(records).items() if o.placed_at + cancellation_window <= records.observed_until]
    cancelled = sum(1 for i in closed if i in records.at(ORDER, "cancel"))
    delivered = [i for i, t in records.at(ORDER, "deliver").items()
                 if records.in_window(t) and t + return_window <= records.observed_until]
    returned = sum(1 for i in delivered if i in records.at(ORDER, "request_return"))
    return [
        _share("storefront.order_cancellation_rate", cancelled, len(closed),
               "no order placed in the window has a closed cancellation window"),
        _share("ecommerce.return_rate", returned, len(delivered),
               "no order delivered in the window has a closed return window"),
    ]


def _not_derivable(metric_id: str) -> MetricResult:
    return MetricResult(metric_id, "not_derivable", detail=BY_ID[metric_id].missing_source)


def compute(records: StoreRecords, *, cancellation_window: timedelta,
            return_window: timedelta) -> dict[str, MetricResult]:
    """Every declared storefront metric: a value, not computable, not derivable, or downstream."""
    results = [
        *_sessions(records), *_carts_and_checkouts(records), *_order_values(records),
        *_cohort_rates(records, cancellation_window, return_window),
        *(_not_derivable(m.metric_id) for m in METRICS if m.derivability == "not_derivable"),
        *(MetricResult(m.metric_id, "downstream", detail=m.downstream) for m in METRICS if m.downstream),
    ]
    return dict(sorted((result.metric_id, result) for result in results))


def compute_metrics(persistence, config, *, observed_until: datetime) -> dict[str, MetricResult]:
    records = read_records(persistence, start_at=config.start_at, observed_until=observed_until)
    return compute(records, cancellation_window=config.cancellation_window, return_window=config.return_window)
