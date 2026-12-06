# Forecast contract v1

- **Status:** Accepted (with [ADR-0016](decisions/adr-0016-forecast-contract.md))
- **Date:** 2026-12-06
- **Issues:** #754 (this contract), umbrella #706; adapters #755, #756, #757
- **Code:** `src/sose/forecast/`
- **Fixtures:** [`examples/forecast/v1/`](examples/forecast/v1/)

This document is normative for the forecast contract. A forecast is a number
that a planning policy issues **before** a period, from the history observed up
to a cutoff, and that is compared with the period's actual **after** it ends.
The contract fixes what a forecast is, how it is computed, how it is stored and
how its error is judged, so that the domain adapters (#755–#757) share one
definition and none of them can leak the future into a forecast or retune it
after seeing its error.

## 1. Scope and the two kinds of forecast

| Kind | Quantity | v1 |
|---|---|---|
| `demand` | the count or volume of a time series in a future period (orders, work orders, tickets) | defined here |
| `pipeline` | expected value of open opportunities (stage probability × amount), summed at a date | reserved; refused by v1 |

A pipeline forecast is not a time-series forecast of the same quantity. It is
an expectation over a set of open cases whose outcome is not yet known, and its
error semantics (win/loss resolution, slippage) differ. Contract v1 refuses
`kind: pipeline`; the sales pipeline adapter (#757, after domain #732) defines
it in a later major or a separate contract. #757 chose a separate, domain-local
contract (`sales_pipeline.forecast`,
[`forecast.md`](../examples/sales-pipeline/forecast.md)) that reuses this one's
grid, registry and error rules. A demand metric never reads a pipeline record
and vice versa.

## 2. Time grid, cutoff and horizon

A policy declares a regular grid: `origin` (timezone-aware ISO-8601) and
`period_us` (integer microseconds, ≥ 1). Bucket `k` is the half-open interval
`[origin + k·period, origin + (k+1)·period)`.

A forecast targets one bucket `target_index` with `horizon` `h ≥ 1` periods
ahead. Its cutoff bucket is `c = target_index − h + 1`:

- only buckets `0 … c−1` may inform it; `cutoff_at = start(c)`;
- `period_start = start(target_index)`, `period_end = start(target_index + 1)`;
- it is issued at a logical time `issued_at` with
  `cutoff_at ≤ issued_at ≤ period_start`. With `h = 1`, `issued_at = period_start`.

Any observation at or after bucket `c` given to a method is **leakage** and is an
error (`ForecastLeakageError`), never silently dropped.

## 3. Methods

Every v1 method is a fixed linear combination of the last `n` observed buckets
before the cutoff, `y_{c−n} … y_{c−1}`, with weights that depend only on the
policy and sum to 1:

| `method` | `params` (exactly) | `n` | weights, oldest first |
|---|---|---|---|
| `naive` | `{}` | 1 | `1` |
| `moving_average` | `{"window": n}`, `n ≥ 1` | `n` | `1/n` each |
| `exponential_smoothing` | `{"alpha": a, "window": n}`, `0 < a ≤ 1`, `n ≥ 1` | `n` | `w_0 = (1−a)^{n−1}`, `w_j = a(1−a)^{n−1−j}` for `j ≥ 1` |

Exponential smoothing is simple (level-only) smoothing initialized with the
first value of its window: `l = y_{c−n}`, then `l = a·y + (1−a)·l` for each later
bucket in the window; the forecast is the final `l`, for every horizon. The
fixed window keeps the forecast a pure function of the history: there is no
state carried between forecasts, so a restart recomputes it exactly.

The value is `math.fsum(w_j · y_j)` in index order (IEEE-754 doubles).

**Insufficient data.** If the window starts before bucket 0, or any bucket in it
has no observation, the forecast has no value. It is still recorded, with
`status: insufficient_data` and the reason. Nothing is imputed and the window
is never shrunk. A zero observation is an observation, not a missing one.

## 4. Policy and record

A **policy** is declared before the run and never retuned:

| Field | Meaning |
|---|---|
| `name` | stable name, `[a-z0-9][a-z0-9_.:-]*`; scope of the pin (section 5) |
| `target` | the forecast quantity, e.g. `supply_chain.demand.sku_a` |
| `kind` | `demand` (section 1) |
| `method`, `params` | section 3 |
| `horizon` | periods ahead, ≥ 1 |
| `origin`, `period_us` | the grid (section 2) |
| `history_source` | which dataset or event stream the series is built from, and how |
| `contract_version` | `1.0` |

`policy_sha256` is SHA-256 of the policy's canonical JSON (sorted keys, compact
separators, UTF-8).

A **record** is one forecast:

| Field | Role (ADR-0013 vocabulary) | Meaning |
|---|---|---|
| `contract`, `contract_version` | identity | `sose.forecast`, `1.0` |
| `forecast_id` | identity | `deterministic_id("sose.forecast", owner_id, policy.name, 1, target_index)` |
| `owner_id` | identity | the job owner that issued it |
| `target_index` | identity | target bucket |
| `policy`, `policy_sha256` | authoritative | the full policy and its hash |
| `cutoff_at`, `period_start`, `period_end` | derived | from the grid (section 2) |
| `issued_at` | authoritative | logical time of issue (never wall-clock) |
| `inputs` | authoritative | the exact `[index, value]` pairs used, oldest first; empty when insufficient |
| `status` | authoritative | `issued` or `insufficient_data` |
| `value` | derived | section 3; `null` when insufficient |
| `reason` | derived | why the data was insufficient; `null` when issued |
| `provenance` | authoritative | `config_sha256` (required), `workload_sha256` (SHA-256 or null), `seed` (integer or null) |
| `data_origin` | authoritative | always `simulated`: a SOSE forecast is never EMPIRICAL |

A record validates on construction and on read: identities, hashes and grid
times recompute, `issued_at` is inside its window, every input is before the
cutoff, and no wall-clock field (`exported_at`, `generated_at`, `created_on`,
`wall_time`, `now`) is present. The [v1 fixtures](examples/forecast/v1/) are
published examples that recompute from `deterministic_id` and the recursion
alone.

## 5. Durable registry

Records are stored by `sose.forecast.issue(uow, …)` as `sose.forecast` entities
inside the caller's owner transaction, with `created_at = issued_at`. A tick
that issues a forecast commits it before its period starts.

- **Immutable.** Issuing the same `forecast_id` with the same content is a no-op
  (retry and restart safe). Different content (another history, another
  `issued_at`) is a `ForecastConflictError`, never an overwrite.
- **Pinned policy.** The first record of a policy stores a
  `sose.forecast_policy` pin `deterministic_id("sose.forecast.policy", owner_id,
  name, 1)` with its hash. Any later issue under that name with another hash is
  refused. Trying another method, window or horizon needs a new policy name, so
  every variant tried remains on record.
- **Not exported in v1.** `sose.`-prefixed entity types are runtime bookkeeping
  in the canonical export v1 (ADR-0013 §7). A `forecast` dataset is a later
  export minor (additive under ADR-0013 §5).

## 6. Error and aggregation

For a bucket with forecast `F_t` and actual `A_t`, `e_t = F_t − A_t` (positive
means over-forecast). An actual is admissible only once its bucket has ended
(`observed_at ≥ period_end`); an earlier one is an error.

A **population** is the records of one owner and one pinned policy (therefore one
target, method and horizon). Mixing populations is an error. Within it, a pair
is **not eligible**, and is listed with its reason, when the forecast had
insufficient data or no actual was observed. Over the `n` eligible pairs:

| Metric | Definition | Not eligible when |
|---|---|---|
| `bias` | `Σ e_t / n` | `n = 0` |
| `mae` | `Σ |e_t| / n` | `n = 0` |
| `rmse` | `sqrt(Σ e_t² / n)` | `n = 0` |
| `wape` | `Σ |e_t| / Σ |A_t|` | `n = 0` or `Σ |A_t| = 0` |
| `accuracy` | `1 − wape` (catalog `forecast_accuracy`) | as `wape` |
| `mape` | `Σ (|e_t| / |A_t|) / n` | `n = 0` or any `A_t = 0` |

Zero actuals are never dropped to make `mape` computable.

## 7. Ground truth (ADR-0003, ADR-0012 §5)

- A forecast and its errors are **simulated output**. They are never EMPIRICAL
  evidence and never calibration against real data.
- **INVARIANT:** a record recomputes from its inputs and policy; replaying the
  same seed and configuration reproduces the same records and errors; no input
  is at or after the cutoff.
- **MECHANISTIC (bias only):** when the adapter declares that bucket counts are
  independent Poisson counts with one constant rate `λ` from the configuration
  (`PoissonDemand`), every method has `E[e_t] = 0` because its weights sum to 1.
  The variance of the observed bias is exact:
  `Var(bias) = λ · Σ_j c_j²` with `c_j = (1/n) Σ_t (w_{t,j} − [j = t])`. The claim
  is `bias = 0 ± z·sqrt(Var(bias))` (default `z = 4`) with at least `min_pairs`
  (default 10) eligible pairs, both fixed before the run.
- **Not eligible:** the bias without a declared demand model, or with fewer
  pairs; `accuracy`, `wape`, `mape`, `mae` and `rmse` in every case (no derived
  expectation is declared in v1). An ineligible claim is reported as such; it is
  neither a failure nor ground truth.

## 8. Evolution

`MAJOR.MINOR`, as ADR-0013 §5: a minor may only add optional fields or methods;
anything else is a new major and a new `forecast_id` space (the major is part of
the identity). Removal follows ADR-0011.
