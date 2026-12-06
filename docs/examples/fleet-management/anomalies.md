# Fleet declared anomalies: profiles, variants and provenance (v1)

- **Status:** Implemented over in-memory reference sets of telemetry observations and
  fuel and toll transactions. The export ([export.md](export.md), #777) writes the
  variants and ledgers and carries the manifest fragment of section 6.
- **Issue:** #776 (child of #760, under the #758 umbrella)
- **Code:** `src/sose/examples/fleet_management/` (`anomalies.py`: kinds, scopes,
  rates, plan, fingerprint; `anomaly_records.py`: the clean reference set;
  `anomaly_variants.py`: selection, application, ledger, variants), and
  `config.ANOMALY_KINDS`
- **Builds on:** the [specification](specification.md) (sections 9 and 11), the
  [dataset contract](dataset.md) (#770, sections 2 and 3), the
  [transactions](transactions.md) (#767) and the [telemetry](telemetry.md) (#774)
- **Tests:** `tests/unit/sose/examples/fleet_management/test_fleet_anomalies.py`

A declared anomaly is an imperfection a heterogeneous source introduces into records
Fleet receives: a late delivery, a redelivery, a record never delivered, a vehicle
reference that does not resolve or resolves to the wrong vehicle, a later reversal or
correction. Fleet generates them as **corrupted variants of a clean reference set**:
the reference set is never changed, every variant is a copy, and every deviation is
declared. A record that violates an invariant of the specification (section 9) does
so only as a declared anomaly; an undeclared violation is a generator bug.

## 1. Reference set and variants

- A `ReferenceRecord` is one generated record: its exported row (read-only), its
  type, its key, its tenant, its reporting source, its vehicle, its event time and its
  ingestion time. `observation_record` builds one from a telemetry observation,
  `transaction_record` from a fuel or toll transaction, and `transaction_records`
  reads a tenant's stored transactions (read only).
- The key is unique in a reference set: the record id, and for telemetry
  `<observation_id>#<delivery>`, since a #774 redelivery keeps its `observation_id`.
- A `ReferenceSet` keeps its records in their given order. `sha256()` is the SHA-256
  of its canonical JSON rows (`encode_row`, one per line).
- `generate_variant(reference, plan, source)` returns an `AnomalyVariant`: new rows
  (deep copies) and a ledger. `profile_variants` returns one variant per profile,
  applied alone; `config_variants(config, reference)` returns those of
  `config.anomalies` and the combined variant, from `config.seed`.
- No function here writes to a store, to the canonical export or to the reference
  rows; the canonical mode is unchanged.

The telemetry delivery behaviours of `TelemetryPolicy` (#774: latency, gaps, late
delivery, duplicates, counter resets) are how the feed itself is modelled and belong
to the reference set, with their own flags. The profiles here are separate
corruptions of that set, drawn from another stream, and declared in their own column.

## 2. Kinds

`config.ANOMALY_KINDS` holds six kinds. `config.ANOMALY_KIND_ORDER` is the order in
which they apply to one record.

| Kind | Effect on the variant | Rule (`rule` of the mark) | Parameters |
|---|---|---|---|
| `absence` | the record is not delivered: no row | `absence.not_delivered` | — |
| `association_ambiguity` | the vehicle reference does not resolve: `vehicle_id` is `null`; the ledger lists the candidates, the true vehicle among them, all of the tenant | `association_ambiguity.unresolved` | `candidates` (at least 2, at most the tenant's vehicles) |
| `resolution_inconsistency` | the reference resolves to another vehicle of the same tenant | `resolution_inconsistency.reassigned` | — |
| `delay` | the record is ingested later: its ingestion instant moves by `max(1 µs, U × max_delay)`; its event time is kept | `delay.ingested_later` | `max_delay` |
| `duplication` | the delivered record is delivered again, after its own (possibly delayed) delivery, by `max(1 µs, U × max_delay)`; the copy keeps the record id (a redelivery, TX-5) | `duplication.redelivered` | `max_delay` |
| `revision` | the source supersedes the record later with a new record: a `reversal` (probability `reversal_share`) or a `correction` whose amount is scaled by a factor in `[1 − max_adjustment, 1 + max_adjustment]` and never equal | `revision.reversal`, `revision.correction` | `max_delay`, `reversal_share`, `max_adjustment` |

The ingestion instant is `ingested_at` for telemetry and `created_at` for a
transaction (`transactions.md`, section 2). A revision record follows
`transactions.md` section 3: new `external_id` `<external_id>~<profile_id>`, identity
from the transaction recipe, `supersedes` the original, reported `max(1 µs, U ×
max_delay)` after it, ingested at or after both that instant and the original's
delivery; a reversal keeps the amount and occurs when it is reported, a correction
keeps `occurred_at`. Defaults of `plan_from_config`: `max_delay` 2 h (`delay`),
1 h (`duplication`), 1 day (`revision`); `reversal_share` 0.5; `max_adjustment`
0.2; `candidates` 2. They are assumed and synthetic, like the #773 parameters.

## 3. Eligibility

A profile only selects a record its kind can corrupt without breaking another record:

| Kind | Eligible records |
|---|---|
| `absence` | a record no other reference record supersedes (else a successor would reference a missing record) |
| `association_ambiguity`, `resolution_inconsistency` | a fuel or toll transaction with a resolved vehicle, in a tenant whose records reference at least one other vehicle. Telemetry is never eligible: its device reports the vehicle. |
| `delay`, `duplication` | every record |
| `revision` | a fuel or toll transaction that is not `declined` or a `reversal` (TX-3) and that no reference record supersedes yet |

## 4. Profiles, scopes, rates and selection

An `AnomalyProfile` has an id, a kind, a rate, a scope, rate overrides and the
parameters of its kind. An `AnomalyScope` restricts records by tenants, sources,
entities (vehicles), record types and an event-time period `[start, end)`; an empty
set means any. The source of a transaction is its issuer or operator, that of a
telemetry observation `telemetry:<channel>`. A `ScopedRate` overrides the rate inside
its scope; the first matching override wins, and rate `0` excludes. A record outside
the profile's scope is never selected.

An `AnomalyPlan` holds the enabled profiles: unique ids and at most one profile per
kind, so the interaction of section 5 is a fixed table. A per-tenant, per-source,
per-entity or per-period rate is an override, not a second profile.
`plan_from_config` maps the configuration's `anomalies` (kind to rate, dataset
contract section 2) to one dataset-wide profile per kind, named after the kind.

Selection: a profile selects an eligible record in its scope when

```text
CounterRandomSource(seed).bernoulli(rate, stream="anomaly", entity_id=<record key>,
                                    mechanism="<profile_id>:select")
```

holds. Every other draw of a profile uses the same stream and key with its own
mechanism: `<profile_id>:delay`, `:redelivery`, `:report`, `:kind`, `:adjustment`,
and `:candidate` or `:reassign` with the key suffixed by `|<vehicle_id>` to rank the
tenant's other vehicles. So a selection depends on the seed, the profile id and the
record key only: adding, removing or reordering another profile, another record or
another tenant never changes it, and the same seed and plan give the same variant.
Renaming a profile is a new stream. The `anomaly` stream is separate from the
`telemetry` stream of #774 and from every other Fleet stream (dataset contract,
section 3).

## 5. Interaction

Each record's selected profiles apply in `ANOMALY_KIND_ORDER`. Two kinds suppress
others selected for the same record:

| Applied kind | Suppresses | Why |
|---|---|---|
| `absence` | every other kind | an undelivered record is not delayed, redelivered or superseded |
| `association_ambiguity` | `resolution_inconsistency` | an unresolved reference cannot resolve to another vehicle |

A suppressed selection stays in the ledger with status `suppressed`, rule
`<kind>.suppressed` and `suppressed_by`. Otherwise effects compose: a redelivery
copies the record as delivered (association and delay included) and arrives after
the delayed delivery; a revision is built from the source's reference record and is
ingested after the delivered original.

## 6. Provenance, ledger and manifest

- **Row marks.** Every variant row has the column `anomalies`: one mark per applied
  profile that changed or added the row, each with `anomaly_id`, `profile_id`,
  `kind`, `rule` and `original_record_id`. An untouched row has an empty list and
  otherwise equals its reference row. A redelivery carries the marks of its
  original plus its `duplication` mark; a revision record carries its `revision`
  mark. `anomaly_id = deterministic_id("sose.fleet.anomaly", profile_id, record key)`.
- **Ledger.** `AnomalyVariant.ledger` has one `AnomalyEntry` per selection: the mark,
  the record type and key, the tenant, `status` (`applied` or `suppressed`),
  `suppressed_by` and `details` (the delay, the original and assigned values, the
  candidates, the revision record and kind). An absent record has no row; its ledger
  entry is how a consumer knows. `summary()` counts applied and suppressed
  selections per profile.
- **Manifest fragment.** `plan.describe()` records each profile's id, kind, rate,
  scope, overrides and only its kind's parameters; `fingerprint(plan)` is the SHA-256
  of its canonical JSON. `anomaly_manifest(reference, plan, seed, variants)` adds the
  seed, the reference digest and, per variant, its name, plan fingerprint, profiles,
  row count, SHA-256 and summary. The export (#777) places it in the Fleet manifest as
  `anomaly_manifest`.

A consumer, such as the consistency checks of #775, never guesses: a row with marks
is an intentional anomaly of the profiles named, a row without marks must satisfy
every hard invariant, and an absent record is in the ledger.

## 7. Evidence and limits

The tests check, among others: that equal seeds and plans give equal variants; that
a selection does not change when another profile is added, and differs from what a
shared stream, a stream keyed by the tenant or a stream keyed by the position would
select; that the reference bytes and a store read from are unchanged; that each kind
does what section 2 states and not a plausible variant of it; that configured rates,
overridden per tenant, hold on 4 000 records within four standard deviations; that
absence and ambiguity suppress as section 5 states; that every deviation from the
reference is declared; and that every transaction row of a variant still passes
`validate_transaction`, references only vehicles of its tenant and supersedes only
delivered records.

Not in v1:

- no double posting under a new `external_id` (TX-6); `duplication` is a redelivery;
- no anomaly of trips, assignments or vehicle lifecycles: only received records
  (telemetry and transactions) are corrupted;
- no association anomaly of telemetry (its trip and assignment are derived columns);
- the export of variants is [export.md](export.md) (#777), and their validation with
  the marks as validator flags is its section 6 (#775).
