# ADR-0016 — Versioned forecast contract with pre-declared methods and durable records

- **Status:** Proposed
- **Date:** 2026-12-06
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none — the normative contract is [`forecast-contract.md`](../forecast-contract.md); the code is one small package
- **Related issues:** #754 (this decision), umbrella #706, adapters #755, #756, #757, plan #704
- **Supersedes:** none
- **Superseded by:** none

## Context

The metric catalog plan (`docs/architecture/metric-catalog-derivation.md`) puts
`operations.forecast_accuracy`, `sales.forecast_accuracy`,
`supply_chain.forecast_accuracy` and `supply_chain.forecast_bias` in tier 5
(exogenous): SOSE produces no forecasts. #706 makes them derivable by a
simulated planning step that issues forecasts from the history it has seen,
in three domains (#755–#757).

No forecast contract exists in the repository. Without one, each adapter would
define its own cutoff, method and storage, and the known failure modes would be
open:

- using actuals at or after the cutoff (temporal leakage);
- choosing a method, window or horizon after looking at the errors;
- non-deterministic moving windows after a restart;
- treating the expected value of a sales pipeline as a demand forecast;
- presenting a forecast computed inside a simulation as empirical evidence.

ADR-0012 provides seeded workload populations; ADR-0003 the claim taxonomy;
ADR-0013 the conventions for identities, schema versions and provenance.

## Decision

Adopt [`forecast-contract.md`](../forecast-contract.md) as forecast contract v1,
implemented by `src/sose/forecast/`. Its mandatory parts are:

1. **Two kinds.** `demand` forecasts a time series; `pipeline` (expected value of
   open opportunities) is reserved and refused by v1. Neither is read as the other.
2. **Grid and cutoff.** A policy declares a regular bucket grid. A forecast of
   bucket `t` with horizon `h` may use buckets before `c = t − h + 1` only, and is
   issued at a logical time in `[start(c), start(t)]`. An input at or after `c`
   is a leakage error.
3. **Three methods, fixed windows.** `naive`, `moving_average(window)` and
   `exponential_smoothing(alpha, window)`, each a linear combination of the last
   `window` buckets with weights that sum to 1. A window that is not fully
   observed gives an `insufficient_data` record, never an imputed value.
4. **Durable, immutable records.** A record carries identity
   (`deterministic_id` over owner, policy name, contract major and target
   bucket), the full policy and its hash, cutoff, period, horizon, logical issue
   time, the exact inputs, status, value and provenance. It is written in the
   issuing owner's transaction, so it is durable before its period starts. The
   same identity with other content is a conflict, never an overwrite.
5. **Pinned policies.** The first record of a policy pins its hash per owner; a
   retuned policy under the same name is refused.
6. **Errors and eligibility.** Errors are `F − A`; `bias`, `mae`, `rmse`,
   `wape`, `accuracy = 1 − wape` and `mape` aggregate one owner and one pinned
   policy. Zero denominators and missing actuals make a metric or pair
   ineligible, with a reason, never silently dropped.
7. **Ground truth.** Forecasts are simulated output, never EMPIRICAL. The only
   MECHANISTIC claim is zero bias under a declared Poisson demand model, with an
   exact variance from the weights. Every other expectation is reported as
   ineligible.

## Decision drivers

- Adapters #755–#757 need one contract before they are written (#706).
- No leakage and no post-hoc retuning must be enforced by code, not by review.
- Same seed and configuration must reproduce the same forecasts and errors,
  across restarts.
- Consistency with ADR-0013: logical identities, a versioned schema,
  provenance hashes and no wall-clock fields.

## Consequences

### Positive

- Forecast accuracy and bias can be derived from simulation data once an adapter
  supplies a demand series, with a declared method and a durable audit trail.
- Every record can be re-checked from its own inputs; leakage and retuning are
  refused at write time.
- Results that are not identifiable (no demand model, zero actuals, too few
  pairs) are published as ineligible instead of being hidden.

### Negative / trade-offs

- Only level-only methods with fixed windows are defined. Trend or seasonal
  methods need a minor (new method) under the evolution rule.
- A one-period horizon forces the issue time to be exactly the period start;
  adapters must align their grid with the clock step.
- Forecast records are not part of the canonical export v1; a `forecast` dataset
  is a later additive export minor.
- The bias claim's validity depends on the adapter's declared demand model.

### Constraints introduced

- Every forecast in SOSE goes through `sose.forecast.issue` (or produces an
  equivalent v1 record) and carries the fields of contract section 4.
- Adapters declare policies before the run and build histories only from
  buckets that ended before the cutoff.
- No forecast or forecast error is labelled EMPIRICAL.
- Canonical mode and v1 freezes are unchanged: nothing in the runtime calls the
  forecast package unless an adapter opts in.

## Alternatives considered

### Store a forecast number as configuration

The plan's tier 5 treats forecasts as exogenous input. Viable, and still the
route for real external forecasts (#710). Not selected for #706, because a
configured number has no history, cutoff or method, so its error says nothing
about a planning policy.

### A generic forecasting engine (ARIMA, ML models)

Out of scope for #706 and #754. It would add parameters fitted on data, which
makes pre-declaration and exact replay harder, and nothing in the catalog needs it.

### Stateful smoothing carried across periods

Exponential smoothing over the whole history needs a stored level per policy,
which a restart must recover exactly. A fixed window keeps every forecast a pure
function of its recorded inputs.

## Compatibility and migration

Additive. A new package and two `sose.`-prefixed bookkeeping entity types. No
change to persisted data, public APIs, canonical runs, the export contract or the
v1 freezes.

## Verification

- `tests/unit/sose/forecast/test_forecast_contract.py`: models refuse every
  contract violation; fixtures recompute from `deterministic_id`, the SHA-256 of
  the policy and the smoothing recursion, and re-serialize byte-identically.
- `test_forecast_methods.py`: method definitions, insufficient-data rules,
  leakage mutants.
- `test_forecast_registry.py`: durability on memory and SQLite stores, restart,
  idempotent re-issue, conflict, policy pin.
- `test_forecast_evaluation.py`: error definitions, zero denominators, missing
  actuals, early actuals, seeded Poisson replay and the MECHANISTIC bias claim,
  ineligible claims.
- `tests/unit/sose/examples/test_canonical_byte_identity.py` stays green.

## References

- [`forecast-contract.md`](../forecast-contract.md), [`examples/forecast/v1/`](../examples/forecast/v1/)
- ADR-0003, ADR-0011, ADR-0012, ADR-0013
- `docs/architecture/metric-catalog-derivation.md`
- `src/sose/core/identity.py`, `src/sose/workload/ground_truth.py`

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
