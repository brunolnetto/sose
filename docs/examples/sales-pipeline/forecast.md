# Pipeline forecast of the won amount (Sales Pipeline workload mode)

- **Status:** implemented (opt-in, workload mode only)
- **Issues:** #757 (this adapter), umbrella #706, demand contract #754, domain #732
- **Contracts:** domain-local pipeline forecast contract `sales_pipeline.forecast` v1
  (this document); the demand contract ([`forecast-contract.md`](../../architecture/forecast-contract.md),
  [ADR-0016](../../architecture/decisions/adr-0016-forecast-contract.md)) unchanged, for the baseline
- **Code:** `src/sose/examples/sales_pipeline/forecast_contract.py` (contract),
  `forecast_config.py` (configuration block), `forecast.py` (cutoff view, issue, evaluation),
  `workload.py` (the call at the end of each workload reconcile)
- **Tests:** `tests/unit/sose/examples/sales_pipeline/test_sales_forecast.py`,
  `tests/integration/sose/workload/test_sales_pipeline_forecast.py`

A planning step forecasts the amount the pipeline will win in each period, from the
pipeline as it stood at the period's cutoff. After the period, the forecast is compared
with the deals actually won in it and with a declared baseline. Forecasts, errors and
comparisons are **simulated output**. They are never EMPIRICAL evidence.

## 1. Why a separate contract

ADR-0016 defines demand forecasts (a time series forecast from its own past) and
refuses `kind: pipeline`. A pipeline forecast is another quantity: the expected won
amount of a set of open opportunities, `F = Σ p(stage) · amount`. Its inputs are a
snapshot of open deals and win probabilities, not past buckets. It therefore has its
own record (`sose.sales_pipeline_forecast`, pinned by `sose.sales_pipeline_forecast_policy`)
and its own identity space (`deterministic_id("sales_pipeline.forecast", owner, policy, 1,
target_index)`). It reuses the demand contract where the meaning is the same:

| Reused unchanged from ADR-0016 | Pipeline-specific |
|---|---|
| grid, cutoff and horizon: `c = t − h + 1`, `cutoff_at = start(c)`, `cutoff_at ≤ issued_at ≤ period_start` | inputs: a snapshot of open deals and per-stage win rates |
| provenance rules, `data_origin: simulated`, no wall-clock field | methods: `historical_win_rate`, `stage_weighted` |
| durable registry: immutable records, policy pin (`store_immutable`, `pin_policy`) | probability source recorded with each forecast |
| status `issued` / `insufficient_data`; error rules (`summarize`) | period assignment by expected close date |

A demand metric never reads a pipeline record and a pipeline metric never reads a
demand record: they are different entity types. The baseline (section 5) is a demand
record, on purpose: it forecasts the won-amount series from its own past.

## 2. Population, value and unit

| Term | Definition |
|---|---|
| Deal | a `sales_workload_deal` of the job (workload mode only) |
| Eligible deal | open (`qualification`, `proposal` or `negotiation`) strictly before the cutoff, with a positive `amount_minor`, and assigned to the target bucket |
| Amount | the deal's `amount_minor`, drawn at arrival and never revised in workload mode |
| Assigned bucket | the bucket of `expected_close_at` (set at conversion); an overdue deal (expected before the cutoff bucket) is assigned to the cutoff bucket |
| Actual `A_t` | sum of `amount_minor` of the deals whose `win` transition falls in bucket `t` |
| Unit | minor units of the configured currency (one currency per pipeline) |

Forecast and actual are both opportunity amounts. They are not bookings: the signed
contract value applies the discount, which is unknown before negotiation. A quota is
never an actual. Disqualified leads, deals not yet converted, and closed deals are not
in the snapshot. The snapshot is keyed by deal id, so a deal is counted at most once.

## 3. Cutoff: nothing at or after it

At each workload reconcile the clock is at the end of the tick just committed, `T`.
When `T` is the start of bucket `k`, every policy issues the forecast of bucket
`t = k + h − 1` with `issued_at = T = cutoff_at`, and the baseline issues its forecast of
the same bucket, in one owner transaction. The period must be a multiple of
`tick_step` (validated with the configuration).

The forecast reads the store through one function, `known_before(deals, cutoff_at)`:
it keeps only transitions **strictly before** `cutoff_at`, and a deal converted at or
after it has no opportunity yet. The open snapshot is `history.open_pipeline` over
those facts. A deal won exactly at `T` is therefore still open in the forecast of
bucket `k`, and its win counts in bucket `k`'s actual. The win rates and the baseline's
history use the same view. Stage changes, wins and losses after the cutoff are never
read.

The record keeps its snapshot and win-rate counts, and its value recomputes from them
on read. The integration test rebuilds every record from the final store cut at its
cutoff and finds it identical to the record issued online, when the later facts did
not exist yet.

## 4. Methods

Each method and its parameters are declared before the run. The configuration block
is bootstrap-only, and the registry pin refuses a retuned policy under the same name.

| Method | Parameters | `p(stage)` | Evidence |
|---|---|---|---|
| `historical_win_rate` | `{"min_closed": n}` | won / closed among the deals that were in the stage and closed before the cutoff | `inferable` |
| `stage_weighted` | one value in `[0, 1]` per open stage | the declared value | **assumption-based proxy** |

- `historical_win_rate` with fewer than `n` closed deals for any stage is recorded as
  `insufficient_data`; nothing is imputed. Its calibration sample (deals closed before
  the cutoff) and its evaluation sample (deals won after it) are disjoint.
- `stage_weighted` probabilities are assumptions. SOSE never derives them from the
  workload's decision weights: that would forecast the model with its own parameters.
  Its errors are reported, labelled `assumption_proxy`, and it can never be the
  policy behind `sales.forecast_accuracy`.
- A probability is not an outcome: a record never says which deal will win.

## 5. Baseline and comparison (pre-declared)

The baseline is a contract v1 demand forecast of the won-amount series (`naive` by
default, or `moving_average` / `exponential_smoothing`), from buckets that ended before
the cutoff, issued with `sose.forecast.issue` unchanged.

A policy is compared with the baseline by MAE over the buckets where both have an
eligible forecast/actual pair (so also by WAPE, on the same buckets): lower is
`better`, higher is `worse`, equal is `tie`, no common bucket is `not_comparable`. A
`worse` result is published, never dropped.

## 6. Configuration

```toml
[domain.parameters]
delays = { expected_cycle = "P14D" }

[domain.parameters.forecast]
period = "P7D"
buckets = 10          # buckets [start_at + k*period, start_at + (k+1)*period), k < buckets
horizon = 1
metric_policy = "hwr" # the historical_win_rate policy behind sales.forecast_accuracy
baseline = { name = "naive", method = "naive" }

[[domain.parameters.forecast.policies]]
name = "hwr"
method = "historical_win_rate"
params = { min_closed = 3 }

[[domain.parameters.forecast.policies]]
name = "sw"
method = "stage_weighted"
params = { qualification = 0.2, proposal = 0.4, negotiation = 0.6 }
```

Without the block the configuration serializes exactly as before. Canonical runs never
read it and record no forecast.

## 7. Evaluation and `sales.forecast_accuracy`

`forecast.evaluate(persistence, owner_id=…, run=…, config=…, as_of=…)` returns, per
policy and for the baseline, the contract's `ErrorSummary` (`bias`, `mae`, `rmse`,
`wape`, `accuracy = 1 − wape`, `mape`, with ineligibility reasons) over the buckets that
ended by `as_of`, the buckets missing a record, the evidence label, and the comparison
with the baseline.

`sales.forecast_accuracy` is `1 − WAPE` of `metric_policy` over the buckets inside the
window: `metrics.measure(facts, "sales.forecast_accuracy", window,
Inputs(forecast=evaluation))`. Without an evaluation, or without an eligible pair, it is
`undefined`, never zero.

## 8. Published results (negative included)

Integration configuration above, Poisson arrivals of 6 deals per day for 49 days, rep
capacity 8, 72 daily ticks, ten weekly buckets. Accuracy is over each policy's own
eligible buckets (`hwr` has two fewer: too few closed deals early on); the comparison
uses the common buckets. Amounts in millions of minor units.

| Seed | `hwr` accuracy | `sw` accuracy (proxy) | naive accuracy | `hwr` MAE vs naive (7 buckets) | `hwr` | `sw` |
|---|---|---|---|---|---|---|
| 1 | 0.272 | 0.442 | 0.705 | 7.71 vs 2.07 | **worse** | **worse** |
| 2 | 0.474 | 0.467 | 0.120 | 5.03 vs 7.82 | better | better |
| 3 | 0.331 | 0.413 | 0.324 | 5.36 vs 4.89 | **worse** | better |
| 42 | 0.351 | 0.354 | 0.262 | 7.62 vs 8.06 | better | better |

Seeds 1–3 are pinned by `test_the_seed_matrix_publishes_worse_and_better_than_baseline`.
The historical win-rate forecast does not reliably beat a naive forecast here, and
every pipeline forecast under-forecasts (bias between −4.4 and −7.7 million per bucket
in these runs). Two causes are plausible and not measured here: early closures are
disproportionately losses (losses can happen at earlier stages), which biases early win
rates down; and the expected close date is a configured cycle, not the realized one.
These are properties of this synthetic configuration, not of real sales pipelines.

## 9. Not derivable or not claimed

- No MECHANISTIC expectation of the error or accuracy is declared: the claim of
  ADR-0016 §7 is for Poisson demand counts, not for pipeline expectations.
- No forecast in canonical mode (six configured cases, no population).
- Bookings (discounted contract value) are not forecast.
- Forecast records are bookkeeping (`sose.`-prefixed) and are not in the canonical
  export v1.
