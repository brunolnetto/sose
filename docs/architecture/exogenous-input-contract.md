# Exogenous input contract v1

- **Status:** Accepted (with [ADR-0018](decisions/adr-0018-exogenous-input-series.md))
- **Date:** 2026-12-06
- **Issues:** #710 (this contract); plan #704; export bridge #749 (#750, #753)
- **Code:** `src/sose/exogenous/`
- **Fixture:** [`examples/exogenous-input/v1/document.json`](examples/exogenous-input/v1/document.json)

This document is normative. It defines how values that SOSE does **not**
simulate enter a derivation: market totals, competitor shares, customer wallet
sizes, search volumes, KPI targets, external forecasts and other configured
numbers. These are the tier 5 inputs of
[`metric-catalog-derivation.md`](metric-catalog-derivation.md). The contract
receives, validates and carries them. It never generates them.

## 1. Labels

Every series, result and document carries the same labels:

| Field | Value | Meaning |
|---|---|---|
| `data_origin` | `exogenous` | supplied by configuration; the forecast contract uses `simulated` for SOSE output |
| `derivability` | `input_dependent` | `Derivability.INPUT_DEPENDENT` of `sose.accounting.financial_metrics` (#740): one classification (`computable`, `input_dependent`, `not_derivable`) |
| `ground_truth` | `ineligible` | not an ADR-0003 claim of any kind; an EMPIRICAL claim needs its own eligibility review |
| `simulated_by_sose` | `false` | on results and documents |
| `statement` | fixed text | "Configured exogenous input; SOSE did not simulate or observe it (no market, competitor, customer wallet or target is simulated)." |

These fields are recomputed on read: a series, result or document that claims
another value is refused.

## 2. Units

A unit is `<dimension>:<measure>`:

| Dimension | Measure | Values |
|---|---|---|
| `money` | ISO 4217 code (`BRL`, `USD`) | integers, in minor units of that currency |
| `count` | the thing counted (`customers`, `searches`) | integers |
| `quantity` | a unit name (`kg`, `units`) | finite numbers |
| `duration` | `seconds`, `minutes`, `hours` or `days` | finite numbers |
| `ratio` | `fraction` only (1.0 is 100%) | finite numbers |

Two units are equal only when dimension and measure are equal. Money in two
currencies, counts of two things, or hours and days are different units. No
conversion is defined in v1.

## 3. Periods

A series has one granularity: `day` (`2026-03-15`), `month` (`2026-03`),
`quarter` (`2026-Q1`) or `year` (`2026`). Periods are UTC calendar periods. A
SOSE logical time binds to the period that contains it in UTC (`bind_at`).
Labels of one granularity are consecutive ordinals, so coverage and gaps are
exact. A value of one granularity never stands for another: a month is not
derived from a quarter.

## 4. Series

`InputSeries` is one **version** of one named series:

| Field | Rule |
|---|---|
| `name` | `[a-z0-9][a-z0-9_.:-]*`; `series_id = deterministic_id("sose.exogenous.series", name, 1)` |
| `kind` | `market_size`, `competitor_share`, `wallet_size`, `search_volume`, `kpi_target`, `external_forecast`, `configured_value` |
| `unit` | section 2, restricted by kind (table below) |
| `granularity`, `start`, `end` | section 3; the coverage is every period from `start` to `end` |
| `dimensions` | mapping of name to value (`{"region": "BR", "segment": "retail"}`), part of the content |
| `points` | exactly one point per covered period, in order |
| `missing_policy` | `reject` or `mark` (section 5) |
| `version` | integer ≥ 1 |
| `provenance` | `source`, `reference`, `as_of`, `ingested_on` (ISO dates, `ingested_on ≥ as_of`), optional `note` |
| `content_sha256` | SHA-256 of the canonical JSON of every field above plus the labels |

| Kind | Units | Bounds |
|---|---|---|
| `market_size`, `external_forecast` | money, count, quantity | ≥ 0 |
| `competitor_share` | ratio | 0 to 1 |
| `wallet_size` | money | ≥ 0 |
| `search_volume` | count | ≥ 0 |
| `kpi_target`, `configured_value` | any | none |

A series is a plain mapping in configuration (`InputSeries.from_dict`); computed
fields may be omitted, and when present must recompute. Unknown fields and
wall-clock fields (`generated_at`, `exported_at`, ...) are refused.

## 5. Gaps

A gap is never filled. Every covered period has a point; a point holds either
a value or a `missing_reason`, never both. Under `reject`, any missing point
makes the series invalid. Under `mark`, missing points are allowed and a result
that reads one is `missing_input` with no value. A period outside the coverage
is an error, not a default. The meaning of both policies is fixed by contract
version 1.0.

## 6. Versions and storage

A new version is a new `InputSeries` with `version + 1`. `sose.exogenous.record`
stores a version as a `sose.exogenous_series` entity in the owner's unit of
work, with identity `deterministic_id("sose.exogenous.series_version", owner,
name, 1, version)`:

- the same version with the same content is a no-op (retry and restart safe);
- the same version with other content is a conflict: a recorded target or
  market value cannot change retroactively;
- version `n > 1` needs version `n − 1` recorded, with the same kind, unit,
  granularity and dimensions, and an `ingested_on` no earlier than its
  predecessor's. Changing any of those needs a new series name.

Earlier versions stay readable (`get`, `versions`, `latest`). A result pins
the version it read, so a later version never reclassifies an earlier result.

## 7. Binding and results

`bind(series, period)` returns an operand that holds the value (or the gap),
the unit, period and dimensions, and a reference to `series_id`, `name`,
`version`, `content_sha256` and provenance `source`. `sose_measure(...)` wraps a
value SOSE produced, with its own unit, period, dimensions and a `source`
naming where it came from.

A result is `ratio(metric_id, a, b)` (`a / b`, unit `ratio:fraction`) or
`difference(metric_id, a, b)` (`a − b`, the operands' unit). Rules:

- at least one operand is exogenous, or the result is refused;
- operands must have equal unit (so equal currency), granularity, period and
  dimensions, or `IncompatibleInputError` is raised. Nothing is converted, and
  nothing is summed across units, currencies, periods or dimensions;
- a missing operand gives `status: missing_input`, `value: null` and a reason;
- a zero denominator gives `status: undefined`, `value: null` and a reason;
- otherwise `status: published`.

A result record holds its labels, `inputs` (series references) and both
operands. `InputDependentResult.from_dict` recomputes the result from its
operands; any disagreement is an error. Equal operands and versions give equal
records.

Examples: `strategy.market_share = sose revenue / market_size`,
`strategy.strategic_kpi_attainment = sose value / kpi_target`, a target gap
`sose value − kpi_target`. Metric formulas stay in the downstream catalog; these
operations only carry the inputs and labels.

## 8. Consumer document

`sose.exogenous_inputs` v1 accompanies a canonical export (ADR-0013). It is
JSON with sorted keys and two-space indentation:

```text
contract, contract_version          "sose.exogenous_inputs", "1.0"
data_origin, derivability,          the labels of section 1
ground_truth, simulated_by_sose,
statement
export                              {export_id, run_id, manifest_sha256} or null
series                              every series version used, sorted by name, version
results                             every result, in canonical order
```

`link_export(manifest_raw)` validates `manifest.json` and links to it.
`check_document(document, manifest_raw=...)` validates every series, recomputes
every result, checks that each result's inputs are in the document with the same
version and hash, checks the export link, and rebuilds the document; any
difference is an error.

The canonical export v1 and the `sose.dataset_bindings` v1 document are not
changed: exogenous values are not SOSE datasets, and `sose.`-prefixed entity
types are not exported (ADR-0013 §7). A consumer that joins input-dependent
results to the export uses `export.export_id` and `run_id`.

## 9. Evolution

Minor versions may add series kinds, units or optional fields. Changing a
label, a validation rule, the meaning of a missing policy, an identity recipe
or the hash input is a new major.

## 10. Not in v1

Unit or currency conversion, period aggregation, interpolation, online
collection from market APIs, a market or competitor simulator, share-of-wallet
modelling, and dbt metric definitions.
