"""Seeded operational quantity distributions of the Fleet dataset (#773).

The statistical tests draw fixed seeds, so they are deterministic; their bounds are
nonetheless set so that a correct generator would pass for almost any seed (KS at
alpha = 1e-6, mean z-test at 5 standard errors), and each runs on three seeds.
"""

from __future__ import annotations

import math
import random
import re
from datetime import timedelta
from pathlib import Path
from statistics import fmean, stdev

import pytest

from sose.core.randomness import CounterRandomSource
from sose.examples.fleet_management import distributions as dist
from sose.examples.fleet_management import quantities as q
from sose.examples.fleet_management.distributions import (
    DistributionError,
    Fixed,
    Triangular,
    TruncatedLogNormal,
    TruncatedNormal,
    Uniform,
)
from sose.examples.fleet_management.vocabulary import CURRENCIES, VEHICLE_CLASSES

ROOT = Path(__file__).resolve().parents[5]
DOC = ROOT / "docs/examples/fleet-management/quantities.md"
SEEDS = (11, 23, 37)
N = 2000
KS_CRITICAL = math.sqrt(-math.log(1e-6 / 2) / 2) / math.sqrt(N)
Z_BOUND = 5.0
DEFAULT_FINGERPRINT = "fdc5f1f6f388e797bd28902e704f4599101615ce7dd3fa6082415455a3c7c4c3"

CASES = [
    (name, key)
    for name, variable in q.DEFAULT_MODEL.variables.items()
    for key in variable.distributions
]


def _sample(model: q.QuantityModel, name: str, key: str, seed: int, n: int = N) -> list[float]:
    source = CounterRandomSource(seed)
    return [model.draw(source, name, f"case-{i}", key) for i in range(n)]


def _ks(values: list[float], distribution: dist.Distribution) -> float:
    ordered = sorted(values)
    n = len(ordered)
    return max(
        max((i + 1) / n - distribution.cdf(x), distribution.cdf(x) - i / n)
        for i, x in enumerate(ordered)
    )


def _z(values: list[float], distribution: dist.Distribution) -> float:
    return abs(fmean(values) - distribution.mean()) / (stdev(values) / math.sqrt(len(values)))


def _rejects(values: list[float], distribution: dist.Distribution) -> bool:
    return _ks(values, distribution) > KS_CRITICAL or _z(values, distribution) > Z_BOUND


# --- statistical properties -------------------------------------------------------------


@pytest.mark.parametrize(("name", "key"), CASES)
@pytest.mark.parametrize("seed", SEEDS)
def test_draws_follow_the_declared_distribution(name: str, key: str, seed: int) -> None:
    declared = q.DEFAULT_MODEL.variable(name).distribution(key)
    values = _sample(q.DEFAULT_MODEL, name, key, seed)
    low, high = declared.support()
    assert all(low <= value <= high for value in values)
    assert _ks(values, declared) < KS_CRITICAL
    assert _z(values, declared) < Z_BOUND


def _wrong_parameters(d: dist.Distribution) -> list[dist.Distribution]:
    if isinstance(d, TruncatedLogNormal):
        return [TruncatedLogNormal(d.median * 1.5, d.sigma, d.low, d.high),
                TruncatedLogNormal(d.median, d.sigma * 1.5, d.low, d.high)]
    if isinstance(d, TruncatedNormal):
        return [TruncatedNormal(d.mu + 0.5 * d.sd, d.sd, d.low, d.high),
                TruncatedNormal(d.mu, d.sd * 1.6, d.low, d.high)]
    if isinstance(d, Triangular):
        return [Triangular(d.low, d.low, d.high),
                Triangular(d.low, d.mode, d.high + (d.high - d.low) * 0.3)]
    assert isinstance(d, Uniform)
    return [Uniform(d.low, d.high - (d.high - d.low) * 0.2),
            Uniform(d.low + (d.high - d.low) * 0.2, d.high)]


def _swapped_family(d: dist.Distribution) -> dist.Distribution:
    low, high = d.support()
    if isinstance(d, Uniform):
        return Triangular(low, (low + high) / 2, high)
    return Uniform(low, high)


@pytest.mark.parametrize(("name", "key"), CASES)
def test_a_wrong_parameter_is_detected(name: str, key: str) -> None:
    declared = q.DEFAULT_MODEL.variable(name).distribution(key)
    for wrong in _wrong_parameters(declared):
        mutated = q.DEFAULT_MODEL.with_distribution(name, key, wrong, "mutant")
        assert _rejects(_sample(mutated, name, key, SEEDS[0]), declared), wrong


@pytest.mark.parametrize(("name", "key"), CASES)
def test_a_swapped_distribution_family_is_detected(name: str, key: str) -> None:
    declared = q.DEFAULT_MODEL.variable(name).distribution(key)
    mutated = q.DEFAULT_MODEL.with_distribution(name, key, _swapped_family(declared), "mutant")
    assert _rejects(_sample(mutated, name, key, SEEDS[0]), declared)


def test_swapping_the_parameters_of_two_vehicle_classes_is_detected() -> None:
    variable = q.DEFAULT_MODEL.variable("trip_distance")
    mutated = q.DEFAULT_MODEL.with_distribution(
        "trip_distance", "car", variable.distribution("heavy_truck"), "mutant")
    assert _rejects(_sample(mutated, "trip_distance", "car", SEEDS[0]),
                    variable.distribution("car"))
    assert mutated.fingerprint() != q.DEFAULT_MODEL.fingerprint()


def test_draws_from_another_stream_or_mechanism_are_not_the_declared_draws() -> None:
    source = CounterRandomSource(SEEDS[0])
    declared = q.DEFAULT_MODEL.variable("maintenance_duration").distribution("car")
    other = [declared.quantile(source.uniform(stream="trip", entity_id=f"case-{i}",
                                              mechanism="maintenance_duration"))
             for i in range(N)]
    assert other != _sample(q.DEFAULT_MODEL, "maintenance_duration", "car", SEEDS[0])


# --- reproducibility and isolation --------------------------------------------------------


def test_draws_do_not_depend_on_order_or_on_other_draws() -> None:
    source = CounterRandomSource(5)
    ids = [f"trip-{i}" for i in range(200)]
    forward = {i: q.trip_quantities(source, i, "car") for i in ids}
    shuffled = list(ids)
    random.Random(1).shuffle(shuffled)
    backward = {}
    for case in shuffled:
        q.maintenance_duration(source, case, "car")
        backward[case] = q.trip_quantities(CounterRandomSource(5), case, "car")
    assert backward == forward
    assert q.trip_quantities(source, ids[7], "car") == forward[ids[7]]


def test_draws_are_isolated_by_seed_case_mechanism_and_index() -> None:
    model = q.DEFAULT_MODEL
    a, b = CounterRandomSource(1), CounterRandomSource(2)
    assert model.draw(a, "trip_distance", "x", "car") != model.draw(b, "trip_distance", "x", "car")
    assert model.draw(a, "trip_distance", "x", "car") != model.draw(a, "trip_distance", "y", "car")
    assert model.draw(a, "toll_posting_delay", "x") != model.draw(a, "fuel_recording_delay", "x")
    assert model.draw(a, "telemetry_interval_factor", "v", index=0) != model.draw(
        a, "telemetry_interval_factor", "v", index=1)


def test_no_process_global_random_state_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_: object, **__: object) -> float:
        raise AssertionError("global random used")

    for name in ("random", "uniform", "gauss", "normalvariate", "lognormvariate",
                 "triangular", "seed"):
        monkeypatch.setattr(random, name, forbidden)
    source = CounterRandomSource(3)
    q.trip_quantities(source, "t", "car")
    q.fuel_purchase(source, "f", "car", "flex", "BRL")
    q.toll_charge(source, "x", "car", "USD")
    q.maintenance_duration(source, "w", "car")
    q.telemetry_interval(source, "v", 0, timedelta(seconds=30))
    for module in (dist, q):
        text = Path(module.__file__).read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import random|from random import)", text, re.MULTILINE)


# --- catalog, units, documentation and version --------------------------------------------


def test_every_variable_has_a_unit_stream_provenance_and_complete_keys() -> None:
    classes = {row[0] for row in VEHICLE_CLASSES}
    for variable in q.DEFAULT_MODEL.variables.values():
        assert variable.unit and variable.description
        assert variable.provenance == q.ASSUMED
        assert variable.stream in q.STREAMS
        keys = set(variable.distributions)
        assert keys == set(q.KEYS[variable.keyed_by])
        if variable.keyed_by == "vehicle_class":
            assert keys == classes
        if variable.keyed_by == "currency":
            assert keys == set(CURRENCIES)


def test_the_model_is_versioned_and_its_parameters_are_pinned() -> None:
    assert q.DEFAULT_MODEL.version == q.QUANTITY_MODEL_VERSION == 1
    assert q.DEFAULT_MODEL.scenario == "synthetic"
    # A changed parameter changes generated data: bump QUANTITY_MODEL_VERSION and
    # update quantities.md together with this value.
    assert q.DEFAULT_MODEL.fingerprint() == DEFAULT_FINGERPRINT


def test_every_variable_is_documented_with_unit_and_family() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "assumed and synthetic" in text
    assert f"`QUANTITY_MODEL_VERSION = {q.QUANTITY_MODEL_VERSION}`" in text
    assert DEFAULT_FINGERPRINT in text
    for name, variable in q.DEFAULT_MODEL.variables.items():
        rows = [line for line in text.splitlines() if line.startswith(f"| `{name}` |")]
        assert len(rows) == 1, name
        assert f"| {variable.unit} |" in rows[0] and f"`{variable.stream}`" in rows[0], name
        for distribution in variable.distributions.values():
            assert distribution.family in rows[0], name
    for d in (Fixed(1), Uniform(0, 1), Triangular(0, 1, 2), TruncatedNormal(0, 1, -1, 1),
              TruncatedLogNormal(1, 1, 0.5, 2)):
        assert f"`{d.family}`" in text


def test_the_deterministic_scenario_fixes_every_value_at_its_median() -> None:
    fixed = q.DEFAULT_MODEL.deterministic()
    assert fixed.scenario == "deterministic"
    assert fixed.fingerprint() != q.DEFAULT_MODEL.fingerprint()
    for name, key in CASES:
        declared = q.DEFAULT_MODEL.variable(name).distribution(key)
        assert set(_sample(fixed, name, key, 1, n=20)) == {declared.quantile(0.5)}
    trips = {q.trip_quantities(CounterRandomSource(s), f"t{s}", "car", fixed) for s in range(5)}
    assert len(trips) == 1


# --- operational values ---------------------------------------------------------------


def test_trip_duration_is_distance_over_speed() -> None:
    source = CounterRandomSource(9)
    for i in range(300):
        for kind, *_ in VEHICLE_CLASSES:
            trip = q.trip_quantities(source, f"t{i}", kind)
            expected = trip.distance_km / trip.average_speed_kmh * 3600
            assert abs(trip.duration.total_seconds() - expected) <= 0.5
            assert trip.duration >= timedelta(seconds=1)


def test_fuel_purchase_respects_tank_capacity_and_prices() -> None:
    source = CounterRandomSource(9)
    for i in range(300):
        for kind, _, _, tank, fuels in VEHICLE_CLASSES:
            for currency in CURRENCIES:
                buy = q.fuel_purchase(source, f"f{i}", kind, fuels[0], currency)
                assert 0 < buy.volume_l <= tank
                assert buy.amount == round(buy.volume_l * buy.unit_price, 2)
                assert buy.recording_delay >= timedelta(seconds=3)
    capped = q.DEFAULT_MODEL.with_distribution("refuel_fill_fraction", q.ANY, Fixed(1.5), "cap")
    assert q.fuel_purchase(source, "f", "car", "flex", "BRL", capped).volume_l == 50.0


def test_toll_charge_scales_with_the_vehicle_class() -> None:
    source = CounterRandomSource(4)
    car = q.toll_charge(source, "x", "car", "BRL")
    truck = q.toll_charge(source, "x", "heavy_truck", "BRL")
    assert truck.amount == pytest.approx(car.amount * 4, abs=0.02)
    assert truck.posting_delay == car.posting_delay > timedelta(0)


def test_maintenance_duration_lies_within_the_declared_bounds() -> None:
    source = CounterRandomSource(4)
    for kind, *_ in VEHICLE_CLASSES:
        low, high = q.DEFAULT_MODEL.variable("maintenance_duration").distribution(kind).support()
        for i in range(200):
            hours = q.maintenance_duration(source, f"w{i}", kind).total_seconds() / 3600
            assert low - 1 / 3600 <= hours <= high + 1 / 3600


def test_telemetry_intervals_are_positive_and_near_the_configured_interval() -> None:
    source = CounterRandomSource(4)
    interval = timedelta(seconds=1)
    gaps = [q.telemetry_interval(source, "v", i, interval) for i in range(500)]
    assert all(timedelta(seconds=0.9) <= gap <= timedelta(seconds=1.1) for gap in gaps)
    tiny = q.DEFAULT_MODEL.with_distribution("telemetry_interval_factor", q.ANY, Fixed(1e-9), "x")
    assert q.telemetry_interval(source, "v", 0, interval, tiny) == timedelta(microseconds=1)
    with pytest.raises(q.QuantityError, match="sample_interval"):
        q.telemetry_interval(source, "v", 0, timedelta(0))


@pytest.mark.parametrize("call", [
    lambda s: q.fuel_purchase(s, "f", "bus", "diesel", "BRL"),
    lambda s: q.toll_charge(s, "x", "bus", "BRL"),
    lambda s: q.trip_quantities(s, "t", "bus"),
    lambda s: q.fuel_purchase(s, "f", "car", "hydrogen", "BRL"),
    lambda s: q.DEFAULT_MODEL.draw(s, "fuel_consumption", "f"),
])
def test_unknown_keys_and_quantities_are_refused(call) -> None:
    with pytest.raises(q.QuantityError):
        call(CounterRandomSource(1))


# --- validation ---------------------------------------------------------------------------


@pytest.mark.parametrize("build", [
    lambda: Fixed(math.nan),
    lambda: Fixed(True),
    lambda: Uniform(1, 1),
    lambda: Uniform(0, math.inf),
    lambda: Triangular(0, 3, 2),
    lambda: Triangular(2, 2, 2),
    lambda: TruncatedNormal(0, 0, -1, 1),
    lambda: TruncatedNormal(0, 1, 10, 11),
    lambda: TruncatedNormal(0, 1, 1, -1),
    lambda: TruncatedLogNormal(0, 1, 1, 2),
    lambda: TruncatedLogNormal(1, 1, 0, 2),
    lambda: TruncatedLogNormal(1, 1, 3, 2),
    lambda: TruncatedLogNormal(1, -1, 1, 2),
    lambda: TruncatedLogNormal(1, 0.1, 100, 200),
])
def test_invalid_parameters_are_refused(build) -> None:
    with pytest.raises(DistributionError):
        build()


def test_cdf_inverts_quantile_and_mean_matches_definition() -> None:
    families = [Fixed(2.0), Uniform(1, 3), Triangular(0, 1, 4), Triangular(0, 0, 1),
                TruncatedNormal(5, 2, 1, 8), TruncatedLogNormal(10, 0.5, 2, 40)]
    for d in families[1:]:
        low, high = d.support()
        for u in (0.0, 0.1, 0.37, 0.5, 0.9, 0.999):
            assert d.cdf(d.quantile(u)) == pytest.approx(u, abs=1e-9)
        assert d.cdf(low - 1) == 0.0 and d.cdf(high + 1) == 1.0
        assert low < d.mean() < high
    assert families[0].quantile(0.3) == families[0].mean() == 2.0
    assert families[0].cdf(1.9) == 0.0 and families[0].cdf(2.0) == 1.0
    assert families[0].support() == (2.0, 2.0)
    assert dist.describe(families[4]) == {"family": "truncated_normal", "mu": 5, "sd": 2,
                                          "low": 1, "high": 8}


def test_variables_and_models_are_validated() -> None:
    good = {q.ANY: Uniform(1, 2)}
    with pytest.raises(q.QuantityError, match="stream"):
        q.Variable("v", "population", "h", None, good, "d")
    with pytest.raises(q.QuantityError, match="unit"):
        q.Variable("v", "trip", "", None, good, "d")
    with pytest.raises(q.QuantityError, match="keys"):
        q.Variable("v", "trip", "h", "vehicle_class", good, "d")
    with pytest.raises(q.QuantityError, match="keys"):
        q.Variable("v", "trip", "h", "tenant", good, "d")
    with pytest.raises(q.QuantityError, match="> 0"):
        q.Variable("v", "trip", "h", None, {q.ANY: Uniform(-1, 2)}, "d")
    variable = q.Variable("v", "trip", "h", None, good, "d")
    with pytest.raises(q.QuantityError, match="registered"):
        q.QuantityModel({"w": variable})
    with pytest.raises(q.QuantityError, match="unknown key"):
        q.DEFAULT_MODEL.with_distribution("trip_speed", "bus", Uniform(1, 2), "x")
    with pytest.raises(TypeError):
        q.DEFAULT_MODEL.variables["v"] = variable  # type: ignore[index]
