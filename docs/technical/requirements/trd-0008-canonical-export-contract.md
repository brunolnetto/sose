# TRD-0008 — Canonical export: contract models and producers

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-05
- **Satisfies PRD(s):** none (tracking issue #749)
- **Related ADRs:** [ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md), [ADR-0005](../../architecture/decisions/adr-0005-canonical-experiment-data-product.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Normative contract:** [canonical-export-contract.md](../../architecture/canonical-export-contract.md)
- **Implementation PRs:** #806 (contract and fixtures), #750 PR 2 (typed models)

This TRD is the technical specification for the export bridge (#749). The contract
document is normative for the envelope, identities, roles, layout, idempotency and
evolution; this TRD does not restate those rules. It says where they live in code,
what the producers must do, and how conformance is verified.

## 1. Technical context

- The only export path today is the analytical event outbox (`src/sose/sinks/`),
  the **v0 event stream**. It is unchanged by #749.
- `deterministic_id` (`src/sose/core/identity.py`) gives the logical identities.
- Operational persistence stays authoritative (ADR-0005). An export is never read
  back into a simulation.

## 2. Requirements mapping

| Requirement (from the contract) | Design response | Verification |
|---|---|---|
| Envelope and identities (sections 3, 4) | `sose.export.Manifest`, `Run`, `Cut`, `DatasetEntry`; `sose.export.identity` recipes | `parse_manifest` recomputes every identity; mutation tests |
| Column roles (section 5) | `Column` refuses unknown roles/types, a missing source, and a derivation on the wrong role | unit matrix |
| Dataset kinds (section 6) | `DatasetSchema` checks kind, scope, name, `run_id`/`batch_id` roles and `row_key` | unit matrix |
| Layout and encoding (section 7) | `encode_row` / `encode_rows`: sorted keys, compact, UTF-8, no NaN | `validate_dataset_file` re-encodes and compares bytes |
| Idempotency (section 8) | identities exclude attempts, offsets and paths | producers' restart test (#751, #752) |
| Evolution (section 9) | `sose.export.minor_compatible` | allowed and breaking-change matrix |
| Decisions 1–8 | see section 3 | see section 6 |

## 3. Design

### 3.1 Package

`src/sose/export/` holds only pure models and checks. It reads no persistence and
writes no file:

- `identity.py`: `store_namespace(persistence)`, `run_id`, `export_id`,
  `dataset_id`, `batch_id`.
- `schema.py`: `Column`, `DatasetSchema`, `minor_compatible`, `ExportContractError`.
- `manifest.py`: `Run`, `Cut`, `DatasetEntry`, `Manifest`, `parse_manifest`,
  `validate_dataset_file`, `encode_row(s)`.

Every model validates on construction, so a producer cannot build a manifest that
breaks the contract.

### 3.2 Producers (#751, #752)

A producer:

1. reads one job's committed state at its current cut (decision 4: on demand, or at
   job end when configured), selecting the run's records by owner, never "everything
   in the store";
2. builds full snapshot rows (decision 5) sorted by `row_key`;
3. types entity attribute columns from the domain's declaration, otherwise by
   inference, and fails on mixed types (decision 6);
4. builds a `Manifest` with `run.store_namespace` from `store_namespace(persistence)`
   (decision 3);
5. writes the dataset files, then `manifest.json` last, under
   `sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/` (decisions 1, 2).

Producers add no `event` dataset (decision 7).

## 4. Data model and ownership

No persisted record changes. The export is derived, non-authoritative output.
`sose.`-prefixed entity types are never exported.

## 5. Determinism

Two exports of equal runs at the same cut produce equal files and hashes. Only
`producer.version` may differ. No identity or row uses wall-clock time.

## 6. Testing and conformance

- `tests/unit/sose/export/test_export_contract_models.py`: the models refuse every
  contract violation and accept the v1 fixtures.
- `tests/unit/sose/sinks/test_canonical_export_contract.py`: the fixtures recompute
  from `deterministic_id` independently of the models, and the v0 record is what
  `JSONLAnalyticalSink` writes.
- #751 and #752 each add a restart test: re-exporting the same cut is byte-identical.

## 7. Rollout

Additive. The v0 event stream, its sinks and their records are unchanged.

## 8. Open questions

None at acceptance. Parquet, an `event` dataset and a delta mode are possible later
changes, each governed by the contract's section 9.
