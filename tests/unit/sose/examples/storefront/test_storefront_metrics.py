"""#737: the ecommerce metric catalog of the storefront and its derivation from persisted records.

The canonical sessions are built so that plausible wrong formulas give other
values than the declared ones; each test names the wrong formulas it rules out.
"""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest

from sose.examples.storefront.config import ORIGIN
from sose.examples.storefront.definition import definition
from sose.examples.storefront.metric_catalog import METRICS, MetricDefinition
from sose.examples.storefront.metrics import compute_metrics
from sose.examples.storefront.simulation import run_happy_path
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence
from tests.support.storefront import COMPRESSED, M

ROOT = Path(__file__).parents[5]
DERIVATION = ROOT / "docs/architecture/metric-catalog-derivation.md"
SPECIFICATION = ROOT / "docs/examples/storefront/specification.md"
CONFIG = definition.parse_config(COMPRESSED)
END = ORIGIN + 5 * timedelta(hours=1)


@pytest.fixture(scope="module")
def store():
    return run_happy_path(ticks=60, config=COMPRESSED)


def _values(store, until=END):
    return {k: r.value for k, r in compute_metrics(store, CONFIG, observed_until=until).items()}


def test_the_catalog_declares_each_ecommerce_metric_of_the_derivation_plan_once():
    planned = set(re.findall(r"^\| `(ecommerce\.[a-z0-9_]+)` \|", DERIVATION.read_text(), re.MULTILINE))
    assert len(planned) == 15
    assert sorted(m.metric_id for m in METRICS if m.metric_id.startswith("ecommerce.")) == sorted(planned)
    assert len({m.metric_id for m in METRICS}) == len(METRICS)


def test_every_metric_is_classified_with_its_evidence_and_documented():
    specification = SPECIFICATION.read_text()
    by_status: dict[str, list[str]] = {}
    for metric in METRICS:
        by_status.setdefault(metric.derivability, []).append(metric.metric_id)
        assert f"`{metric.metric_id}`" in specification
        assert metric.formula and metric.unit
        if metric.derivability == "not_derivable":
            assert metric.evidence_class is None and metric.missing_source
        else:
            assert metric.evidence_class is EvidenceClass.OBSERVED and metric.timestamps
    assert sorted(by_status["not_derivable"]) == ["ecommerce.discount_rate", "ecommerce.refund_rate"]
    assert by_status["proxy"] == ["ecommerce.net_merchandise_value"]
    assert len(by_status["derived"]) == 15
    # ADR-0023: derivable from the exported account facts (#1021), computed downstream.
    assert sorted(m.metric_id for m in METRICS if m.downstream) == [
        "ecommerce.customer_lifetime_orders", "ecommerce.purchasers", "ecommerce.repeat_purchase_rate"]
    assert {m.metric_id for m in METRICS if m.ground_truth != "none"} == {
        "ecommerce.cart_add_rate", "ecommerce.return_rate", "storefront.order_cancellation_rate",
        "storefront.payment_authorization_rate"}


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"derivability": "derived", "missing_source": "x"}, "missing source"),
    ({"derivability": "not_derivable", "missing_source": "x"}, "no evidence class"),
    ({"derivability": "proxy"}, "assumption"),
    ({"derivability": "not_derivable", "evidence_class": None, "missing_source": "x", "downstream": "y"},
     "not derived downstream"),
])
def test_a_metric_definition_must_be_consistent(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MetricDefinition("ecommerce.x", formula="f", unit="u", **kwargs)


def test_session_rates_count_sessions_not_events_or_carts(store):
    values = _values(store)
    # 5 of 6 sessions added; add events / sessions would be 7/6.
    assert values["ecommerce.cart_add_rate"] == pytest.approx(5 / 6)
    # 3 of 6 sessions ordered; orders / carts would be 3/5.
    assert values["ecommerce.conversion_rate"] == pytest.approx(3 / 6)


def test_cart_abandonment_is_over_resolved_carts_not_the_complement_of_conversion(store):
    # 2 abandoned of 5 carts; 1 - conversion would be 0.5, abandoned / sessions 2/6.
    assert _values(store)["ecommerce.cart_abandonment_rate"] == pytest.approx(2 / 5)


def test_checkout_completion_counts_every_attempt(store):
    values = _values(store)
    # 3 completed of 5 attempts (a decline and a stock refusal included); per cart it would be 3/4.
    assert values["ecommerce.checkout_completion_rate"] == pytest.approx(3 / 5)
    assert values["storefront.stock_refusal_rate"] == pytest.approx(1 / 5)
    # 3 authorized of 4 payment attempts: a refused checkout never reaches payment.
    assert values["storefront.payment_authorization_rate"] == pytest.approx(3 / 4)


def test_order_values_use_units_and_include_cancelled_and_returned_orders(store):
    values = _values(store)
    assert values["ecommerce.orders"] == 3
    assert values["ecommerce.gross_merchandise_value"] == 14500 + 3000 + 3600
    # GMV / orders; over kept orders only it would be 8750.
    assert values["ecommerce.average_order_value"] == pytest.approx(21100 / 3)
    # 7 units in 3 orders; lines per order would be 4/3.
    assert values["ecommerce.items_per_order"] == pytest.approx(7 / 3)
    # Net of the cancelled (3600) and the returned (14500) orders.
    assert values["ecommerce.net_merchandise_value"] == 3000


def test_return_rate_counts_only_orders_whose_return_window_has_ended(store):
    assert _values(store)["ecommerce.return_rate"] == pytest.approx(1 / 2)  # 1/3 over placed orders
    # At 13:10 the collector's window (to 13:05) has ended, the buyer's (to 13:20) has not:
    # returns / delivered-so-far would be 1/2; the cohort rule gives 0/1.
    early = compute_metrics(store, CONFIG, observed_until=ORIGIN + 4 * timedelta(hours=1) + 10 * M)
    assert (early["ecommerce.return_rate"].value, early["ecommerce.return_rate"].sample_size) == (0.0, 1)


def test_cancellation_rate_counts_only_orders_whose_cancellation_window_has_ended(store):
    assert _values(store)["storefront.order_cancellation_rate"] == pytest.approx(1 / 3)
    # At 10:16 the collector's (10:05) and canceller's (10:15) windows have ended, the buyer's (10:20)
    # has not: cancelled / placed would be 1/3; the cohort rule gives 1/2.
    early = _values(store, ORIGIN + 76 * M)
    assert early["storefront.order_cancellation_rate"] == pytest.approx(1 / 2)


def test_sessions_still_open_at_the_window_end_are_not_counted(store):
    results = compute_metrics(store, CONFIG, observed_until=ORIGIN + 42 * M)
    # Ended by 09:42: browser, abandoner, collector, latecomer; three added, one ordered.
    assert results["ecommerce.cart_add_rate"].sample_size == 4
    assert results["ecommerce.cart_add_rate"].value == pytest.approx(3 / 4)
    assert results["ecommerce.conversion_rate"].value == pytest.approx(1 / 4)


def test_metrics_do_not_read_reasons_or_outcome_attributes(store):
    stripped = MemoryPersistence()
    with stripped.transaction() as uow:
        for entity in store.entities():
            for name in ("reason", "cancel_reason", "return_reason", "order_id", "open_checkout_id"):
                entity.attributes.pop(name, None)
            uow.save_entity(entity)
        for event in store.events():
            uow.append_event(event)
    assert _values(stripped) == _values(store)


def test_an_empty_run_reports_reasons_and_never_a_rate_of_zero():
    results = compute_metrics(MemoryPersistence(), CONFIG, observed_until=ORIGIN)
    rates = {k: r for k, r in results.items() if k not in {
        "ecommerce.orders", "ecommerce.gross_merchandise_value", "ecommerce.net_merchandise_value"}}
    assert {r.status for r in rates.values()} == {"not_computable", "not_derivable", "downstream"}
    assert results["ecommerce.purchasers"].value is None
    assert "ADR-0023" in results["ecommerce.purchasers"].detail
    assert results["ecommerce.conversion_rate"].detail == "no session ended in the window"
    assert results["ecommerce.orders"].value == 0
    assert results["ecommerce.refund_rate"].status == "not_derivable"
