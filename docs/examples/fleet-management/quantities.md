# Fleet operational quantities: seeded distributions (v1)

- **Status:** Implemented. The telemetry generator (#774, [telemetry.md](telemetry.md))
  uses `telemetry_interval` and the trip speed of `trip_quantities`. Not wired into a
  workload, trip or transaction producer yet (#766, #767, #772).
- **Issue:** #773 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/` (`distributions.py`, `quantities.py`)
- **Builds on:** the [dataset contract](dataset.md) (#770, section 3 Randomness) and
  the [population](population.md) vocabulary (#771)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_quantities.py`

This document declares the distributions of the continuous quantities that Fleet
processes need: trip distance, speed and duration, fuel quantity, unit price and
amount, toll amount, maintenance duration, recording and posting delays, and the
telemetry sampling interval. Branching decisions of a process (does a trip get
interrupted, is a transaction reversed) are probabilistic transitions (#761, #772),
not quantities; no transition weight models a quantity, and no quantity decides a
branch.

## 1. Parameters are assumed and synthetic

Every parameter below is **assumed and synthetic**: chosen to look plausible for a
Brazilian-style mixed fleet, not fitted to, estimated from, or validated against any
observation. Each variable carries `provenance = "assumed-synthetic"`. A dataset drawn
from these values is evidence of the generator, never of a real fleet. A parameter
taken from a real source later must change its provenance and cite the source here.

## 2. Draws

`QuantityModel.draw(source, name, entity_id, key, index)` is the only way a value is
drawn. It makes one `CounterRandomSource(config.seed).uniform` draw keyed by:

| Key part | Value |
|---|---|
| stream | the variable's stream (`trip`, `fuel`, `toll`, `maintenance`, `telemetry`) |
| entity_id | the identity of the case: trip, fuel or toll transaction, work order, or vehicle for telemetry. Each identity recipe belongs to the issue that adds the record (#764 to #774). |
| mechanism | the variable name, for example `trip_distance` |
| draw_index | `0`, or the sample ordinal for `telemetry_interval_factor` |

and maps it through the distribution's inverse CDF. A value therefore depends only on
the seed and these keys: drawing cases in another order, drawing only some of them,
or drawing other variables first gives the same values. Two variables of one case use
different mechanisms, so they are independent. No process-global random state is
used; `distributions.py` never draws, it only transforms a draw.

The `population` stream of #771 is untouched: no existing draw, identity,
`config_sha256` or fixture changes.

## 3. Families, bounds and extreme values

| Family | Parameters | Support |
|---|---|---|
| `fixed` | `value` | `{value}`; only in the deterministic scenario |
| `uniform` | `low`, `high` | `[low, high)` |
| `triangular` | `low`, `mode`, `high` | `[low, high]` |
| `truncated_normal` | `mu`, `sd` of the untruncated normal; `low`, `high` | `[low, high]` |
| `truncated_lognormal` | `median`, `sigma` (log scale) of the untruncated log-normal; `low > 0`, `high` | `[low, high]` |

Every bound is part of the declaration. Normal and log-normal families are
**truncated**: the inverse CDF runs on `[F(low), F(high)]`, so a value never leaves
its bounds and no mass piles up on a bound (values are not clipped). A truncation must
keep at least 1 % of the untruncated distribution (`MIN_MASS`), so a bound cuts a
tail and never redefines the distribution. Every quantity is strictly positive.
Parameters are validated when a distribution is built: not finite, `low >= high`, a
mode outside the bounds, `sd <= 0` or a non-positive log-normal bound raise
`DistributionError`. A model whose keys do not cover every vehicle class, currency or
fuel type it is keyed by raises `QuantityError`.

## 4. Variables

`QUANTITY_MODEL_VERSION = 1`. Parameters are `(median, sigma, low, high)` for
`truncated_lognormal`, `(mu, sd, low, high)` for `truncated_normal`,
`(low, mode, high)` for `triangular` and `(low, high)` for `uniform`.

| Variable | Stream | Unit | Keyed by | Family | Parameters |
|---|---|---|---|---|---|
| `trip_distance` | `trip` | km | vehicle class | `truncated_lognormal` | car (25, 0.8, 1, 600); light_van (40, 0.7, 1, 800); light_truck (80, 0.7, 2, 1000); heavy_truck (250, 0.6, 5, 1500) |
| `trip_speed` | `trip` | km/h | vehicle class | `truncated_normal` | car (45, 12, 10, 110); light_van (42, 10, 10, 100); light_truck (50, 10, 10, 90); heavy_truck (60, 10, 15, 90) |
| `refuel_fill_fraction` | `fuel` | fraction of tank capacity | none | `triangular` | (0.15, 0.75, 1.0) |
| `fuel_unit_price` | `fuel` | currency unit per litre | currency and fuel type | `uniform` | BRL: gasoline (5.5, 6.8), ethanol (3.6, 4.8), diesel (5.6, 6.6), flex (3.6, 6.8); USD: gasoline (0.85, 1.2), ethanol (0.7, 1.0), diesel (0.95, 1.3), flex (0.7, 1.2); EUR: gasoline (1.6, 2.0), ethanol (0.9, 1.3), diesel (1.5, 1.9), flex (0.9, 2.0) |
| `fuel_recording_delay` | `fuel` | min | none | `truncated_lognormal` | (2, 1.2, 0.05, 2880) |
| `toll_base_tariff` | `toll` | currency unit | currency | `triangular` | BRL (3, 8, 25); USD (1, 3, 12); EUR (1.5, 4, 15) |
| `toll_posting_delay` | `toll` | h | none | `truncated_lognormal` | (6, 1.0, 0.1, 720) |
| `maintenance_duration` | `maintenance` | h | vehicle class | `truncated_lognormal` | car (4, 0.9, 0.5, 240); light_van (5, 0.9, 0.5, 240); light_truck (8, 1.0, 1, 336); heavy_truck (12, 1.0, 1, 504) |
| `telemetry_interval_factor` | `telemetry` | fraction of sample_interval | none | `truncated_normal` | (1.0, 0.02, 0.9, 1.1) |

Separation: distance, speed and maintenance depend on the vehicle class; prices and
tolls on the tenant's currency (the tenant attribute of #771) and, for fuel, on the
vehicle's fuel type. No parameter depends on the tenant otherwise: nothing in the
specification justifies one tenant driving longer trips than another. `flex` is the
vehicle's fuel type, not a product; its price range spans ethanol to gasoline, and
which product a flex vehicle buys is #767's decision.

## 5. Operational values

`quantities.py` turns draws into the values records carry. Each function takes the
case identity and an optional model (default `DEFAULT_MODEL`).

| Function | Result | Rule |
|---|---|---|
| `trip_quantities(source, trip_id, vehicle_class)` | `distance_km` (0.1 km), `average_speed_kmh` (0.1 km/h), `duration` (whole seconds, at least 1 s) | `duration = distance / speed`: drawn distance and speed, derived duration, so the three always agree |
| `fuel_purchase(source, transaction_id, vehicle_class, fuel_type, currency)` | `volume_l` (0.01 L), `unit_price` (0.001), `amount` (0.01), `recording_delay` (whole seconds) | `volume = fill fraction * tank capacity` of the class (`vocabulary.VEHICLE_CLASSES`), at most the capacity (FLEET-P1); `amount = round(volume * unit_price, 2)`; the delay keeps `recorded_at >= occurred_at` (FLEET-T4) |
| `toll_charge(source, transaction_id, vehicle_class, currency)` | `amount` (0.01), `posting_delay` (whole seconds) | `amount = base tariff * class multiplier` (car 1, light_van 2, light_truck 2, heavy_truck 4); the delay keeps `posted_at >= occurred_at` |
| `maintenance_duration(source, work_order_id, vehicle_class)` | `timedelta` (whole seconds) | time out of service for one work order |
| `telemetry_interval(source, vehicle_id, sample_ordinal, sample_interval)` | `timedelta` (whole microseconds, at least 1 µs) | `sample_interval * factor`; always positive, so `observed_at` strictly increases (FLEET-T5). Keyed by vehicle and ordinal, so every channel of a vehicle samples at the same instants |

Amounts are floats rounded to cents in the tenant's currency; a currency never
converts. Values computed with floating point rely on IEEE-754 arithmetic and the
platform's `math` library; the rounding above makes a cross-platform difference
practically impossible, but it is not excluded as it is for the integer arithmetic of
the population plan.

## 6. Scenarios and versioning

- `DEFAULT_MODEL` has `scenario = "synthetic"`.
- `DEFAULT_MODEL.deterministic()` replaces every distribution with `fixed` at the
  median of the declared (truncated) distribution, `scenario = "deterministic"`. It
  is for tests that need explicit, hand-checkable values; its draws ignore the seed.
- `with_distribution(name, key, distribution, scenario)` replaces one distribution
  under a new scenario name (used by the mutation tests).
- `QuantityModel.fingerprint()` is the SHA-256 of the canonical JSON
  (`sose.export.encode_row`) of `describe()`: version, scenario, and every
  variable's stream, unit, key, provenance, family and parameters. The fingerprint of
  `DEFAULT_MODEL` v1 is
  `fdc5f1f6f388e797bd28902e704f4599101615ce7dd3fa6082415455a3c7c4c3`, pinned by the
  tests. Changing a parameter, family, unit or mechanism changes generated data:
  bump `QUANTITY_MODEL_VERSION`, update this document and the pinned fingerprint
  together, and, once the quantities are wired into the generator, bump the
  `generator_version` of the dataset contract.

The scenario is not a configuration field. The configuration (`dataset.md`,
section 2) and every `config_sha256` are unchanged. If a later issue lets a dataset
choose a scenario, it adds an optional configuration field omitted at its default
(dataset contract, section 6).

## 7. Tests

- **Declared distribution:** for every variable and key, 2000 draws on each of three
  seeds lie within the bounds, pass a Kolmogorov-Smirnov test against the declared
  CDF at alpha = 1e-6, and have a mean within 5 standard errors of the declared
  (truncated) mean. The seeds are fixed, so the tests are deterministic; the bounds
  are wide enough that a correct generator passes for practically any seed.
- **Mutations:** draws from a model with a wrong parameter (median or `mu` shifted,
  spread widened, mode or bound moved), a swapped family (`uniform` instead of the
  declared one), or the parameters of another vehicle class are rejected by the same
  tests.
- **Reproducibility and isolation:** order, subsets and other draws do not change a
  value; seed, case, mechanism and draw index do. Process-global `random` is patched
  to fail during the draws.
- **Documentation and version:** every variable has a unit, stream, provenance and
  complete keys, and a row in section 4 with its unit, stream and family; the
  fingerprint is pinned.
