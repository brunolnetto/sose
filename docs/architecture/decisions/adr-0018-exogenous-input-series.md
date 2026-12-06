# ADR-0018 — Typed, versioned exogenous input series for input-dependent metrics

- **Status:** Accepted
- **Date:** 2026-12-06
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none — the normative contract is [`exogenous-input-contract.md`](../exogenous-input-contract.md); the code is one small package
- **Related issues:** #710 (this decision), plan #704, export bridge #749 (#750, #753), forecasts #706
- **Supersedes:** none
- **Superseded by:** none

## Context

The metric catalog plan (`docs/architecture/metric-catalog-derivation.md`) puts
eight metrics in tier 5: market share, share of wallet, brand search share,
strategic KPI attainment and four forecast metrics. They compare SOSE values
with data SOSE does not simulate. The plan says they can only use configured
input and must be marked input-dependent.

No contract for such input exists. Without one, the known failure modes are
open:

- an exogenous value presented as simulation output or as empirical ground
  truth;
- ratios across currencies, units, periods or dimensions;
- source and version lost before the consumer sees the value;
- gaps filled silently;
- a target changed after the fact, so earlier results change meaning.

ADR-0003 defines ground-truth claims, ADR-0005 the canonical data product,
ADR-0013 the export identities and provenance, and ADR-0016 the forecast
contract with `data_origin: simulated`.

## Decision

Adopt [`exogenous-input-contract.md`](../exogenous-input-contract.md) as
exogenous input contract v1, implemented by `src/sose/exogenous/`. Its
mandatory parts are:

1. **Labels.** Every series, result and document carries `data_origin:
   exogenous`, `derivability: input_dependent` (`Derivability.INPUT_DEPENDENT` of
   `sose.accounting.financial_metrics`, #740), `ground_truth: ineligible`, and results and documents
   `simulated_by_sose: false`. The labels are recomputed on read.
2. **Typed series.** A series version has a name, kind, unit
   (`money:<ISO 4217>` in integer minor units, `count`, `quantity`, `duration`,
   `ratio:fraction`), one calendar granularity with a contiguous coverage,
   dimensions, a version and provenance (source, reference, `as_of`,
   `ingested_on`). Its content hash pins all of it.
3. **No filled gaps.** Every covered period has a point with a value or a
   reason. Policy `reject` refuses any gap; `mark` turns it into a
   `missing_input` result. No interpolation.
4. **Immutable versions.** Versions are stored in the owner's unit of work;
   other content under a recorded version is a conflict; versions are
   consecutive, keep kind, unit, granularity and dimensions, and do not go back
   in ingestion date.
5. **Same basis or nothing.** A result is a ratio or difference of two operands
   with equal unit, currency, granularity, period and dimensions, at least one
   of them exogenous. It records its operands and the series version and hash
   of each input, and recomputes from them.
6. **Consumer document.** `sose.exogenous_inputs` v1 links to a published
   canonical export by `export_id`, `run_id` and the manifest SHA-256, and
   carries the series versions and results. The export and the bindings
   document are unchanged.

## Decision drivers

- Tier 5 metrics need one input contract before any adapter uses them.
- Unit, currency, period and version errors must be refused by code.
- The consumer must see the input-dependent label and the input version.
- Same input and version must give the same bytes on replay.
- Consistency with ADR-0013 and ADR-0016: logical identities, versioned
  schemas, content hashes, no wall-clock fields.

## Consequences

### Positive

- Market share, share of wallet, search share and KPI attainment can be
  computed from SOSE values and configured input, and can never be mistaken for
  simulated output.
- A result can be re-checked from its own record and the series version it
  names.
- Changing a configured value requires a new version, so earlier results keep
  their meaning.

### Negative / trade-offs

- No unit, currency or period conversion: a caller must supply input at the
  granularity and in the currency of the SOSE value.
- Only ratio and difference are defined; other operations need a minor.
- Periods are UTC calendar periods; other time zones need a minor.
- Exogenous values travel in a companion document, not in the canonical export
  datasets.

### Constraints introduced

- No value with `data_origin: exogenous` is labelled simulated or EMPIRICAL.
- No series is generated from SOSE metrics.
- Canonical mode and the v1 freezes are unchanged: nothing in the runtime calls
  the package unless a caller opts in.

## Alternatives considered

### Add an exogenous dataset kind to the canonical export

Rejected for v1. The export describes what a SOSE run produced; adding input
data to it would blur that boundary, and would change the frozen export and
bindings v1 fixtures. A companion document keeps the boundary and still links
to the export.

### Store exogenous values as domain configuration parameters

Rejected. Domain parameters (`exogenous_parameters`) are scalar coordinates of
a simulated world. They have no period, unit, provenance or version, and they
change the simulation, which tier 5 input must not do.

### Interpolate or carry forward missing periods

Rejected. It would hide missing data. A gap is a `missing_input` result.

## Compatibility and migration

Additive. A new package, one `sose.`-prefixed bookkeeping entity type and a new
document. No change to persisted data, public APIs, canonical runs, the export
contract, the bindings contract or the v1 freezes.

## Verification

- `tests/unit/sose/exogenous/test_exogenous_contract.py`: units, kinds, bounds,
  coverage, gaps, policies, provenance, recomputed labels and hashes.
- `test_exogenous_periods.py`: period labels, spans and UTC binding.
- `test_exogenous_derive.py`: binding, incompatible units, currencies, periods
  and dimensions, missing input, zero denominator, record replay and tampering.
- `test_exogenous_document.py`: the published fixture rebuilds byte for byte,
  links to the canonical export example, keeps labels and versions; tampering is
  refused.
- `test_exogenous_registry.py`: versions on memory, SQLite, incremental SQLite
  and PostgreSQL: restart, idempotence, retroactive change refused, version
  order, isolation.
- `tests/unit/sose/examples/test_canonical_byte_identity.py` stays green.

## References

- [`exogenous-input-contract.md`](../exogenous-input-contract.md), [`examples/exogenous-input/v1/`](../examples/exogenous-input/v1/)
- ADR-0003, ADR-0005, ADR-0013, ADR-0016
- `docs/architecture/metric-catalog-derivation.md`

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
