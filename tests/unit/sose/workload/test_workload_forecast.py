"""#755: the workload ``forecast`` block, forecast targets and the issue grid (ADR-0016 adapter)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from sose.domain.entity import Entity
from sose.examples.catalog import builtin_catalog
from sose.examples.warehouse_fulfillment.config import WarehouseFulfillmentConfig
from sose.examples.warehouse_fulfillment.workload import (
    ORDERS_REQUESTED,
    UNITS_REQUESTED,
    requested_units,
)
from sose.workload.forecast import (
    DeclaredPolicy,
    declared_policies,
    demand_model,
    grid_index,
    issue_due,
    observed_buckets,
)
from sose.workload.forecast_target import ForecastTarget
from sose.workload.spec import WorkloadSpec
from sose.workload.support import WorkloadRun, WorkloadSupport, require_workload_support

ORDERS = "warehouse_fulfillment.orders_requested"
POLICY = {"name": "naive", "target": ORDERS, "method": "naive"}
FORECAST = {"period": "PT1H", "policies": [POLICY]}
BASE = {"arrival": {"kind": "poisson", "rate": 3.0}, "horizon": {"until": "PT10H"}}
CATALOG = builtin_catalog()
WF = CATALOG.get("warehouse_fulfillment")


def _spec(**overrides) -> WorkloadSpec:
    return WorkloadSpec.model_validate({**BASE, "forecast": FORECAST, **overrides})


def test_a_spec_without_forecast_keeps_its_canonical_json():
    spec = WorkloadSpec.model_validate({"arrival": {"kind": "poisson", "rate": 2},
                                        "horizon": {"max_cases": 3}})
    assert spec.canonical_json() == (
        '{"version":1,"stream":"arrivals","seed":null,"arrival":{"kind":"poisson","rate":2.0,'
        '"per":"PT1H"},"horizon":{"max_cases":3,"until":null},"attributes":{},"decisions":{}}')
    assert "forecast" not in spec.model_dump(mode="json")


def test_a_forecast_block_round_trips():
    spec = _spec()
    assert '"forecast":{"period":"PT1H"' in spec.canonical_json()
    assert WorkloadSpec.model_validate_json(spec.canonical_json()) == spec
    assert spec.forecast.min_pairs == 10 and spec.forecast.policies[0].horizon == 1


@pytest.mark.parametrize(("overrides", "message"), [
    ({"horizon": {"max_cases": 5}}, "requires horizon.until"),
    ({"horizon": {"until": "PT10H", "max_cases": 5}}, "case cap truncates demand"),
    ({"horizon": {"until": "PT30M"}}, "must not exceed horizon.until"),
    ({"forecast": {"period": "PT1H", "policies": [POLICY, POLICY]}}, "names must be unique"),
    ({"forecast": {"period": "PT1H", "policies": []}}, "at least 1 item"),
    ({"forecast": {"period": "PT1H", "policies": [{**POLICY, "method": "arima"}]}}, "naive"),
    ({"forecast": {"period": "PT1H", "policies": [
        {**POLICY, "method": "moving_average", "params": {"window": 0}}]}}, "window must be"),
    ({"forecast": {"period": "PT1H", "policies": [
        {**POLICY, "method": "moving_average", "params": {"window": 2.0}}]}}, "window must be"),
    ({"forecast": {"period": "PT1H", "policies": [
        {**POLICY, "method": "exponential_smoothing", "params": {"alpha": 1.5, "window": 3}}]}},
     "alpha must be"),
    ({"forecast": {"period": "PT1H", "policies": [{**POLICY, "name": "Bad Name"}]}}, "name must match"),
    ({"forecast": {"period": "PT1H", "policies": [{**POLICY, "horizon": 0}]}}, "greater than or equal"),
    ({"forecast": {"period": "PT1H", "policies": [POLICY], "extra": 1}}, "Extra inputs"),
])
def test_invalid_forecast_blocks_are_refused(overrides, message):
    with pytest.raises(ValidationError, match=message):
        _spec(**overrides)


def test_warehouse_fulfillment_declares_two_demand_targets():
    described = WF.describe_config()["workload"]["forecast_targets"]
    assert described[ORDERS] == {"unit": "orders", "poisson_counts": True,
                                 "history_source": ORDERS_REQUESTED.history_source}
    assert described["warehouse_fulfillment.units_requested"]["poisson_counts"] is False
    require_workload_support(WF, _spec())


@pytest.mark.parametrize("domain", ["manufacturing", "mro", "tutorial_job"])
def test_domains_without_forecast_targets_refuse_a_forecast_block(domain):
    definition = CATALOG.get(domain)
    assert "forecast_targets" not in definition.describe_config()["workload"]
    with pytest.raises(ValueError, match="has no forecast target"):
        definition.workload.validate(_spec(), domain=domain)


@pytest.mark.parametrize("domain", ["p2p", "logistics", "order_to_cash"])
def test_single_flow_supply_chain_domains_have_no_demand_series(domain):
    """One configured order or shipment per run: no history to forecast from (#755 audit)."""
    assert CATALOG.get(domain).workload is None


def test_an_unknown_target_is_refused_by_the_domain():
    with pytest.raises(ValueError, match="no forecast target 'x.y'"):
        require_workload_support(WF, _spec(forecast={"period": "PT1H",
                                                     "policies": [{**POLICY, "target": "x.y"}]}))


def test_forecast_targets_are_validated():
    with pytest.raises(ValueError, match="needs a name"):
        ForecastTarget(name="t", unit="u", history_source=" ", demand=lambda case, config: 1.0)
    with pytest.raises(ValueError, match="registered as 'other'"):
        WorkloadSupport(case_entity_type=WF.workload.case_entity_type, arrival_command="arrive",
                        create_case=lambda *a, **k: None, reconcile_cases=lambda *a: None,
                        forecast_targets={"other": ORDERS_REQUESTED})


def test_requested_units_default_to_the_canonical_quantity():
    config = WarehouseFulfillmentConfig(requested_quantity=7)
    order = Entity(id="o", entity_type="warehouse_workload_order", state="requested", attributes={})
    assert requested_units(order, config) == 7.0
    order.attributes["units"] = "3"
    assert requested_units(order, config) == 3.0
    assert UNITS_REQUESTED.demand(order, config) == 3.0 and ORDERS_REQUESTED.demand(order, config) == 1.0


ORIGIN = datetime(2027, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.mark.parametrize(("now", "step", "expected"), [
    (ORIGIN + 3 * HOUR, timedelta(minutes=30), 3),
    (ORIGIN + 3 * HOUR + timedelta(minutes=30), timedelta(minutes=30), None),
    (ORIGIN + 2 * HOUR, HOUR, 2),
    (ORIGIN + 2 * HOUR + timedelta(minutes=20), timedelta(minutes=20), None),
    (ORIGIN + HOUR, HOUR, 1),
])
def test_grid_index_is_the_bucket_starting_now(now, step, expected):
    assert grid_index(now, step=step, origin=ORIGIN, period=HOUR) == expected


def test_a_bucket_starting_inside_a_tick_is_refused():
    with pytest.raises(ValueError, match="multiple of tick_step"):
        grid_index(ORIGIN + 2 * HOUR, step=2 * HOUR, origin=ORIGIN,
                   period=HOUR)


def _run(spec) -> WorkloadRun:
    return WorkloadRun(spec=spec.with_seed(1), domain=WF.name, support=WF.workload)


def test_without_a_forecast_block_nothing_is_declared_or_issued():
    run = _run(WorkloadSpec.model_validate(BASE))
    assert declared_policies(run, WF.default_config()) == ()
    assert issue_due(None, None, run=run, config=WF.default_config()) == ()


def test_the_demand_model_is_declared_only_for_poisson_order_counts():
    config = WF.default_config()
    run = _run(_spec(forecast={"period": "PT2H", "policies": [
        POLICY, {**POLICY, "name": "units", "target": "warehouse_fulfillment.units_requested"}]}))
    orders, units = declared_policies(run, config)
    assert isinstance(orders, DeclaredPolicy)
    assert orders.policy.origin == config.start_at.isoformat()
    assert demand_model(run, orders).rate_per_period == 6.0
    assert demand_model(run, units) is None
    deterministic = _run(_spec(arrival={"kind": "deterministic", "interval": "PT10M"}))
    assert demand_model(deterministic, declared_policies(deterministic, config)[0]) is None


def test_observed_buckets_stop_at_the_series_end():
    run = _run(_spec())
    config = SimpleNamespace(start_at=ORIGIN)
    assert observed_buckets(run, config, ORIGIN - HOUR) == 0
    assert observed_buckets(run, config, ORIGIN + 3 * HOUR + timedelta(minutes=59)) == 3
    assert observed_buckets(run, config, ORIGIN + 40 * HOUR) == 10


FORECAST_TOML = """
[domain]
name = "warehouse_fulfillment"

[domain.workload]
arrival = { kind = "poisson", rate = 4.0 }
horizon = { until = "PT30H" }

[domain.workload.forecast]
period = "PT1H"
min_pairs = 10

[[domain.workload.forecast.policies]]
name = "ma4-orders"
target = "warehouse_fulfillment.orders_requested"
method = "moving_average"
params = { window = 4 }
horizon = 1

[persistence]
adapter = "memory"

[runtime]
backend = "simpy"

[job]
id = "wf-forecast"
"""


def test_the_documented_toml_block_validates(tmp_path):
    from sose.cli_validation import _validate_config

    path = tmp_path / "sose.toml"
    path.write_text(FORECAST_TOML, encoding="utf-8")
    forecast = _validate_config(path)["workload"]["forecast"]
    assert forecast["period"] == "PT1H"
    assert forecast["policies"] == [{"name": "ma4-orders", "target": ORDERS, "method": "moving_average",
                                     "params": {"window": 4}, "horizon": 1}]
