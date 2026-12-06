# TRD-0010 — Fault profile, injection and fault ledger for the canonical export

- **Status:** Draft
- **Owner:** SOSE maintainers
- **Created:** 2026-12-06
- **Last updated:** 2026-12-06
- **Satisfies PRD(s):** none. Exemption: #707 adds a verification aid to an existing
  output and no product capability; its requirements are the issue's acceptance criteria.
- **Related ADRs:** [ADR-0015](../../architecture/decisions/adr-0015-export-fault-injection.md), [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md), [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md), [ADR-0003](../../architecture/decisions/adr-0003-ground-truth-taxonomy.md)
- **Implementation PRs:** #707 PR 1 (profile, injection, ledger, counts: `src/sose/export/faults/`)

Numbering note: TRD-0009 is left free for concurrent work.

## 1. Technical context

- The canonical export contract v1 (ADR-0013, TRD-0008) defines datasets whose rows are
  unique by `row_key`, typed, complete and sorted. Producers: #751 (entity,
  state_entry), #752 (resource_interval, job_trigger).
- `CounterRandomSource` (`src/sose/core/randomness.py`) gives stateless draws keyed
  by logical identity. `deterministic_id` (`src/sose/core/identity.py`) gives identities.
- The analytical outbox (`src/sose/sinks/outbox.py`) delivers events, not datasets.
  This TRD does not change it.

## 2. Requirements mapping (#707 acceptance criteria)

| Criterion | Design response | Verification |
|---|---|---|
| Authoritative source stays byte-identical | `apply_faults` deep-copies; reads no persistence; writes no file | input rows and the v1 fixture file are compared before and after |
| Same seed/profile/run → same faults | order-independent counter draws keyed by rule, dataset, cut and row key | same bytes and ledger twice; reversed rows give the same `fault_id`s; another seed or cut differs |
| Distinct, identifiable semantics | five faults, each detected by one metric (section 4) | each single-fault profile moves only its metric |
| Provenance per change | one `FaultRecord` per fault (section 6) | each record locates and explains its output row |
| Declared denominators and rules | section 5; constraints in the profile | measured counts equal the ledger over a seed matrix |
| Retry/restart does not duplicate or lose fault records | deterministic `fault_id` and `ledger_batch_id`; idempotent publish (section 7) | same envelope on re-apply; publish integration is PR 2 |
| Clean, comparable baseline | control mode; source must be clean | control has no ledger and zero violations |

## 3. Package

`src/sose/export/faults/` holds pure functions and models only:

- `profile.py`: `FaultProfile`, `FaultRule`, `parse_profile`, `FaultProfile.check(schema)`.
- `constraints.py`: `ColumnConstraint`, `FaultProfileError` (an `ExportContractError`).
- `inject.py`: `apply_faults`, `FaultRecord`, `FaultResult`, `ledger_rows`, `ledger_header`.
- `score.py`: `measure`, `expected_counts`, `QualityCounts`, `Ratio`.

## 4. Fault profile v1

```json
{
  "profile": "sose.fault_profile",
  "profile_version": "1.0",
  "name": "dq-demo",
  "revision": 1,
  "seed": 7,
  "ingestion_column": "ingested_at",
  "constraints": {
    "entity.case": {
      "priority": {"enum": ["low", "high"]},
      "effort": {"min": 0, "max": 10},
      "job_key": {"pattern": "workload-[0-9]+"}
    }
  },
  "rules": [
    {"rule_id": "dup", "fault": "duplicate", "dataset": "entity.case", "rate": 0.1, "copies": 2},
    {"rule_id": "late", "fault": "late_arrival", "dataset": "entity.case", "rate": 0.1, "delay_seconds": 3600},
    {"rule_id": "null-priority", "fault": "missing_value", "dataset": "entity.case", "rate": 0.1, "column": "priority"},
    {"rule_id": "bad-effort", "fault": "invalid_value", "dataset": "entity.case", "rate": 0.1, "column": "effort", "value": -1.0},
    {"rule_id": "extra", "fault": "schema_violation", "dataset": "entity.case", "rate": 0.1,
     "variant": "unexpected_column", "column": "legacy_flag", "value": true}
  ]
}
```

Rules:

- The document has exactly these keys. `profile_version` major must be 1.
- `name` and `rule_id` match `[a-z0-9][a-z0-9_.-]*`; `revision >= 1`; `seed >= 0`.
- `rate` is in `[0, 1]`: the probability that the rule fires on one source row.
- Parameters per fault (others are refused):

  | Fault | Required | Optional |
  |---|---|---|
  | `duplicate` | | `copies` (>= 1, default 1) |
  | `late_arrival` | `delay_seconds` (> 0) | |
  | `missing_value` | `column` | `variant`: `null` (default) or `absent` |
  | `invalid_value` | `column`, `value` | |
  | `schema_violation` | `variant`, `column`, `value` | |

- At most one `duplicate` and one `late_arrival` rule per dataset, and at most one
  column rule per dataset column. `late_arrival` needs an `ingestion_column`.
- A constraint is exactly one of `enum`, a `min`/`max` range, or a `pattern`
  (full match). Enum membership compares type and value.
- Against the dataset schema (`check`): the ingestion column and unexpected columns are
  not schema columns; constrained columns exist and fit the constraint kind (range on
  integer/number, pattern on string/timestamp); column rules never target identity or
  operational columns; `missing_value` targets a non-nullable column; an `invalid_value`
  has the column's type and breaks its constraint; a `type_mismatch` value does not have
  the column's type; neither is `null`.

## 5. Injection, selection and metrics

`apply_faults(profile, schema, rows, *, next_tick, logical_time, control=False)`:

1. Checks the profile against the schema, the cut (`next_tick >= 0`, timezone-aware
   `logical_time`) and that the source rows are clean: every row has exactly the schema
   columns, and `measure` finds no defect. Otherwise it fails.
2. For each source row, in input order: one draw per rule,
   `CounterRandomSource(seed).bernoulli(rate, stream="sose.fault.<rule_id>",
   entity_id=(dataset, next_tick, row_key_values), mechanism=fault)`.
3. Builds a deep copy, stamps `ingestion_column = logical_time` if declared, then applies
   the selected column rules and `late_arrival` (stamp `logical_time + delay_seconds`).
4. Appends the row, then `copies` clean, on-time copies of the *original* row for a
   selected `duplicate`. So each value defect is in exactly one output row.
5. In control mode no rule fires.

`measure(profile, schema, rows, *, logical_time=None)` reads rows only. All denominators
count rows as delivered, before any deduplication:

| Metric | Numerator | Denominator | Catalog metric |
|---|---|---|---|
| completeness | cells of non-nullable columns that are null or absent | rows × non-nullable columns | `data.completeness`, `data.null_rate` |
| validity | present, well-typed values of constrained columns that break the constraint | present, well-typed values of constrained columns | `data.validity_rate` |
| uniqueness | rows minus distinct row keys | rows | `data.duplicate_rate` |
| freshness | rows whose ingestion stamp is after the cut's `logical_time`, or missing or unparsable | rows | `data.freshness` |
| conformance | rows with an undeclared column or a present, non-null value of the wrong type | rows | `data.data_contract_compliance` |

Null and absent values count only for completeness; wrong-typed values count only for
conformance; freshness reads only the ingestion column, never an event-time column, so it
measures ingestion lateness and not process delay. `expected_counts(ledger)` gives each
numerator from the ledger alone (conformance counts distinct output rows). For a clean
source, `measure` and `expected_counts` agree exactly. `data.data_incident_rate` is not
covered: it needs an incident model.

## 6. Fault ledger v1

One record per injected fault, in injection order (`ledger_rows`):

| Field | Meaning |
|---|---|
| `fault_id` | `deterministic_id("sose.fault", profile_id, rule_id, dataset, next_tick, row_key_values, ordinal)` |
| `fault`, `variant`, `rule_id` | what was injected and by which rule |
| `profile_id`, `profile_sha256`, `seed` | which profile |
| `dataset`, `next_tick`, `logical_time` | which dataset and cut (the logical instant of injection) |
| `row_key` | the original row's key, including `run_id` |
| `ordinal` | 0, or the copy number of a duplicate |
| `output_index` | position of the affected row in the faulted output |
| `column`, `before`, `after` | the changed cell and its values (`null` when not applicable) |

`ledger_header(...)` is the envelope: `ledger: "sose.fault_ledger"`, `ledger_version`,
`ledger_batch_id = deterministic_id("sose.fault.ledger", profile_id, profile_sha256,
dataset, next_tick, source_sha256, control)`, profile name/revision/hash, seed,
`control`, dataset, cut, `ingestion_column`, row counts and SHA-256 of the source rows,
output rows and ledger rows (canonical JSON Lines), `fault_count` and `expected` counts.

Planned layout (PR 2), separate from the canonical tree:

```text
<sink root>/sose_faults/v1/run_id=<run_id>/next_tick=<next_tick>/profile_id=<profile_id>/
    <dataset>.faulted.jsonl
    <dataset>.ledger.jsonl
    <dataset>.ledger.json   (envelope, written last)
```

## 7. Retry and restart

Nothing depends on attempts, wall-clock time or row order. Re-applying the same profile
to the same source at the same cut gives the same output bytes, ledger and
`ledger_batch_id`. A publisher (PR 2) must treat `ledger_batch_id` like a canonical
`batch_id` (contract section 8): same id and hashes is a no-op; same id with a different
hash is an error.

## 8. Remaining work

- **PR 2:** a CLI or producer hook that reads a written canonical export, applies a
  profile per dataset, and writes the layout of section 6 idempotently, with a
  restart test. Depends on the producers #751 and #752 being merged.
- Demonstration on a workload run (ADR-0012) once #751 lands.
- Overlapping faults on one cell, late duplicates, and an incident model for
  `data.data_incident_rate` are out of scope for v1.

## 9. Open questions

- Whether `ingested_at` should be a declared column of a future data-product channel.
- Whether profiles should live as versioned files under `docs/architecture/examples/`.
