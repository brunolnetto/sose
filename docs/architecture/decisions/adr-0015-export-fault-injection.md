# ADR-0015 — Seeded fault injection on a copy of the canonical export

- **Status:** Proposed
- **Date:** 2026-12-06
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none (tracking issue #707; the TRD states the exemption)
- **Related TRD(s):** [TRD-0010](../../technical/requirements/trd-0010-export-fault-injection.md)
- **Related issues:** #707 (this decision), #704, #712, #749, #750, #751, #752, #753
- **Supersedes:** none
- **Superseded by:** none

## Context

The data-quality metrics of the catalog (`data.completeness`, `data.null_rate`,
`data.validity_rate`, `data.duplicate_rate`, `data.freshness`,
`data.data_contract_compliance`) are tier 4 in
[metric-catalog-derivation.md](../metric-catalog-derivation.md). SOSE validates its
records on write, and the canonical export (ADR-0013) is unique, typed and complete by
contract. Measured on that output, these metrics are constant by construction. They
show that the plumbing works and nothing else.

To make them informative, a run needs known defects that a data-quality check can find
and that can be counted independently. The defects must not reach the authoritative
state (ADR-0005), the canonical export files (ADR-0013) or frozen evidence (ADR-0007),
and they must be reproducible (ADR-0012).

## Decision

1. **Injection point.** Faults are applied only to an in-memory *copy* of the rows of
   one canonical export dataset at one cut (ADR-0013). The input is the rows a producer
   wrote or would write; the output is a separate, explicitly non-canonical artifact.
   Operational persistence, domain events, the canonical dataset files, their
   manifests and frozen evidence are never written or changed. A faulted copy is never
   read back into a simulation.
2. **Versioned profile.** A `FaultProfile` document (`profile: "sose.fault_profile"`,
   `profile_version: "MAJOR.MINOR"`, `name`, `revision`, `seed`, `ingestion_column`,
   `constraints`, `rules`) declares the faults, their per-row rates and the validity
   constraints that the checks use. Its identity is
   `deterministic_id("sose.fault_profile", name, revision)` and its content is pinned by
   a SHA-256 over its canonical JSON.
3. **Five fault types with disjoint detection.** Each type moves exactly one metric:

   | Fault | Variants | What changes | Detected by |
   |---|---|---|---|
   | `duplicate` | `copy` | Extra clean copies of the original row, same row key. | uniqueness |
   | `late_arrival` | `late` | The ingestion stamp is after the cut's logical time. Event-time columns are not touched. | freshness |
   | `missing_value` | `null`, `absent` | A non-nullable, non-key column is null or absent. | completeness |
   | `invalid_value` | `constraint` | A value of the right type that breaks a declared constraint (`enum`, `min`/`max`, `pattern`). | validity |
   | `schema_violation` | `type_mismatch`, `unexpected_column` | A value of the wrong type, or an undeclared column. | conformance |

   Identity (`row_key`, `run_id`) and operational (`batch_id`) columns are never
   faulted, so every faulted row keeps its link to the original row.
4. **Deterministic, order-independent selection.** Whether a rule fires on a row is one
   `CounterRandomSource(seed).bernoulli(rate, ...)` draw keyed by the rule, the dataset,
   the cut's `next_tick` and the row key (`src/sose/core/randomness.py`). Equal profile,
   seed, run and cut give the same faults, whatever the row order or the attempt.
5. **Fault ledger as ground truth.** Every injected fault produces one ledger record with
   a deterministic `fault_id` and its lineage: profile id and hash, seed, rule, dataset,
   cut (`next_tick`, `logical_time`), original row key, output position, column, and the
   value before and after. A ledger envelope adds the source, output and ledger hashes
   and the expected numerator of each metric.
6. **Declared denominators over delivered rows.** Each metric has a declared numerator
   and denominator (TRD-0010, section 5), counted over the rows as delivered, before any
   deduplication. Source rows must be clean; otherwise the injection is refused, so each
   measured defect is explained by exactly one ledger record.
7. **Control runs.** The same profile in control mode injects nothing and adds only the
   ingestion stamp, so a control output and a faulted output are directly comparable.
8. **Evidence class.** A known injected fault verifies a data-quality check against
   synthetic ground truth. It is never EMPIRICAL evidence about real data quality
   (ADR-0003).

## Decision drivers

- Data-quality metrics must carry information (#704, #707).
- The authoritative state and the canonical export must stay byte-identical (ADR-0005,
  ADR-0013, #702 guard).
- Same seed, profile and run must give the same faults (ADR-0012).
- Every changed value must be explainable from a record.
- Each fault type must be told apart by a distinct check.

## Consequences

### Positive

- Each data-quality metric has an exact expected value per run.
- A check can be scored: measured counts must equal the ledger.
- Control and faulted outputs differ only by the ledger's records.

### Negative / trade-offs

- A faulted copy is not a valid canonical export, so it cannot reuse
  `validate_dataset_file`. It needs its own layout (TRD-0010, section 6).
- Faults are one per rule per row, and each column has at most one value-changing rule.
  Overlapping defects on one cell are out of scope for v1.
- Duplicates are clean, on-time copies of the original row. A late or faulted
  re-delivery is not modelled.
- Freshness needs an ingestion column. Without one it is not measured.

### Constraints introduced

- Fault injection is only allowed on a copy of exported rows or on an explicitly
  disposable dataset. No code path may pass persistence, events or canonical files to it.
- A profile must declare the constraint behind every `invalid_value` rule.
- A change to a fault's semantics or to an identity recipe is a profile-format major.

## Alternatives considered

### Inject faults into the simulation or the persisted state

It would make the defects look "natural". Rejected: it corrupts the authoritative
state and the canonical export, breaks byte identity, and changes domain behaviour,
all excluded by #707.

### Inject faults inside the analytical sink outbox

The outbox already has delivery and retry. Rejected for v1: its batches are delivery
units that depend on flush timing and sink name (ADR-0013, section 1), so the same run
could fault different rows. Integration with a durable retry is a follow-up and must
key on the ledger batch identity.

### Random faults with only aggregate rates

Simpler. Rejected: without a per-row ledger a measured rate cannot be checked and an
affected row cannot be explained.

## Compatibility and migration

Additive. A new module `sose.export.faults`. No producer, sink, persisted record or
canonical file changes. Canonical mode is unchanged.

## Verification

- `tests/unit/sose/export/faults/test_fault_profile.py`: profile parsing and every
  refusal.
- `tests/unit/sose/export/faults/test_fault_injection.py`: input and canonical files
  unchanged; same seed and cut give the same bytes and ledger; selection independent of
  row order; each fault moves only its own metric; measured counts equal the ledger over
  a seed matrix; removing one fault breaks the match; control is clean; unclean sources
  are refused.

## References

- [TRD-0010](../../technical/requirements/trd-0010-export-fault-injection.md)
- ADR-0003, ADR-0005, ADR-0007, ADR-0012, ADR-0013
- [canonical-export-contract.md](../canonical-export-contract.md),
  [metric-catalog-derivation.md](../metric-catalog-derivation.md)
- `src/sose/export/faults/`, `src/sose/core/randomness.py`, `src/sose/sinks/outbox.py`

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
