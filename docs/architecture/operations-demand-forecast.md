# Operations demand forecast (MRO workload)

- **Status:** implemented (opt-in)
- **Issues:** #756 (this adapter), umbrella #706, contract #754, sibling #755
- **Contract:** [`forecast-contract.md`](forecast-contract.md), [ADR-0016](decisions/adr-0016-forecast-contract.md), used unchanged
- **Reused adapter:** [`supply-chain-demand-forecast.md`](supply-chain-demand-forecast.md) (#755): the
  workload `forecast` block, the issue grid, the series reader and `evaluate`
- **Workload mode:** ADR-0012, TRD-0007 (#697–#699)
- **Code:** `src/sose/examples/mro/workload_forecast.py` (targets),
  `src/sose/workload/forecast_baseline.py` (declared baseline),
  `src/sose/workload/spec.py` (`ForecastPolicySpec.baseline`),
  `src/sose/workload/forecast.py` (`PolicyEvaluation.versus_baseline`)
- **Tests:** `tests/integration/sose/workload/test_mro_forecast.py`,
  `tests/unit/sose/workload/test_forecast_baseline.py`

This adapter makes `operations.forecast_accuracy` derivable from simulation
output for one operational domain, MRO, in workload mode. A planning step issues
forecasts of maintenance demand from the requests it has already observed. They
are compared with the requests observed afterwards and with a naive baseline
declared before the run. The forecasts, errors and comparisons are **simulated
output**. They are never EMPIRICAL evidence.

## 1. Admissibility audit

The issue names three candidates. A candidate is admissible only if its demand
series is generated independently of the forecast and of the process outcome,
and is observable at a stored logical time.

| Domain | Candidate series | Decision |
|---|---|---|
| `warehouse_fulfillment` (workload) | Customer orders from a seeded arrival process. | **Admissible, already used** as the Supply Chain adapter (#755). Reusing it would duplicate #755 and would not be an Operations series. |
| `manufacturing` (workload) | Production orders from a seeded arrival process. | **Excluded.** A production order is the output of production planning: what the plant decided to make. Forecasting it forecasts a plan, which is circular for a planning step. Finished goods and machine hours are throughput, censored by capacity, breakdowns, quality holds and raw material. |
| `mro` (workload) | Work orders (maintenance requests) from a seeded arrival process, each with a drawn `repair_minutes`. | **Selected.** |

Why MRO's work requests are independent demand:

- **Source.** Each workload work order is created by the ADR-0012 driver from
  the seeded arrival process (`[domain.workload].arrival`). Its `arrived_at` is
  stored when it is created. Its `repair_minutes` comes from the seeded attribute
  stream. No MRO state is an input to either.
- **Not changed by the operation.** Planning (release or cancel), spare-part
  stock and shortages, technician and bay capacity, preemption of `ROUTINE` work
  by `AOG` work, and closure never write `arrived_at` or `repair_minutes`. The test
  `test_the_series_does_not_depend_on_capacity_stock_or_planning_decisions` runs
  a starved, cancel-heavy operation and gets the identical series.
- **Not changed by the forecast.** Forecast records are bookkeeping entities.
  `test_forecasting_does_not_change_the_operation` shows every work order has the
  same state and attributes with and without the `forecast` block.
- **Not a copy of configuration.** The forecast is computed from the observed
  bucket values, never from the configured arrival rate
  (`test_the_forecast_is_not_a_copy_of_the_configured_rate`). The rate is used
  only by the MECHANISTIC bias claim, as the contract requires.

Not demand, and not used:

- closed or completed work orders, and technician minutes actually worked: they
  are throughput, censored by capacity and cancellation;
- `part_demand` records: dependent demand, raised only when stock is short.

Caveat. In real MRO, some routine work is scheduled from maintenance programmes,
so it is partly a plan. In SOSE every workload work order, `AOG` or `ROUTINE`,
comes from the same exogenous arrival process, so the distinction does not make
the series circular here. Canonical (non-workload) MRO has a single configured
work order and no series.

## 2. Demand series

| Target | Unit | Bucket value |
|---|---|---|
| `mro.work_orders_requested` | `work_orders` | number of workload work orders whose `arrived_at` is in the bucket |
| `mro.repair_minutes_requested` | `technician_minutes` | sum of requested `repair_minutes` of those work orders (120 when the attribute is not drawn) |

- **Source:** the `mro_workload_work_order` entities, read by the #755 reader
  `sose.workload.forecast.demand_series`.
- **Bucket and cutoff:** bucket `k` is `[start_at + k·period, start_at + (k+1)·period)`.
  The forecast of bucket `t` with horizon `h` has cutoff `c = t − h + 1`. It is
  issued at `start_at + c·period` from buckets before `c` only.
- **Horizon:** the series has `horizon.until // period` full buckets. `period`
  must be a multiple of `tick_step`.
- **Actuals:** the same reader, observed at the end of each bucket. Forecasts and
  actuals therefore share unit, key (owner, target) and bucket.
- An empty bucket is observed as `0`: the arrival process was running. It is
  not missing data.

## 3. Configuration

Opt-in, through the #755 `forecast` block. A policy may name a **baseline**:
another declared policy of the same target and horizon. A spec without
`baseline` serializes exactly as before, so #755 provenance hashes are
unchanged.

```toml
[domain.workload]
arrival = { kind = "poisson", rate = 3.0 }
horizon = { until = "PT48H" }
attributes.repair_minutes = { kind = "uniform", low = 60, high = 240 }

[domain.workload.forecast]
period = "PT2H"

[[domain.workload.forecast.policies]]
name = "naive-orders"
target = "mro.work_orders_requested"
method = "naive"

[[domain.workload.forecast.policies]]
name = "ma4-orders"
target = "mro.work_orders_requested"
method = "moving_average"
params = { window = 4 }
baseline = "naive-orders"
```

Policies and baselines are part of the bootstrap-only workload, so neither can
be changed after errors are seen. A baseline must be declared, must differ from
the policy, and must share its target and horizon.

## 4. Evaluation

`evaluate` (#755) returns, per policy, the contract's `ErrorSummary` and claims.
When a baseline is declared it also returns `versus_baseline`, a
`BaselineComparison` over the buckets where **both** policies have an eligible
pair:

- `mae`, `baseline_mae`: mean absolute error of each on those buckets;
- `relative_mae = mae / baseline_mae`, ineligible when `baseline_mae = 0`;
- `mae_skill = 1 − relative_mae`; `beats_baseline` is `relative_mae < 1`.

The comparison has no derived expectation and is not a ground-truth claim.
Claims are those of the contract: the bias of `work_orders_requested` under
Poisson arrivals is MECHANISTIC (rate × period per bucket). The bias of
`repair_minutes_requested` (a compound Poisson sum) is ineligible. Accuracy is
always ineligible.

Published outcomes, pinned by the tests (configuration of section 3, with
`technician_capacity = 6`, `maintenance_bay_capacity = 4`, `quantity = 100`):

| Case | `relative_mae` of `ma4-orders` vs `naive-orders` | Beats baseline |
|---|---|---|
| seed 1 (Poisson) | 0.811 | yes |
| seed 3 (Poisson) | 0.743 | yes |
| seed 8 (Poisson) | 1.212 | **no** |
| stable series (3 per bucket) | ineligible: baseline MAE is zero | n/a |
| trend (1, 2, …, 10) | 2.5 | **no**: the moving average lags |
| shock (one spike) | 1.0 | **no**: a tie |
| alternating noise (2, 4, …) | 0.5 | yes |

The moving average is not uniformly better than naive. On a stationary Poisson
stream it usually wins, but seed 8 shows that one run can lose.

## 5. Temporal isolation

- The reader stops at the first work order that arrives at or after the cutoff.
  It refuses a work order that is still `pending`: the driver creates cases ahead
  of their arrival, so such a case is the future.
- The contract refuses a history bucket at or after the cutoff
  (`ForecastLeakageError`).
- `test_forecasts_do_not_see_demand_after_their_cutoff` runs two schedules that
  agree before hour 12 and differ after it. All forecasts with cutoff at or before
  hour 12 are identical, and later count forecasts differ.
- `test_an_adapter_that_reads_the_forecast_bucket_is_refused` mutates the reader
  to read one bucket further and expects the refusal.
- Online, a later work order does not yet exist when a forecast is issued. The
  cutoff filter is therefore tested where all data exists: after the run.
  `test_a_series_read_at_a_past_cutoff_ignores_every_later_arrival` checks every
  cutoff against an independent count, and
  `test_evaluation_as_of_a_past_time_equals_the_run_stopped_there` checks that
  actuals of buckets not yet ended stay hidden. A mutation that lets the reader
  look one bucket past the cutoff fails both tests.

## 6. Reproduction

Same seed and configuration reproduce byte-identical records. A run restarted at
every trigger reproduces them on SQLite and on PostgreSQL. A retried reconcile
is a no-op (#755 registry).

## 7. Not derivable here

- Forecasts of canonical MRO, of Manufacturing production orders and of
  `part_demand` (section 1).
- A MECHANISTIC bias claim for `repair_minutes_requested`, and any expectation of
  accuracy, WAPE, MAPE, MAE, RMSE or the baseline ratio.
- Forecast records in the canonical export v1 (bookkeeping entities, as in #755).
