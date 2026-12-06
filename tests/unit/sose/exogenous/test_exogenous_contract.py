"""#710: InputSeries v1 is typed, versioned, validated and labelled input-dependent."""
from __future__ import annotations

import pytest

from sose.exogenous import (
    CONTRACT,
    CONTRACT_VERSION,
    KIND_RULES,
    Dimension,
    ExogenousInputError,
    InputSeries,
    MissingPolicy,
    Point,
    Provenance,
    SeriesKind,
    Unit,
    series_id,
)
from tests.support.exogenous_series import PROVENANCE, market, series_data


def test_series_is_typed_versioned_and_labelled_exogenous():
    series = market()
    data = series.to_dict()
    assert series.unit == Unit(Dimension.MONEY, "BRL") and str(series.unit) == "money:BRL"
    assert series.kind is SeriesKind.MARKET_SIZE and series.missing_policy is MissingPolicy.MARK
    assert (data["contract"], data["contract_version"]) == (CONTRACT, CONTRACT_VERSION)
    assert data["version"] == 1 and data["series_id"] == series_id("br.retail.market_size")
    assert data["dimensions"] == {"region": "BR", "segment": "retail"}
    assert data["provenance"]["source"] == PROVENANCE["source"]
    assert data["provenance"]["ingested_on"] == "2026-04-03"
    assert (data["data_origin"], data["derivability"], data["ground_truth"]) == (
        "exogenous", "input_dependent", "ineligible")
    assert "did not simulate" in data["statement"]


def test_serialized_series_round_trips_and_its_hash_pins_the_content():
    series = market()
    assert InputSeries.from_dict(series.to_dict()) == series
    assert market().content_sha256 == series.content_sha256
    assert market(version=2).content_sha256 != series.content_sha256
    changed = series_data(points=[{"period": "2026-01", "value": 1}, *series_data()["points"][1:]])
    assert market(**changed).content_sha256 != series.content_sha256


@pytest.mark.parametrize("field", ["series_id", "content_sha256", "data_origin", "derivability",
                                   "ground_truth", "statement"])
def test_computed_fields_must_recompute(field):
    data = market().to_dict()
    data[field] = "computable" if field == "derivability" else "x"
    with pytest.raises(ExogenousInputError, match=f"{field} does not recompute"):
        InputSeries.from_dict(data)


def test_unknown_and_wall_clock_fields_are_refused():
    with pytest.raises(ExogenousInputError, match="unknown fields"):
        InputSeries.from_dict({**series_data(), "simulated": True})
    with pytest.raises(ExogenousInputError, match="wall-clock"):
        InputSeries.from_dict({**series_data(), "generated_at": "2026-04-03T00:00:00Z"})
    with pytest.raises(ExogenousInputError, match="mapping"):
        InputSeries.from_dict(["not", "a", "mapping"])


@pytest.mark.parametrize("data", [
    {k: v for k, v in series_data().items() if k != "unit"},
    {**series_data(), "points": ["2026-01"]},
    {**series_data(), "points": [{"period": "2026-01", "value": 1, "extra": 1}]},
    {**series_data(), "provenance": {"source": "x"}},
])
def test_malformed_series_is_refused(data):
    with pytest.raises(ExogenousInputError, match="malformed series"):
        InputSeries.from_dict(data)


def test_gap_in_coverage_must_be_an_explicit_missing_point():
    points = [p for p in series_data()["points"] if p["period"] != "2026-02"]
    with pytest.raises(ExogenousInputError, match="explicit missing point"):
        market(points=points)
    with pytest.raises(ExogenousInputError, match="once, in order"):
        market(points=list(reversed(series_data()["points"])))


def test_reject_policy_refuses_any_missing_point():
    with pytest.raises(ExogenousInputError, match="missing under the reject policy"):
        market(missing_policy="reject")


def test_missing_point_is_never_filled():
    series = market()
    point = series.point("2026-02")
    assert point.missing and point.value is None and "February" in point.missing_reason


def test_period_outside_coverage_is_an_error_not_a_default():
    with pytest.raises(ExogenousInputError, match="does not cover 2026-04"):
        market().point("2026-04")
    with pytest.raises(ExogenousInputError, match="does not cover 2025-12"):
        market().point("2025-12")
    with pytest.raises(ExogenousInputError, match="not a month period"):
        market().point("2026-Q1")


@pytest.mark.parametrize("point", [
    {"period": "2026-01", "value": None},
    {"period": "2026-01", "value": 1, "missing_reason": "both"},
    {"period": "2026-01", "value": None, "missing_reason": "  "},
])
def test_point_holds_a_value_or_a_reason(point):
    with pytest.raises(ExogenousInputError):
        Point(**point)


@pytest.mark.parametrize(("unit", "value"), [
    ("money:BRL", 1.5), ("money:BRL", True), ("count:searches", 2.0), ("quantity:kg", "1"),
    ("quantity:kg", float("nan")), ("duration:hours", float("inf")),
])
def test_values_must_fit_their_unit(unit, value):
    kind = "configured_value"
    with pytest.raises(ExogenousInputError, match="is not a"):
        market(kind=kind, unit=unit, start="2026-01", end="2026-01",
               points=[{"period": "2026-01", "value": value}])


@pytest.mark.parametrize("text", ["BRL", "money:brl", "money:", "ratio:percent", "duration:weeks",
                                  "count:Bad Name", "length:m", 7])
def test_invalid_units_are_refused(text):
    with pytest.raises(ExogenousInputError):
        Unit.parse(text)


def test_units_are_structural_and_print_back():
    for text in ("money:USD", "count:customers", "quantity:kg", "duration:days", "ratio:fraction"):
        assert str(Unit.parse(text)) == text
    assert Unit.parse("money:USD") != Unit.parse("money:BRL")


@pytest.mark.parametrize(("kind", "unit", "value"), [
    ("competitor_share", "money:BRL", 1),
    ("search_volume", "money:BRL", 1),
    ("wallet_size", "count:customers", 1),
    ("market_size", "ratio:fraction", 0.5),
    ("external_forecast", "duration:days", 1.0),
])
def test_each_kind_has_its_units(kind, unit, value):
    with pytest.raises(ExogenousInputError, match="cannot be in"):
        market(kind=kind, unit=unit, start="2026-01", end="2026-01",
               points=[{"period": "2026-01", "value": value}])


@pytest.mark.parametrize(("kind", "unit", "value"), [
    ("competitor_share", "ratio:fraction", 1.2), ("competitor_share", "ratio:fraction", -0.1),
    ("market_size", "money:BRL", -1), ("search_volume", "count:searches", -5),
])
def test_bounded_kinds_refuse_values_out_of_range(kind, unit, value):
    with pytest.raises(ExogenousInputError, match="outside"):
        market(kind=kind, unit=unit, start="2026-01", end="2026-01",
               points=[{"period": "2026-01", "value": value}])


def test_kpi_targets_may_be_negative_and_any_unit():
    assert set(KIND_RULES[SeriesKind.KPI_TARGET][0]) == set(Dimension)
    series = market(kind="kpi_target", unit="money:USD", start="2026", end="2026",
                    granularity="year", points=[{"period": "2026", "value": -50_000}])
    assert series.point("2026").value == -50_000


@pytest.mark.parametrize("changes", [
    {"version": 0}, {"version": True}, {"version": "1"}, {"name": "Bad Name"},
    {"dimensions": {"Region": "BR"}}, {"dimensions": {"region": ""}}, {"dimensions": ["BR"]},
    {"contract_version": "2.0"}, {"contract": "other"},
])
def test_identity_fields_are_validated(changes):
    with pytest.raises(ExogenousInputError):
        market(**changes)


@pytest.mark.parametrize("changes", [
    {"source": " "}, {"reference": ""}, {"as_of": "2026/04/01"}, {"as_of": 20260401},
    {"ingested_on": "2026-02-30"}, {"ingested_on": "2026-03-31"}, {"note": ""},
])
def test_provenance_is_required_and_ingestion_follows_as_of(changes):
    with pytest.raises(ExogenousInputError):
        Provenance(**{**PROVENANCE, **changes})


def test_provenance_note_is_kept():
    series = market(provenance={**PROVENANCE, "note": "converted from a PDF table by hand"})
    assert series.to_dict()["provenance"]["note"].startswith("converted")


def test_derivability_reuses_the_financial_metrics_classification():
    from sose.accounting import Derivability
    from sose.exogenous import DERIVABILITY

    assert DERIVABILITY == Derivability.INPUT_DEPENDENT
    assert market().to_dict()["derivability"] == Derivability.INPUT_DEPENDENT.value
