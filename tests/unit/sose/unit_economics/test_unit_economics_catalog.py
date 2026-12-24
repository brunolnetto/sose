"""Every unit-economics metric states unit, period, population, cohort and attribution (#741)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sose.unit_economics import BY_ID, METRICS, Derivability, UnitEconomicsMetric

ROOT = Path(__file__).resolve().parents[4]
PLAN = ROOT / "docs/architecture/metric-catalog-derivation.md"
DOC = ROOT / "docs/architecture/unit-economics.md"
CATALOG_IDS = {"finance.cac", "finance.cac_payback_months", "finance.ltv",
               "finance.ltv_cac_ratio", "hr.revenue_per_employee"}


def test_every_metric_is_fully_specified() -> None:
    assert {metric.metric_id for metric in METRICS if metric.catalog} == CATALOG_IDS
    assert len(BY_ID) == len(METRICS)
    for metric in METRICS:
        for name in ("unit", "period", "population", "cohort", "attribution", "formula"):
            assert getattr(metric, name), (metric.metric_id, name)
        if metric.on_main is not Derivability.DERIVED:
            assert metric.missing


def test_nothing_is_claimed_derived_on_main() -> None:
    # #960: FTE terms make hr.revenue_per_fte a proxy (bookings), derived with recognized revenue.
    # #963: the opt-in sales_pipeline subscription lifecycle makes the projection computable;
    # it is a proxy by construction, never observed.
    assert {metric.metric_id: metric.on_main for metric in METRICS} == {
        **dict.fromkeys(CATALOG_IDS, Derivability.PROXY),
        "hr.revenue_per_fte": Derivability.PROXY,
        "finance.ltv_projected": Derivability.PROXY}
    for metric in METRICS:
        if metric.on_main is Derivability.PROXY:
            assert metric.assumptions and metric.proxy_for


def test_the_plan_and_the_design_document_name_every_metric() -> None:
    plan = PLAN.read_text(encoding="utf-8")
    for metric_id in CATALOG_IDS:
        row = re.search(rf"^\| `{re.escape(metric_id)}` \| 3 \| (.+) \|$", plan, re.MULTILINE)
        assert row and "#741" in row.group(1), metric_id
    doc = DOC.read_text(encoding="utf-8")
    for metric in METRICS:
        assert f"`{metric.metric_id}`" in doc


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"on_main": Derivability.PROXY}, "only a proxy"),
    ({"on_main": Derivability.DERIVED, "proxy_for": "x"}, "only a proxy"),
    ({"on_main": Derivability.NOT_DERIVABLE}, "names what is missing"),
])
def test_a_definition_is_validated(kwargs, message) -> None:
    with pytest.raises(ValueError, match=message):
        UnitEconomicsMetric("x", "u", "p", "pop", "c", "a", "f", **kwargs)
