"""#733: marketing metrics are read from persisted transitions; gaps are never 0."""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest

from sose.examples.marketing_funnel.foundation import (
    CAMPAIGN,
    CONVERSION,
    DAY,
    EMAIL,
    LEAD,
    ORIGIN,
    SESSION,
)
from sose.examples.marketing_funnel.metric_catalog import BRIDGES, BY_ID, METRICS, MetricDefinition
from sose.examples.marketing_funnel.metrics import (
    FunnelRecords,
    compute,
    compute_metrics,
    signup_bridge_counts,
    spend_minor,
)
from sose.examples.marketing_funnel.simulation import run_happy_path
from sose.organizational.model_spec import EvidenceClass

ROOT = Path(__file__).resolve().parents[5]
H = timedelta(hours=1)


@pytest.fixture(scope="module")
def happy():
    store, _ = run_happy_path(days=10)
    return compute_metrics(store, start_at=ORIGIN, observed_until=ORIGIN + 10 * DAY)


def test_the_canonical_run_yields_every_derived_metric(happy):
    values = {k: r.value for k, r in happy.items() if r.status == "value"}
    assert values == {
        "marketing.website_sessions": 2, "marketing.website_conversion_rate": 0.5,
        "marketing.leads_generated": 1, "marketing.mql_volume": 1, "marketing.sql_volume": 1,
        "marketing.mql_to_sql_rate": 1.0, "marketing.email_open_rate": 1.0,
        "marketing.email_click_rate": 0.5, "marketing.unsubscribe_rate": 0.0,
        # 41 500 a day (two campaigns) from their launch at 10:00 on day 0 to the window end.
        "marketing.cost_per_lead": pytest.approx(41_500 * (10 - 1 / 24)),
        "marketing.cost_per_mql": pytest.approx(41_500 * (10 - 1 / 24)),
        "marketing.cost_per_sql": pytest.approx(41_500 * (10 - 1 / 24)),
    }


def test_metrics_the_domain_cannot_derive_are_reported_not_derivable(happy):
    missing = {k for k, r in happy.items() if r.status == "not_derivable"}
    assert missing == {m.metric_id for m in METRICS if m.derivability == "not_derivable"}
    assert missing == {"marketing.brand_search_share", "marketing.campaign_roi",
                       "marketing.customer_acquisition_growth", "marketing.marketing_influenced_revenue",
                       "marketing.marketing_sourced_revenue", "marketing.paid_media_roas"}
    assert all(happy[m].value is None and happy[m].detail for m in missing)


def test_an_empty_window_is_not_computable_never_zero():
    results = compute(FunnelRecords(start_at=ORIGIN, observed_until=ORIGIN + DAY))
    computable = {k for k, r in results.items() if r.status == "not_computable"}
    assert computable == {"marketing.website_conversion_rate", "marketing.mql_to_sql_rate",
                          "marketing.email_open_rate", "marketing.email_click_rate",
                          "marketing.unsubscribe_rate", "marketing.cost_per_lead",
                          "marketing.cost_per_mql", "marketing.cost_per_sql"}
    assert all(results[k].detail and results[k].value is None for k in computable)
    assert results["marketing.website_sessions"].value == 0  # a count of nothing is 0


def _records(until):
    records = FunnelRecords(start_at=ORIGIN, observed_until=until)
    records.budgets = {"c1": 240, "c2": 24}
    records.times[(CAMPAIGN, "launch")] = {"c1": ORIGIN - DAY, "c2": ORIGIN + 12 * H}
    records.times[(CAMPAIGN, "end")] = {"c1": ORIGIN + 6 * H}
    return records


def test_spend_counts_only_live_time_inside_the_window():
    # c1: 6 h of 240 a day inside the window; c2: 12 h of 24 a day.
    assert spend_minor(_records(ORIGIN + DAY)) == pytest.approx(60 + 12)
    assert spend_minor(_records(ORIGIN + 6 * H)) == pytest.approx(60)


def test_an_email_whose_response_window_is_still_open_is_censored():
    records = FunnelRecords(start_at=ORIGIN, observed_until=ORIGIN + 10 * H)
    records.responses_close = {"done": ORIGIN + 4 * H, "open": ORIGIN + 12 * H}
    records.times[(EMAIL, "deliver")] = {"done": ORIGIN + H, "open": ORIGIN + 9 * H}
    records.times[(EMAIL, "open")] = {"done": ORIGIN + 3 * H}
    results = compute(records)
    assert results["marketing.email_open_rate"].value == 1.0
    assert results["marketing.email_open_rate"].sample_size == 1


def test_the_signup_bridge_counts_visitors_and_signups():
    records = FunnelRecords(start_at=ORIGIN, observed_until=ORIGIN + DAY)
    records.session_visitor = {"s1": "v1", "s2": "v1", "s3": "v2"}
    records.times[(SESSION, "start")] = {"s1": ORIGIN, "s2": ORIGIN + H, "s3": ORIGIN + 2 * H}
    records.conversion_info = {"k1": ("signup", "s3"), "k2": ("lead", "s1")}
    records.times[(CONVERSION, "record")] = {"k1": ORIGIN + 2 * H, "k2": ORIGIN + H}
    records.times[(LEAD, "qualify")] = {}
    assert signup_bridge_counts(records) == {"visitors": 2, "signups": 1}


def test_the_catalog_declares_each_marketing_metric_of_the_derivation_plan_once():
    plan = (ROOT / "docs/architecture/metric-catalog-derivation.md").read_text()
    planned = set(re.findall(r"`(marketing\.[a-z_]+)`", plan))
    assert [m.metric_id for m in METRICS] == sorted(BY_ID)
    assert set(BY_ID) == planned and len(METRICS) == 18
    for metric in METRICS:
        if metric.derivability == "derived":
            assert metric.formula and metric.timestamps and metric.evidence_class is EvidenceClass.OBSERVED
    claimed = {m.metric_id for m in METRICS if m.ground_truth != "none"}
    assert claimed == {"marketing.email_open_rate", "marketing.email_click_rate",
                       "marketing.unsubscribe_rate", "marketing.mql_to_sql_rate",
                       "marketing.website_conversion_rate"}


def test_the_signup_conversion_bridge_names_what_is_recorded_and_what_is_missing():
    bridge = next(b for b in BRIDGES if b.metric_id == "product.signup_conversion_rate")
    assert "product_usage" in bridge.owner_domain and bridge.recorded_here and bridge.missing
    assert "signup_bridge_counts" in bridge.bridge


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"derivability": "derived", "missing_source": "x"}, "only a non-derivable metric"),
    ({"derivability": "not_derivable", "missing_source": "x"}, "has no evidence class"),
    ({"derivability": "proxy"}, "must state the assumption"),
])
def test_inconsistent_metric_definitions_are_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MetricDefinition("marketing.x", formula="f", unit="u", **kwargs)
