"""What the Storefront domain can and cannot derive of the catalog's 15 ecommerce metrics.

Every ``ecommerce.*`` entry of ``docs/architecture/metric-catalog-derivation.md``
is declared here exactly once, as ``derived``, ``proxy`` or ``not_derivable``,
plus three ``storefront.*`` process metrics of the domain itself. A derived
metric has a formula, the timestamps it reads and an evidence class. Values are
read from persisted simulated records (``observed``); every behavioural
parameter that generated those records is assumed, so no value is empirical
truth. A proxy names its assumption. A metric that is not derivable names the
missing source and is reported as not derivable, never as 0.

Under ADR-0023 "derivable" is judged from exported facts, and SOSE computes no
new metric. A ``downstream`` metric is derivable from the canonical export
under the condition it states, and is computed by the OLAP layer, not here:
``metrics.py`` reports it as ``downstream``, never with a value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sose.organizational.model_spec import EvidenceClass

Derivability = Literal["derived", "proxy", "not_derivable"]

SESSION_END = "occurred_at of the session's end transition"
PLACED = "placed_at of the order (the checkout's complete transition)"
ACCOUNT_ORDERS = "placed_at of the account's orders (entity.storefront_order, account_id set)"
_ACCOUNTS = ("derived downstream from the export (ADR-0023), with the opt-in customer accounts of "
             "workload mode (StorefrontConfig.accounts, #1021): entity.storefront_order.account_id links "
             "an order to its account; guest orders and runs without accounts have no customer, so the "
             "metric is not derivable from them")


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    metric_id: str
    derivability: Derivability
    formula: str
    unit: str
    timestamps: tuple[str, ...] = ()
    evidence_class: EvidenceClass | None = EvidenceClass.OBSERVED
    assumptions: tuple[str, ...] = ()
    missing_source: str | None = None
    ground_truth: str = "none"
    downstream: str | None = None

    def __post_init__(self) -> None:
        if (self.derivability == "not_derivable") != (self.missing_source is not None):
            raise ValueError(f"{self.metric_id}: only a non-derivable metric names a missing source")
        if (self.derivability == "not_derivable") != (self.evidence_class is None):
            raise ValueError(f"{self.metric_id}: a non-derivable metric has no evidence class")
        if self.derivability == "proxy" and not self.assumptions:
            raise ValueError(f"{self.metric_id}: a proxy must state the assumption it rests on")
        if self.derivability == "not_derivable" and self.downstream is not None:
            raise ValueError(f"{self.metric_id}: a non-derivable metric is not derived downstream")


def _d(metric_id, formula, unit, timestamps, *, ground_truth="none") -> MetricDefinition:
    return MetricDefinition(metric_id, "derived", formula, unit, tuple(timestamps), ground_truth=ground_truth)


def _downstream(metric_id, formula, unit) -> MetricDefinition:
    return MetricDefinition(metric_id, "derived", formula, unit, (ACCOUNT_ORDERS,), downstream=_ACCOUNTS)


def _missing(metric_id, formula, unit, source) -> MetricDefinition:
    return MetricDefinition(metric_id, "not_derivable", formula, unit, evidence_class=None,
                            missing_source=source)


METRICS: tuple[MetricDefinition, ...] = (
    _d("ecommerce.average_order_value", "sum(merchandise value at placement) / orders, over orders "
       "placed in the window (cancelled and returned orders included)", "minor currency units per order",
       (PLACED,)),
    _d("ecommerce.cart_abandonment_rate", "carts abandoned / (carts abandoned + carts converted), over "
       "carts resolved in the window", "share of carts", ("occurred_at of the cart's abandon / convert",)),
    _d("ecommerce.cart_add_rate", "sessions with at least one add_item / sessions, over sessions that "
       "ended in the window", "share of sessions", (SESSION_END, "occurred_at of the cart's add_item"),
       ground_truth="mechanistic: a/(a+l) * (1 - v^(T-1)), a, l, v the normalized browse weights of "
                    "add_to_cart, leave and view_product, T = session_timeout_steps (workload mode)"),
    _d("ecommerce.checkout_completion_rate", "checkouts completed / checkouts that ended (completed, "
       "declined, refused for stock or abandoned) in the window; each checkout attempt counts",
       "share of checkout attempts", ("occurred_at of the checkout's complete / decline / reject / abandon",)),
    _d("ecommerce.conversion_rate", "sessions that placed an order / sessions, over sessions that ended "
       "in the window", "share of sessions", (SESSION_END, PLACED)),
    _downstream("ecommerce.customer_lifetime_orders", "orders placed by an account from its registration "
                "to the window end, per account with an order", "orders per customer"),
    _missing("ecommerce.discount_rate", "discount value / gross merchandise value", "share of GMV",
             "no promotion, coupon or discount is modelled; prices are list prices"),
    _d("ecommerce.gross_merchandise_value", "sum(merchandise value at placement) over orders placed in "
       "the window", "minor currency units", (PLACED,)),
    _d("ecommerce.items_per_order", "sum(units) / orders, over orders placed in the window (units, not "
       "lines)", "units per order", (PLACED,)),
    MetricDefinition(
        "ecommerce.net_merchandise_value", "proxy",
        "GMV of orders placed in the window minus the value of those of them cancelled or returned "
        "(received) before the window end", "minor currency units",
        (PLACED, "occurred_at of the order's cancel / receive_return"),
        assumptions=("no discount is granted, so net differs from gross only by cancellations and returns",
                     "a return takes back the whole order")),
    _d("ecommerce.orders", "orders placed in the window", "orders", (PLACED,)),
    _downstream("ecommerce.purchasers", "distinct account_id over orders placed in the window", "customers"),
    _missing("ecommerce.refund_rate", "refunded orders / orders", "share of orders",
             "refunds are payment movements owned by cards_payments and order_to_cash; the storefront "
             "records the returned goods, not the money"),
    _downstream("ecommerce.repeat_purchase_rate", "accounts with two or more orders placed in the window "
                "/ purchasers in the window", "share of purchasers"),
    _d("ecommerce.return_rate", "orders with a return request / orders delivered, over orders whose "
       "return window (delivery + return_window) ended before the window end", "share of delivered orders",
       ("occurred_at of the order's deliver / request_return",),
       ground_truth="mechanistic: r/(k+r), k and r the normalized after_purchase weights of keep_order "
                    "and return_order (workload mode)"),
    _d("storefront.order_cancellation_rate", "orders cancelled / orders placed, over orders placed in the "
       "window whose cancellation window ended before the window end", "share of orders",
       (PLACED, "occurred_at of the order's cancel"),
       ground_truth="mechanistic: c, the normalized after_purchase weight of cancel_order (workload mode)"),
    _d("storefront.payment_authorization_rate", "payment attempts authorized / payment attempts answered "
       "in the window", "share of payment attempts", ("occurred_at of the payment's authorize / decline",),
       ground_truth="mechanistic: the normalized authorization weight of authorize (workload mode)"),
    _d("storefront.stock_refusal_rate", "checkouts refused for stock / checkouts that ended in the window",
       "share of checkout attempts", ("occurred_at of the checkout's reject and of every checkout end",)),
)

BY_ID = {metric.metric_id: metric for metric in METRICS}
