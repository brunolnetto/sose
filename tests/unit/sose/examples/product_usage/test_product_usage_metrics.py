"""#731: the product metric catalog and its derivation from persisted records."""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest

from sose.examples.product_usage.foundation import ACTIVATION, DAY, ONBOARDING, ORIGIN, TRIAL
from sose.examples.product_usage.metric_catalog import METRICS, MetricDefinition
from sose.examples.product_usage.metrics import UsageRecords, compute, compute_metrics
from sose.examples.product_usage.simulation import run_happy_path
from sose.organizational.model_spec import EvidenceClass
from sose.persistence.memory import MemoryPersistence

DERIVATION = Path(__file__).parents[5] / "docs/architecture/metric-catalog-derivation.md"
SPECIFICATION = Path(__file__).parents[5] / "docs/examples/product-usage/specification.md"


def test_the_catalog_declares_each_product_metric_of_the_derivation_plan_once():
    planned = set(re.findall(r"^\| `(product\.[a-z0-9_]+)` \|", DERIVATION.read_text(), re.MULTILINE))
    assert len(planned) == 20
    assert [m.metric_id for m in METRICS] == sorted(planned)


def test_every_metric_is_classified_with_its_evidence_and_documented():
    specification = SPECIFICATION.read_text()
    by_status = {}
    for metric in METRICS:
        by_status.setdefault(metric.derivability, []).append(metric.metric_id)
        assert f"`{metric.metric_id}`" in specification
        assert metric.formula and metric.unit
        if metric.derivability == "not_derivable":
            assert metric.evidence_class is None and metric.missing_source
        else:
            assert metric.evidence_class is EvidenceClass.OBSERVED and metric.timestamps
    assert sorted(by_status["not_derivable"]) == ["product.product_revenue_per_user",
                                                  "product.signup_conversion_rate"]
    assert by_status["proxy"] == ["product.north_star_value"]
    assert len(by_status["derived"]) == 17
    assert {m.metric_id for m in METRICS if m.ground_truth != "none"} == {
        "product.retention_d1", "product.retention_d7", "product.retention_d30"}


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"derivability": "derived", "missing_source": "x"}, "missing source"),
    ({"derivability": "not_derivable", "missing_source": "x"}, "no evidence class"),
    ({"derivability": "proxy"}, "assumption"),
])
def test_a_metric_definition_must_be_consistent(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MetricDefinition("product.x", formula="f", unit="u", **kwargs)


def test_an_empty_run_reports_reasons_and_never_zero():
    results = compute_metrics(MemoryPersistence(), start_at=ORIGIN, observed_until=ORIGIN)
    assert {r.status for r in results.values()} == {"not_computable", "not_derivable"}
    assert results["product.dau"].detail == "no complete day was observed"
    assert results["product.signup_conversion_rate"].status == "not_derivable"
    assert "#733" in results["product.signup_conversion_rate"].detail
    assert all(r.value is None for r in results.values())


def test_the_canonical_journey_gives_its_known_values():
    persistence, _ = run_happy_path(days=16)
    results = compute_metrics(persistence, start_at=ORIGIN, observed_until=ORIGIN + 16 * DAY)
    value = {k: r.value for k, r in results.items()}
    assert value["product.activation_rate"] == 1.0
    assert value["product.time_to_activation"] == pytest.approx(49.25)
    assert value["product.avg_session_duration"] == pytest.approx(20.0)
    assert value["product.dau"] == pytest.approx(5 / 16)
    assert value["product.trial_to_paid_rate"] == 1.0
    assert value["product.onboarding_completion_rate"] == 1.0
    assert value["product.retention_d1"] == 1.0 and value["product.retention_d7"] == 0.0
    assert value["product.feature_usage_frequency"] == {
        "create_project": 5.0, "invite_teammate": 5.0, "run_report": 5.0}
    assert value["product.wau"] == 0 and value["product.north_star_value"] == 0
    assert results["product.session_frequency"].detail == "no user was active in the period"
    assert results["product.free_to_paid_rate"].status == "not_computable"
    assert results["product.mau"].detail == "fewer than 30 complete days were observed"
    assert results["product.retention_d30"].detail == "no cohort user has a complete day 30"


def _records() -> UsageRecords:
    """Two users over 31 days; one closes, one upgrades from the free tier."""
    records = UsageRecords(start_at=ORIGIN, observed_until=ORIGIN + 31 * DAY)
    records.signed_up = {"u1": ORIGIN, "u2": ORIGIN + 20 * DAY}
    records.closed = {"u2": ORIGIN + 29 * DAY}
    records.first_day = {"u1": 0, "u2": 20}
    for day, user in ((0, "u1"), (1, "u1"), (30, "u1"), (20, "u2"), (27, "u2"), (30, "u2")):
        session = f"s-{user}-{day}"
        records.session_user[session] = user
        records.starts[session] = ORIGIN + day * DAY + timedelta(hours=1)
        records.ends[session] = ORIGIN + day * DAY + timedelta(hours=2)
        records.use_info[f"use-{session}"] = (user, "run_report", True)
        records.use_times[f"use-{session}"] = records.starts[session] + timedelta(minutes=5)
    records.ends.pop("s-u2-30")
    records.outcomes[(TRIAL, "expire", "active")] = [("t1", ORIGIN + 14 * DAY), ("t2", ORIGIN + 34 * DAY)]
    records.outcomes[(TRIAL, "purchase", "expired")] = [("t1", ORIGIN + 30 * DAY)]
    records.outcomes[(ACTIVATION, "activate", "tracking")] = [("a1", ORIGIN + 2 * DAY)]
    records.outcomes[(ONBOARDING, "lapse", "in_progress")] = [("o2", ORIGIN + 34 * DAY)]
    records.activation_user = {"a1": "u1"}
    records.milestone_use = {"u1": "use-s-u1-1"}
    return records


def test_thirty_day_metrics_censoring_and_growth_are_computed_from_records():
    results = compute(_records())
    value = {k: r.value for k, r in results.items()}
    assert value["product.mau"] == 2
    assert value["product.dau"] == pytest.approx(6 / 31)
    assert value["product.dau_mau_ratio"] == pytest.approx((5 / 30) / 2)
    assert value["product.wau"] == 2 and value["product.session_frequency"] == pytest.approx(3 / 2)
    assert value["product.north_star_value"] == 3
    assert results["product.avg_session_duration"].sample_size == 5
    assert value["product.free_to_paid_rate"] == 1.0
    assert value["product.time_to_activation"] == pytest.approx(25 + 5 / 60)
    assert results["product.onboarding_completion_rate"].status == "not_computable"
    assert value["product.retention_d1"] == pytest.approx(1 / 2)
    assert value["product.retention_d7"] == pytest.approx(1 / 2)
    assert value["product.retention_d30"] == 1.0  # u1 is the only eligible user
    # Registered users: 2 a week before the end (u2 signed up on day 20), 1 at the end.
    assert value["product.user_growth_rate"] == pytest.approx(-0.5)
    assert value["product.feature_adoption_rate"] == {"run_report": 1.0}


def test_growth_needs_a_registered_base():
    records = _records()
    records.signed_up = {"u2": ORIGIN + 26 * DAY}
    records.activation_user = {}
    records.outcomes.pop((ACTIVATION, "activate", "tracking"))
    assert compute(records)["product.user_growth_rate"].detail == (
        "no user was registered at the start of the period")


def test_no_activity_in_the_last_30_days_has_no_ratio():
    records = UsageRecords(start_at=ORIGIN, observed_until=ORIGIN + 30 * DAY)
    assert compute(records)["product.dau_mau_ratio"].detail == "no user was active in the period"


def test_an_activation_without_a_recorded_milestone_time_is_not_averaged():
    records = _records()
    records.milestone_use = {}
    result = compute(records)["product.time_to_activation"]
    assert result.status == "not_computable" and result.sample_size == 0
