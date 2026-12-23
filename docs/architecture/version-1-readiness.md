# SOSE 1.0 readiness criteria

SOSE 1.0 should mean **compatibility confidence**, not feature completeness.

A library can always gain new adapters, domains, optimizations, and tooling after
1.0. The threshold is whether users can depend on the documented contract
without routine breaking changes.

## 1. Public API stability

Required evidence:

- `sose.api` has remained stable through at least one adoption-oriented minor
  release;
- public additions/removals are reviewed as compatibility changes;
- any replacement of a public symbol has exercised a documented deprecation
  cycle;
- public type/signature changes have executable anti-drift coverage;
- optional backends remain opt-in and do not make the core facade import-heavy.

1.0 promise:

- public API breaking changes require a major version;
- compatible additions may ship in minor versions;
- compatible fixes ship in patch versions.

## 2. Durable semantic compatibility

Required evidence:

- deterministic identity and event semantics remain stable across upgrades;
- ScheduledWork ownership/replay remains idempotent;
- Resource, Store, Container, and preemption terminal identities survive
  supported upgrades;
- restart equivalence remains green across supported persistence adapters;
- immutable occurrence/event history is not silently reinterpreted.

1.0 promise:

- supported upgrades preserve durable semantic truth or provide an explicit
  migration.

### §2 status (#969, assessed 2026-12-22)

"Across upgrades" has two kinds of evidence. The #702 guard
(`tests/unit/sose/examples/test_canonical_byte_identity.py`) recomputes every eligible
built-in domain on the current tree and compares its persisted records with a reviewed
baseline, so it catches a change in derivation. The release upgrade gate
(`scripts/check_release_upgrade.py`, run by `release.yml`) is the only test that opens
records written by a released wheel. It writes a mid-flight tutorial job with the
previous minor and finishes it with the new runtime.

| Criterion | Status | Evidence |
|---|---|---|
| Deterministic identity and event semantics stable across upgrades | met | The #702 guard: `test_canonical_mode_is_byte_identical_to_the_baseline`, whose own checks are `test_the_guard_compares_records_not_counts` and `test_the_guard_detects_reordered_events`. Codec bytes and message IDs of v1 boundary messages: `test_organization_boundary_runtime.py::test_v1_message_id_and_codec_bytes_match_pre_organization_golden`. Across a released wheel: the upgrade gate. |
| ScheduledWork ownership and replay idempotent | met | `test_owner_scoped_recovery_contract.py`: `test_same_type_scheduled_work_is_dispatched_only_by_its_owner`, `test_scheduled_work_owner_cannot_cancel_foreign_work`, `test_engine_rejects_foreign_scheduled_callback_before_database_reads`, `test_scheduled_sequence_is_local_to_owner_not_namespace`. `test_runtime_rebuilder.py::test_rebuilder_filters_foreign_scheduled_work_without_consuming_it`. `test_durable_scheduler_sequence.py::test_sequences_match_the_full_scan_across_owners_drains_and_restarts`. `test_recurring_job_trigger.py::test_same_scheduled_occurrence_is_idempotent`. The *Idempotent retry* row of the [capability matrix](persistence-capability-matrix.md). The upgrade gate checks that the previous minor's scheduled completion runs once (`scheduled_work() == ()`). |
| Resource, Store, Container and preemption terminal identities survive supported upgrades | **gap** ([#990](https://github.com/brunolnetto/sose/issues/990)) | Within one version, recovery is covered: `test_crash_injection_matrix.py` (resource, store and container intents), `test_durable_preemption.py::test_crash_between_preemption_callbacks_replays_from_last_durable_truth`, `test_canonical_export_preemption.py::test_a_restart_in_the_middle_of_a_preemption_records_it_once`. Records written before `owner_id` was added (#496, #909) keep their bytes: `test_an_unstamped_queue_persists_no_history_no_owner_bytes_and_no_dataset`. Missing: no test opens these records as written by a released wheel. The upgrade gate's tutorial job has no Resource, Store, Container or preemption records. |
| Restart equivalence green across supported persistence adapters | **gap** ([#991](https://github.com/brunolnetto/sose/issues/991)) | The durable conformance suite (close and reopen, a crash after the durable write, export byte identity) is T for `sqlite`, `sqlite_incremental`, `jsonl`, `postgres`, `duckdb` and `ducklake`. Engine-level restart equivalence (`tests/e2e/sose/examples/*/test_*_restart_equivalence.py`, 27 suites) runs mostly on `MemoryPersistence`. Four suites also run on `SQLiteIncrementalPersistence` and `PostgresPersistence`. DuckDB and DuckLake cannot run the Engine tick (#953). This waits on §3, which decides which adapters are supported. |
| Immutable occurrence and event history never silently reinterpreted | met | An unknown collection, codec tag or class fails when the store is opened (`test_unknown_durable_record_collection_fails_closed`, `test_codec_resolve_and_decode_reject_invalid_payloads`). Unowned ≤ 0.8 state is refused, not adopted, and the file is left untouched (`test_historical_scalar_runtime_records_fail_closed`, `test_owner_migration.py::test_refusal_message_points_at_the_migration_command`). Untyped history is kept as written (`test_typed_causation_644.py::test_republishing_typed_over_untyped_history_keeps_the_durable_record`). A preemption history that disagrees with its queue is refused (`test_a_history_that_disagrees_with_the_queue_is_refused`). Frozen v1 evidence replays from its historical source (`test_historical_replay_governance.py`). |
| Compatibility windows for legacy read paths confirmed and documented | **gap** ([#992](https://github.com/brunolnetto/sose/issues/992)) | [Legacy durable read paths](legacy-read-paths.md) documents every path's behaviour on main, its window and its guard test. The #633 rows that PR #645 found live are listed as such. Three windows are not recorded, so they are not confirmed: `sose migrate-owners`, the SQLite codec 1 stamp and the schema migrations. **Decision needed:** keep all three for the whole 1.x line, and remove one only at a major version, with a migration (recommended). |

Gaps to open as issues:

- *Upgrade gate: write Resource, Store, Container and preemption terminal records with
  the previous minor and reopen them.* Extend `scripts/check_release_upgrade.py` so the
  previous wheel leaves a granted, released and preempted reservation, a store get and a
  container operation. The new runtime must read them with unchanged identities and
  bytes, and finish the job.
- *Engine restart equivalence on every supported adapter.* After §3 names the supported
  adapters, run at least one Engine restart-equivalence suite on each of them. This
  depends on #953 for DuckDB and DuckLake, if those are supported.

## 3. Persistence compatibility

Required evidence:

- schema and codec versions are explicit;
- every supported schema bump has a tested migration path;
- future schemas/codecs are rejected without mutation;
- at least one external persistence adapter has survived real upgrade/reopen
  usage;
- persistence compatibility policy covers module/type-path changes used by the
  durable codec;
- backup/restore and migration failure recovery are documented.

PostgreSQL is **not** itself a 1.0 requirement. A stable persistence contract is.

What each adapter guarantees today, guarantee by guarantee and with the test that
shows it, is in the
[persistence capability and conformance matrix](persistence-capability-matrix.md).
Its "guaranteed but untested" cells are open work before an adapter can be called
supported.

## 4. Release/distribution maturity

Required evidence:

- wheel and source distribution build on every change;
- built wheel installs in a clean environment;
- supported Python versions are explicit;
- release candidate metadata/tag/release-note checks are automated;
- published tags/artifacts are immutable;
- changelog and release closure documents describe actual behavior;
- at least two consecutive release cycles use the same release discipline.

## 5. Diagnostics and operability

Required evidence:

- users can inspect durable recovery position and subsystem ownership;
- consistency problems have stable machine-readable issue codes;
- support/debug guidance does not require backend-private state;
- common recovery failures have documented diagnostic paths;
- telemetry integrations, if added, observe rather than own semantic truth.

## 6. Performance characterization

Required evidence:

- benchmark workloads are reproducible and versioned;
- performance reports record environment metadata;
- key persistence/runtime cost centers are understood;
- any claimed performance targets are measured on controlled runners;
- optimizations do not weaken deterministic/restart semantics.

A specific throughput number is not a 1.0 gate unless the project publishes it
as an SLA.

## 7. Documentation/adoption

Required evidence:

- a new user can build a minimal restart-safe domain from public APIs;
- persistence setup/migration is documented;
- public vs advanced vs internal surfaces are documented;
- at least one external-user feedback cycle has informed docs/API decisions;
- References remain executable specifications rather than required reading for
  basic adoption.

## 8. Architecture restraint

Before 1.0, the project should re-evaluate abstractions that were deliberately
not promoted:

- Money;
- TemporalCapacity;
- QualifiedResource;
- generic inventory ledger.

They should enter core only if repeated independent domain/adoption evidence
shows a stable shared contract.

Absence of these abstractions is not a 1.0 blocker.

## 9. Proposed 1.0 release gate

A 1.0 release candidate should require:

1. all normal CI/release artifact gates green;
2. no unresolved public API migration;
3. no unresolved durable schema migration;
4. all supported persistence adapters pass conformance;
5. restart/hardening suites green;
6. release upgrade test from the previous supported minor version;
7. completed 1.0 compatibility/release document;
8. no known defect that can corrupt durable semantic truth.

## Decision rule

Do not release 1.0 because the feature list looks long.

Release 1.0 when:

> the cost of preserving the documented contract is understood and accepted,
> and users can upgrade without guessing what durable truth means.
