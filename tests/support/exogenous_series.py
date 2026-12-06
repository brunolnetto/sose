"""Builders of exogenous input series for the #710 tests."""

from __future__ import annotations

from sose.exogenous import InputSeries, Unit, bind, ratio, sose_measure

PROVENANCE = {"source": "Acme Market Research", "reference": "acme-br-retail-2026-q1",
              "as_of": "2026-04-01", "ingested_on": "2026-04-03"}
BRL = Unit.parse("money:BRL")
REGION = {"region": "BR", "segment": "retail"}


def series_data(**changes) -> dict:
    data = {"name": "br.retail.market_size", "kind": "market_size", "unit": "money:BRL",
            "granularity": "month", "dimensions": dict(REGION), "start": "2026-01",
            "end": "2026-03",
            "points": [{"period": "2026-01", "value": 400_000},
                       {"period": "2026-02", "value": None,
                        "missing_reason": "source did not publish February"},
                       {"period": "2026-03", "value": 500_000}],
            "missing_policy": "mark", "version": 1, "provenance": dict(PROVENANCE)}
    data.update(changes)
    return data


def market(**changes) -> InputSeries:
    return InputSeries.from_dict(series_data(**changes))


def target(**changes) -> InputSeries:
    data = series_data(name="strategy.revenue_target", kind="kpi_target", start="2026-01",
                       end="2026-02", missing_policy="reject",
                       points=[{"period": "2026-01", "value": 120_000},
                               {"period": "2026-02", "value": 130_000}])
    data.update(changes)
    return InputSeries.from_dict(data)


def revenue(period: str = "2026-01", value: int = 100_000, **changes):
    fields = {"source": "sose.metric:finance.revenue (accrual, minor units)", "value": value,
              "unit": BRL, "granularity": "month", "period": period, "dimensions": REGION}
    fields.update(changes)
    return sose_measure(**fields)


def market_share(series: InputSeries | None = None, period: str = "2026-01", value: int = 100_000):
    series = series or market()
    return ratio("strategy.market_share", revenue(period, value), bind(series, period),
                 formula="sose revenue / exogenous market size")
