# Legacy durable read paths and their compatibility windows

Issue #969 (1.0 readiness §2). This page lists every code path that reads, accepts or
refuses a durable format older than the one the current runtime writes. For each path
it gives what the code does on main, how long that is kept (the *window*), and the test
that fails if the path changes. It follows from #633, which recorded the decision for
each path (PR #645), and from ADR-0011 point 5: persisted data is out of the
deprecation policy, and identifiers that reach the codec or `deterministic_id` are
never renamed by a deprecation.

## Windows

- **Permanent**: the path is part of the current contract. Removing it would change
  the bytes or identities of records that releases have already written, so it can
  only change at a major version, together with a migration.
- **Refused**: the format is not read. Opening it fails with an explicit error before
  anything is written, and the error names the migration where one exists.
- **1.x, removed no earlier than 2.0**: the path stays in every 1.x release. Removing
  it is a breaking change that ships only in a major version, with the migration tool
  and a release-note entry (#992, see *Decision*).

## Paths

| Path | What the code does | Window | Guard |
|---|---|---|---|
| Untyped caused boundary messages (`causation_kind=None` with a `causation_id`) | Written before 0.10. Since 0.10, `BoundaryService.publish` refuses a new one (#644, PR #652). Records already durable stay readable, auditable and claimable, and satisfy re-derivation as the same message typed `"boundary"` (`matches_durable_message`). An untyped external ID such as `event:…` without an indexed parent is an opaque cause (`composition/boundary_causation.py`). | Permanent | `tests/unit/sose/composition/test_typed_causation_644.py`: `test_untyped_record_satisfies_the_same_message_rederived_typed`, `test_republishing_typed_over_untyped_history_keeps_the_durable_record`, `test_publishing_a_new_untyped_caused_message_is_refused` |
| Codec omission of optional fields added after records existed (`persistence/codec.py`, `_LEGACY_OMITTED_NONE_FIELDS`, `_LEGACY_OMITTED_FALSE_FIELDS`) | A `None` (or, for `stamp_resource_owner`, `False`) value of these fields is left out of the tagged JSON, so records written before the field existed keep their bytes and decode with the default. Covers the v1 `BoundaryMessage` fields (`causation_kind`, the organization binding), three `SimulationJobState` fields, `owner_id` on the resource and preemptive queue records (#496, #909), `stamp_resource_owner` (ADR-0019), and a zero `Entity.attribute_revision` (#494). The writer still omits them, so this is how the codec works now, not a separate legacy branch. | Permanent | `tests/unit/sose/composition/test_organization_boundary_runtime.py::test_v1_message_id_and_codec_bytes_match_pre_organization_golden`, `::test_v1_codec_omits_new_optional_organization_fields`; `tests/unit/sose/sinks/test_canonical_export_preemption.py::test_an_unstamped_queue_persists_no_history_no_owner_bytes_and_no_dataset`; `tests/unit/sose/jobs/test_standalone_resource_owner.py::test_the_default_checkpoint_does_not_name_the_flag_and_stamps_nothing`; the #702 baseline, `tests/unit/sose/examples/test_canonical_byte_identity.py` |
| Codec class paths of moved classes | A class moved to another module keeps its stored `module:Name` path: `__module__` is pinned to the old module, which still re-exports the class (`for _moved in …` after a split, or `@persisted_module`). The OD-2/OD-4 modules removed in 0.12 keep two such paths, `sose.organizational.od2_actor:OrganizationalActor` and `sose.organizational.od4_intake:ManagementWork` ([v0.11.0](../releases/v0.11.0.md)). | Permanent | `tests/unit/sose/organizational/test_od_module_paths_removed.py::test_persisted_entity_classes_keep_their_codec_class_path` |
| Unowned SOSE ≤ 0.8 durable state (scalar `committed_tick`, `simulation_position`, `scenario_state`) | Not read (ADR-0009). `SQLitePersistence` raises `LegacyUnownedSnapshotError`, which names `sose migrate-owners`, and leaves the file untouched. Record-oriented adapters refuse the unowned collections (`persistence/records.py`, "unsupported legacy unowned runtime records"). `sose migrate-owners` converts a 0.8 SQLite snapshot offline into a new database. | Refusal: permanent. `migrate-owners`: 1.x, removed no earlier than 2.0 | `tests/unit/sose/persistence/test_owner_migration.py` (`test_refusal_message_points_at_the_migration_command`, `test_midflight_080_database_migrates_and_the_job_finishes_under_the_owner`); `tests/unit/sose/core/test_owner_scoped_recovery_contract.py::test_historical_scalar_runtime_records_fail_closed`; the release upgrade gate, `scripts/check_release_upgrade.py` |
| SQLite codec 1 owner-qualified snapshot | Accepted and stamped codec 2 on open, inside the opening transaction (`stamp_owner_qualified_codec`). Every release since v0.9.0 writes codec 2. | 1.x, removed no earlier than 2.0 | `tests/unit/sose/persistence/test_sqlite_migrations.py::test_codec_1_owner_qualified_snapshot_is_accepted_and_stamped_codec_2` |
| Older schema versions (SQLite 1 → 2, SQLite incremental 1 and 2 → 3, PostgreSQL 1 → 2) | Migrated once on open. The per-adapter detail is §3 (#970). | 1.x, removed no earlier than 2.0 | The *Migration and legacy read* row of the [capability matrix](persistence-capability-matrix.md) |
| Unknown record collections, codec tags or classes | Refused when the store is opened: `records_to_state` decodes every record and raises on an unknown collection (`persistence/records.py`), an unknown tag (`codec._decode`) or a class path that does not import (`codec._resolve`). | Refused | `tests/unit/sose/core/test_owner_scoped_recovery_contract.py::test_unknown_durable_record_collection_fails_closed`; `tests/unit/sose/testing/coverage/test_coverage_core_edges.py::test_codec_resolve_and_decode_reject_invalid_payloads` |

### Paths #633 found to be live, not legacy

PR #645 checked the remaining rows of #633 and found that current code still uses
them. They are not compatibility branches, so no window applies:

- uncaused boundary messages (`causation_id=None`);
- the single-instance O2C flow, `o2c.fulfillment_requested.v1` and
  `_single_instance_shipment_id` (`composition/trading_company_fulfillment_egress.py`);
- the logistics reference shipment key `shipment-1` (`examples/logistics/`);
- the "numeric-key" wording in `persistence/postgres_writes.py`, which is a comment
  inside the idempotent-replay check, not a separate read path.

## Decision

Maintainer decision of 2026-12-23 (#992), recorded in the
[release policy](../releases/release-policy.md#legacy-durable-read-paths): `sose
migrate-owners`, the SQLite codec 1 stamp and the schema migrations stay for the whole
of 1.x and are removed no earlier than 2.0. Removing one is a breaking change: it ships
only in a major version, with the migration tool and a release-note entry (#633,
ADR-0011 point 5). The schema migrations window covers the supported adapters of
#996; an experimental adapter's migrations carry no promise.
