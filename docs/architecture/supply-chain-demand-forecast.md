# Supply Chain demand forecast (Warehouse Fulfillment workload)

- **Status:** implemented (opt-in)
- **Issues:** #755 (this adapter), umbrella #706, contract #754
- **Contract:** [`forecast-contract.md`](forecast-contract.md), [ADR-0016](decisions/adr-0016-forecast-contract.md), used unchanged
- **Workload mode:** ADR-0012, TRD-0007 (#697–#699)
- **Code:** `src/sose/workload/forecast.py`, `src/sose/workload/forecast_target.py`,
  `src/sose/workload/spec.py` (`WorkloadForecast`),
  `src/sose/examples/warehouse_fulfillment/workload.py` (forecast targets)
- **Tests:** `tests/integration/sose/workload/test_warehouse_fulfillment_forecast.py`,
  `tests/unit/sose/workload/test_workload_forecast.py`

This adapter makes `supply_chain.forecast_accuracy` and
`supply_chain.forecast_bias` derivable from simulation output. A planning step
issues forecasts of customer demand from the order history it has observed, and
they are compared with the demand observed afterwards. The forecasts and errors
are **simulated output**. They are never EMPIRICAL evidence.

## 1. Domain audit and selection

The catalog's "Supply Chain" department is not one SOSE domain. The candidates
were checked for a demand series with timestamps: many observations over
logical time, each with a time and a quantity.

| Domain | Demand observations | Decision |
|---|---|---|
| `p2p` | One purchase order per run, with a configured `quantity`. Purchase orders are replenishment decisions, not final demand. | **Excluded.** No series; a forecast would predict a configured value. |
| `logistics` | One shipment per run, with a configured route and service level. | **Excluded.** No series; shipments follow orders and are not demand. |
| `order_to_cash` | One sales order per canonical run; no workload mode. | **Excluded.** No series. |
| `warehouse_management` | Configured inbound and stock records; no workload mode. | **Excluded.** No series. |
| `manufacturing` (workload) | Production orders: an internal plan of what to make, not customer demand. | **Excluded.** Forecasting it would forecast the plan. |
| `mro` (workload) | Work orders, plus `part_demand` raised only on shortages. Part demand is dependent demand, censored by stock on hand. | **Excluded.** Not final demand. |
| `warehouse_fulfillment` (workload) | Customer orders, each with an authoritative `arrived_at` and requested `units`, from a seeded arrival process. | **Selected.** |

Warehouse Fulfillment is selected because its workload orders are the customer
demand of the domain. Each order arrives at a stored logical time and requests
a quantity. Stock, capacity, confirmation and cancellation do not change either
value. Shipped units are **not** used as demand: stock-outs and cancellations
censor them.

Canonical (non-workload) Warehouse Fulfillment has a single configured order
and no series. Forecasting needs workload mode.

## 2. Demand series

Two targets are declared by the domain (`WorkloadSupport.forecast_targets`):

| Target | Unit | Bucket value |
|---|---|---|
| `warehouse_fulfillment.orders_requested` | orders | number of workload orders whose `arrived_at` is in the bucket |
| `warehouse_fulfillment.units_requested` | units | sum of requested `units` of those orders (the canonical `requested_quantity` when `units` is not drawn) |

Bucket `k` is `[start_at + k·period, start_at + (k+1)·period)`: the policy grid
of contract §2, with `origin = start_at`. A bucket with no arrival is observed
as `0`, because the arrival process was running. The series has
`horizon.until // period` full buckets. Arrivals after it are not part of the
series.

Forecasts and actuals are built by the same function from the same cases.
They therefore share unit, key (owner, target) and bucket.

## 3. Opt-in configuration

Forecasting is enabled only by a `forecast` block in the workload spec. A spec
without one serializes exactly as before. Canonical mode never reads it. Domains
that declare no forecast target refuse the block.

```toml
[domain.workload]
arrival = { kind = "poisson", rate = 4.0 }
horizon = { until = "PT30H" }

[domain.workload.forecast]
period = "PT1H"
min_pairs = 10          # minimum eligible pairs of the bias claim, fixed before the run

[[domain.workload.forecast.policies]]
name = "ma4-orders"
target = "warehouse_fulfillment.orders_requested"
method = "moving_average"
params = { window = 4 }
horizon = 1
```

Rules checked when the spec is validated:

- every policy is a valid contract v1 policy, and names are unique;
- `horizon.until` is required and `horizon.max_cases` is refused. A case cap
  would stop arrivals at a count, so the later buckets would record the cap
  instead of demand;
- `period ≤ horizon.until`.

The block is part of the workload and is therefore bootstrap-only (TRD-0007
FR-6): a job cannot retune it. The registry pin of ADR-0016 §5 also refuses
retuning.

## 4. Issue: no information after the cutoff

At each reconcile, the clock is at the end of the tick just committed, `T`. When
`T` is the start of bucket `k`, each policy issues the forecast of bucket
`t = k + h − 1` (cutoff `c = k`) with `issued_at = T = cutoff_at`. It uses
buckets `max(0, k − window) … k − 1` only, and stores the record with
`sose.forecast.issue` in one owner transaction, before its period starts.

- A bucket boundary that falls strictly inside a tick is an error: the period
  must be a multiple of `tick_step`.
- The series reader stops at the first case that arrives at or after the cutoff.
  It also refuses a case whose arrival is not yet dispatched (`pending`). The
  driver creates cases ahead of their arrival time, so such a case is the future.
- The first targets whose window is not yet filled are recorded as
  `insufficient_data` (contract §3). The target with cutoff `0` is never issued,
  because no reconcile happens at `start_at`.
- Retrying a reconcile re-issues identical records, which is a no-op. Restarted
  and uninterrupted runs produce byte-identical records.

## 5. Evaluation

`sose.workload.forecast.evaluate(persistence, owner_id=…, run=…, config=…, as_of=…)`
returns, per declared policy:

- the contract's `ErrorSummary` over buckets that ended by `as_of`: one owner and
  one pinned policy, `bias`, `mae`, `rmse`, `wape`, `accuracy = 1 − wape`, `mape`,
  with ineligibility reasons unchanged. A bucket's actual is observed at
  `period_end`;
- `bias`: the contract's MECHANISTIC claim. A Poisson demand model is declared
  only for `orders_requested` under Poisson arrivals, with
  `rate_per_period = rate · period / per`. For units, and for deterministic or
  scheduled arrivals, the claim is ineligible ("no declared demand model");
- `accuracy`: always ineligible (contract §7);
- `missing`: observed buckets that should have a forecast but have no durable
  record;
- `volume_sufficient`: `n ≥ min_pairs`. The adapter reports it next to every
  metric. The contract still computes accuracy for smaller `n`, so readers must
  check it.

## 6. Not derivable here

- Demand forecasts of canonical Warehouse Fulfillment, P2P, Logistics, O2C,
  Warehouse Management, and of Manufacturing and MRO workloads (section 1).
  MRO maintenance requests are an Operations series instead
  ([`operations-demand-forecast.md`](operations-demand-forecast.md), #756).
- A MECHANISTIC bias claim for `units_requested`: per-bucket units are a
  compound Poisson sum. Contract v1 declares only a Poisson count model.
- Any expectation of accuracy, WAPE, MAPE, MAE or RMSE.
- Forecast records in the canonical export v1: `sose.forecast` entities are
  bookkeeping. A forecast dataset is a later export minor.
