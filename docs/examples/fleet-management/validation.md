# Fleet batch validation (v1)

- **Status:** Implemented. Validates one tenant partition of any Fleet store (a #769
  scenario, a #772 workload run) together with one telemetry batch (#774). The export
  ([export.md](export.md), #777) records the reports of the reference data and of each
  anomaly variant (#776), whose marks it maps to flags and allowances (section 5).
- **Issue:** #775 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/validation.py` (partitions, the
  composition, reports), `validation_rules.py` (record, reference, existence,
  maintenance and unresolved rules), `validation_telemetry.py` (telemetry batch rules),
  `diagnostics.py` (diagnostics, verdicts, allowances), `workload_telemetry.py`
  (telemetry and validation of a workload job)
- **Builds on:** the [specification](specification.md) (sections 6 and 9), the
  [integrated scenarios](scenarios.md) (`check_history`, #769), the
  [workload mode](workload.md) (#772) and the [telemetry](telemetry.md) (#774)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_validation.py`
  (one invalid fixture per rule, boundaries),
  `tests/integration/sose/examples/fleet_management/test_fleet_validation_scenarios.py`
  (every scenario on memory, SQLite and PostgreSQL),
  `tests/integration/sose/workload/test_fleet_workload_telemetry.py` (a workload run
  and its telemetry)

The generator only writes records through the lifecycles, so a valid history is
expected. The validator checks that claim on what was actually written, before
export: it reads a store and a telemetry batch, never the code that produced them,
and reports every broken rule with the subject and the rule it broke.

## 1. Partitions and batches

A **partition** is one tenant: every Fleet record whose `tenant_id` names it (tenant,
fleet, vehicle, driver, assignment, trip, maintenance association, fuel and toll
transaction), and the events of those records. `partitions(store)` lists the tenants
of a store, including a tenant that records name but that was never recorded.
`validate_partition(store, tenant, *, telemetry, window, allowances, provenance)`
returns one `ValidationReport`; `validate_store(store)` one per partition.

A **telemetry batch** is what the feed delivered for that tenant in one generation
window `[start, end)` (`generate_telemetry` is partitioned by window, `telemetry.md`
section 3). The batch may arrive in any order: its order is delivery (ingestion)
order and the validator never reads it as event order.

References resolve against the whole store, so a record of one window may name a
record of an earlier one. The store is read once per call (`Snapshot`), so every rule
sees one consistent state.

## 2. Rules

| Rule | Subject | Broken when | Source |
|---|---|---|---|
| record rule | any record | its type's validator (`validate_entity`, `validate_assignment`, `validate_trip`, `validate_maintenance`, `validate_transaction`) refuses it; the rule is the one the validator names (`FLEET-T1`, `FLEET-T2`, `FLEET-T4`), else `RECORD` | existing validators |
| `REF-TENANT` | any record | its `tenant_id` names no recorded tenant | new |
| `REF-FLEET`, `REF-VEHICLE`, `REF-DRIVER`, `REF-ASSIGNMENT`, `REF-TRIP`, `REF-TRANSACTION`, `REF-WORK-ORDER` | the referencing record or observation | a reference (`fleet_id`, `home_fleet_id`, `vehicle_id`, `driver_id`, `assignment_id`, `trip_id`, `supersedes`, `work_order_id`, `part_demand_id`) names no recorded entity of its type | new (FLEET-R3, R5) |
| `FLEET-R1` | the referencing record or observation | the reference resolves to another tenant's record, or an observation of another tenant is in the batch | new |
| `FLEET-T1`, `FLEET-T2`, `FLEET-T3` (trips), `FLEET-T4`, `FLEET-R4`, `FLEET-X1` to `FLEET-X4`, `CAUSE-1`, `CAUSE-2` | assignment, trip, transaction, event | as in [scenarios.md](scenarios.md), section 5 | `check_history` (#769) |
| `FLEET-T3` | assignment that took effect, attributed transaction | its interval or `occurred_at` is outside its vehicle's existence `[created_at, retired)` | new |
| `MNT-WINDOW` | maintenance association | it names a window its vehicle never entered, or was recorded outside that window `[start, end)` | new |
| `TEL-CORRELATION` | observation | its trip is not a trip of its vehicle, its `assignment_id` is not the trip's, or `observed_at` is outside the trip's `[departed_at, arrived_at)` (specification 6.4) | new |
| `TEL-INGESTION` | observation | `ingested_at < observed_at` | new |
| `TEL-WINDOW` | observation | `observed_at` is outside the batch window `[start, end)` | new |
| `FLEET-T5` | observation | per vehicle and channel, first deliveries ordered by sample ordinal do not have strictly increasing `observed_at` | new |

Every interval is half-open: an assignment, a trip, a maintenance window and a batch
window exclude their end. A trip that arrives exactly at its assignment's `valid_to`
is inside it; an observation at a trip's `arrived_at` belongs to the next trip, not
to that one; a fuel purchase at `valid_to` has no assignment in force.

**Event time, not ingestion time.** Ordering rules read event time only:
`observed_at` and the sample ordinal for telemetry (FLEET-T5), `occurred_at` for
events (CAUSE-1) and transactions. A late record that arrives after later samples,
a redelivery (`delivery > 0`, flag `duplicate`) and a batch in any order are valid.
`ingested_at`, `recorded_at` and `posted_at` are checked only against the event time
of the same record (TEL-INGESTION, FLEET-T4). CAUSE-1 (from `check_history`) also requires an effect
to be stored after its cause: that is the commit order of the store's own events,
in which a cause always commits first, not the delivery order of third-party or
device records.

## 3. Unresolved is not a violation

Some associations may legitimately be unknown (specification 6.4, transactions.md
section 5). They are reported with the verdict `unresolved` and never fail a report:

| Rule | When |
|---|---|
| `UNRESOLVED-VEHICLE` | a transaction's `vehicle_id` is `null`: the source reference did not resolve. The detail counts the candidate trips; none is chosen. |
| `UNRESOLVED-TRIP` | a toll of a resolved vehicle falls into no trip (ambiguity 5; FLEET-P3 is soft) |
| `UNRESOLVED-ASSIGNMENT` | a fuel purchase of a resolved vehicle has no assignment in force at `occurred_at`, so no derived driver |

The distinction is the value: `null` is an unresolved association; an identifier
that names nothing is a dangling reference and a violation (`REF-VEHICLE`).

## 4. Precedence and completeness

One fault gives one diagnostic:

- a record with a broken reference is reported by the reference rule only; the rules
  that read through the reference (FLEET-R4, T2, T3, X4, MNT-WINDOW, the unresolved
  rules) are not evaluated for it. A trip under another tenant's assignment is
  `FLEET-R1`, not also `FLEET-R4`;
- a transaction outside its vehicle's existence is `FLEET-T3`, not also unresolved;
- a malformed record (a record rule) stops the history, existence, maintenance and
  telemetry rules for the partition, because they read typed values. The report is
  then `complete = False`, and `ok` is false.

`CAUSE-1` is reported in the partition of the tenant that owns the event's entity; a
work order or part demand belongs to the tenant of the maintenance association that
names it. An event whose entity has no tenant (an unlinked MRO record, the workload's
cursor) is outside every tenant partition and is not reported.

## 5. Intentional anomalies (#776)

A dataset may break a hard rule only as a declared, labelled anomaly (specification,
section 9). The validator classifies, it does not decide what is declared:

- a subject's **provenance flags** are the observation's own `flags`, plus any flags
  `provenance` maps to `(subject_type, subject_id)`, for example from an anomaly
  manifest;
- an `Allowance(flag, rules)` declares that a subject carrying `flag` may break
  `rules`. Its violations of those rules get the verdict `flagged`, which does not
  fail the report. A flag excuses only the rules it names: an injected anomaly that
  breaks another rule is still a violation, and a flag without an allowance excuses
  nothing.

The delivery flags of #774 (`late`, `duplicate`, `counter_reset`) need no allowance:
they break no rule.

## 6. Reports

`ValidationReport` holds the tenant, the diagnostics and `complete`. Each
`Diagnostic` has `rule`, `subject_type` (an entity type, `event` or `telemetry`),
`subject_id`, `detail`, `verdict` (`violation`, `unresolved`, `flagged`) and the
subject's `flags`; `as_row()` is a JSON-ready row. Diagnostics are ordered by subject,
rule and detail, so equal stores and batches give equal reports on every adapter and
in any delivery order. `ok` is true when the report is complete and has no violation.

The validator only reads: it never repairs, drops, reorders or writes a record, and
the caller's batch is left as given.

## 7. Workload runs (#772)

`workload_telemetry.job_telemetry(job, tenant, *, policy)` rebuilds the job's engine
(`definition.build_runtime`) at its last completed tick and generates the telemetry of
its stored trips with `engine.context.random`
(`telemetry_generation.engine_telemetry`), the source the run drew trip speeds and
durations from. `validate_job(job, *, policy)` validates every tenant of the run with
its telemetry over `[start_at, logical_time)`. Neither writes to the store.

## 8. Not in v1

- No soft-rule checks (FLEET-P1 fuel quantity, FLEET-P2 odometer): they are
  plausibility, not consistency.
- No validation of MRO's own records beyond their existence (MRO owns them).
- Events of no tenant are not checked by any partition (section 4).
- The validator itself does not read the #776 row marks (`anomalies` column): the
  export maps them to provenance flags and allowances
  (`anomaly_validation`, [export.md](export.md) section 6, #777).
