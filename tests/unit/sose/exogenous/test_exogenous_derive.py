"""#710: binding and input-dependent results; units, currency, periods never mixed."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sose.exogenous import (
    RATIO,
    ExogenousInputError,
    IncompatibleInputError,
    InputDependentResult,
    Operand,
    ResultStatus,
    Unit,
    bind,
    bind_at,
    difference,
    ratio,
)
from tests.support.exogenous_series import BRL, REGION, market, market_share, revenue, target


def test_binding_carries_series_version_hash_and_source():
    series = market()
    operand = bind(series, "2026-03")
    assert operand.exogenous and operand.value == 500_000
    assert operand.ref.series_id == series.series_id and operand.ref.version == 1
    assert operand.ref.content_sha256 == series.content_sha256
    assert operand.ref.source == "Acme Market Research"
    assert operand.to_dict()["origin"] == "exogenous"
    assert revenue().to_dict()["origin"] == "sose" and revenue().ref is None


def test_bind_at_takes_the_utc_calendar_period_of_a_logical_time():
    operand = bind_at(market(), datetime(2026, 3, 10, 12, tzinfo=UTC))
    assert operand.period == "2026-03" and operand.value == 500_000
    with pytest.raises(ExogenousInputError, match="does not cover"):
        bind_at(market(), datetime(2026, 4, 1, tzinfo=UTC))


def test_market_share_is_published_input_dependent_and_traced():
    result = market_share()
    data = result.to_dict()
    assert (data["status"], data["value"], data["reason"]) == ("published", 0.25, None)
    assert data["unit"] == "ratio:fraction" and result.unit == RATIO
    assert (data["derivability"], data["ground_truth"], data["simulated_by_sose"]) == (
        "input_dependent", "ineligible", False)
    assert "did not simulate" in data["statement"]
    assert data["inputs"] == [result.operands[1].ref.to_dict()]
    assert data["inputs"][0]["version"] == 1
    assert (data["period"], data["granularity"], data["dimensions"]) == ("2026-01", "month", REGION)


def test_missing_input_gives_no_value_and_says_why():
    data = market_share(period="2026-02").to_dict()
    assert data["status"] == ResultStatus.MISSING_INPUT and data["value"] is None
    assert "did not publish February" in data["reason"]


def test_zero_denominator_is_undefined_not_zero():
    zero = market(start="2026-01", end="2026-01", points=[{"period": "2026-01", "value": 0}])
    data = market_share(zero).to_dict()
    assert (data["status"], data["value"]) == ("undefined", None) and "zero" in data["reason"]


def test_kpi_attainment_gap_keeps_the_unit():
    gap = difference("strategy.revenue_target_gap", revenue(value=100_000),
                     bind(target(), "2026-01"), formula="sose revenue - exogenous target")
    data = gap.to_dict()
    assert (data["value"], data["unit"]) == (-20_000, "money:BRL")
    attainment = ratio("strategy.strategic_kpi_attainment", revenue(value=96_000),
                       bind(target(), "2026-01"), formula="sose revenue / exogenous target")
    assert attainment.to_dict()["value"] == 0.8


def test_two_exogenous_operands_are_allowed():
    result = difference("demo.target_vs_market", bind(target(), "2026-01"),
                        bind(market(), "2026-01"), formula="target - market")
    assert len(result.inputs) == 2 and result.to_dict()["value"] == -280_000


@pytest.mark.parametrize(("operand", "match"), [
    (revenue(unit=Unit.parse("money:USD")), "unit money:USD"),
    (revenue(unit=Unit.parse("count:orders")), "unit count:orders"),
    (revenue(period="2026-03"), "period month 2026-03"),
    (revenue(granularity="quarter", period="2026-Q1"), "period quarter 2026-Q1"),
    (revenue(dimensions={"region": "BR"}), "dimensions"),
])
def test_incompatible_operands_are_refused_never_converted(operand, match):
    with pytest.raises(IncompatibleInputError, match=match):
        ratio("strategy.market_share", operand, bind(market(), "2026-01"), formula="f")
    with pytest.raises(IncompatibleInputError):
        difference("demo.gap", bind(market(), "2026-01"), operand, formula="f")


def test_a_result_without_exogenous_input_is_not_input_dependent():
    with pytest.raises(ExogenousInputError, match="no exogenous operand"):
        ratio("demo.ratio", revenue(), revenue(), formula="a / b")


@pytest.mark.parametrize("kwargs", [
    {"metric_id": "Bad Id"}, {"metric_id": 3}, {"formula": ""},
])
def test_result_fields_are_validated(kwargs):
    fields = {"metric_id": "demo.share", "formula": "a / b", "operation": "ratio",
              "operands": (revenue(), bind(market(), "2026-01")), **kwargs}
    with pytest.raises(ExogenousInputError):
        InputDependentResult(**fields)
    with pytest.raises(ExogenousInputError, match="two operands"):
        InputDependentResult("demo.share", "a", "ratio", (bind(market(), "2026-01"),))


@pytest.mark.parametrize("fields", [
    {"source": ""},
    {"value": None},
    {"value": 1.5},
    {"value": 1, "missing_reason": "both"},
    {"period": "2026-Q1"},
])
def test_operands_are_validated(fields):
    base = {"source": "s", "value": 1, "unit": BRL, "granularity": "month", "period": "2026-01",
            "dimensions": {}}
    with pytest.raises(ExogenousInputError):
        Operand(**{**base, **fields})


def test_result_record_recomputes_and_replays_identically():
    for result in (market_share(), market_share(period="2026-02")):
        data = result.to_dict()
        assert InputDependentResult.from_dict(data) == result
        assert InputDependentResult.from_dict(data).to_dict() == data
    assert market_share().to_dict() == market_share().to_dict()


@pytest.mark.parametrize(("path", "value"), [
    (("value",), 0.5), (("status",), "published_by_sose"), (("derivability",), "computable"),
    (("simulated_by_sose",), True), (("inputs", 0, "version"), 2),
    (("operands", 0, "origin"), "exogenous"),
])
def test_tampered_result_record_is_refused(path, value):
    data = market_share().to_dict()
    target_dict = data
    for key in path[:-1]:
        target_dict = target_dict[key]
    target_dict[path[-1]] = value
    with pytest.raises(ExogenousInputError):
        InputDependentResult.from_dict(data)


@pytest.mark.parametrize("data", [
    {}, {"metric_id": "m", "formula": "f", "operation": "ratio", "operands": [{}]},
    {"metric_id": "m", "formula": "f", "operation": "product", "operands": []},
    {"metric_id": "m", "formula": "f", "operation": "ratio", "operands": None},
])
def test_malformed_result_record_is_refused(data):
    with pytest.raises(ExogenousInputError):
        InputDependentResult.from_dict(data)


def test_tampered_series_hash_in_a_reference_is_refused():
    data = market_share().to_dict()
    data["operands"][1]["ref"]["content_sha256"] = "zz"
    with pytest.raises(ExogenousInputError, match="content_sha256"):
        InputDependentResult.from_dict(data)
