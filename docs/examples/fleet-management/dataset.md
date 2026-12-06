# Fleet dataset contract: configuration, identity and manifest (v1)

- **Status:** Contract v1.1. Typed models and validation exist. The population
  generator exists ([population.md](population.md), #771); the export of a workload
  run is [export.md](export.md) (#777), which adds the 1.1 fields.
- **Issue:** #770 (first child of #760, under the #758 umbrella)
- **Typed models:** `src/sose/examples/fleet_management/` (`config.py`, `identity.py`,
  `dataset.py`)
- **Fixtures:** [`dataset-v1/`](dataset-v1/)
- **Builds on:** the [canonical export contract](../../architecture/canonical-export-contract.md)
  ([ADR-0013](../../architecture/decisions/adr-0013-canonical-export-contract.md),
  [TRD-0008](../../technical/requirements/trd-0008-canonical-export-contract.md)) and
  workload mode ([ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md),
  [TRD-0007](../../technical/requirements/trd-0007-seeded-domain-workload-mode.md)).
- **Domain vocabulary:** [specification.md](specification.md) (#762)

This contract fixes how a synthetic Fleet dataset is configured, how it and its parts
are identified, and what its manifest records. It reuses the canonical export for
everything an export already defines: run identity, dataset and batch identity,
schemas, column roles, file format, layout, hashes, idempotency and evolution. Fleet
adds one configuration model, three identity recipes and one manifest that groups the
exports of a dataset. Section 7 lists each extension.

Later issues build on it: population (#771), workload integration (#772), quantity
distributions (#773), telemetry (#774), consistency checks (#775), anomalies (#776),
export (#777, [export.md](export.md)) and reproducibility (#778,
[reproducibility.md](reproducibility.md)). None of them is
implemented here.

## 1. Terms

| Term | Meaning |
|---|---|
| Fleet dataset | Everything generated from one resolved configuration. Identified by `fleet_dataset_id`. |
| Shard | One SOSE job that generates part of a Fleet dataset. v1 generates one shard (shard 0); the recipe already carries the shard index. |
| Run | The canonical export's run: the history of one job (export contract, section 2). One shard is one run. |
| Export | One canonical export of one run at one cut, with its own `manifest.json`. |
| Export dataset | One logical table of an export (for example `entity.fleet_vehicle`). Called "dataset" in the export contract; called "export dataset" here to avoid a clash with "Fleet dataset". |
| Profile | A named set of scale values. |

## 2. Configuration

`FleetDatasetConfig` (`config.py`) is a strict Pydantic model: unknown fields are
refused and the model is frozen. `load_fleet_config(mapping)` validates a mapping and
raises `FleetConfigError`, whose message names every invalid field.

| Field | Type, default | Rule | Class |
|---|---|---|---|
| `version` | `1` | Configuration format version. Only `1`. | contract |
| `generator_version` | integer, `1` | Must equal the generator version of this release, or loading fails. | process |
| `schema_version` | `"MAJOR.MINOR"`, `"1.0"` | Version of the Fleet vocabulary and export-dataset catalog. Must equal this release's. | process |
| `seed` | integer, required | Root seed, `0 <= seed < 2^63`. No default, so a dataset never depends on an implicit seed. | process |
| `start_at` | aware datetime, `2026-01-05T00:00:00Z` | Start of the logical horizon. A naive datetime is refused. Normalized to UTC. | process |
| `profile` | `test`, `small` or `reference_300`; `test` | Fills the scale fields left out. An unknown name fails. | scale |
| `duration` | duration, from the profile | Horizon `[start_at, start_at + duration)`. `0 < duration <= 366 days`. | scale |
| `population` | from the profile | `tenants` (1 to 100 000), `fleets_per_tenant` (1 to 1 000), `vehicles_per_fleet` and `drivers_per_fleet` (1 to 100 000); at most 1 000 000 vehicles in total. The `*_per_*` values are means. Optional `tenant_skew` (0 to 4, default 0, #771): Zipf exponent of tenant size ([population.md](population.md)); the canonical JSON omits it while it is 0. | scale |
| `telemetry.sample_interval` | duration, from the profile | At least 1 second and shorter than `duration`. | scale |
| `anomalies` | mapping name to rate in `(0, 1]`, empty | Every name must be a known anomaly kind: `absence`, `association_ambiguity`, `resolution_inconsistency`, `delay`, `duplication` or `revision` ([anomalies.md](anomalies.md), #776). Each enabled kind is one dataset-wide profile with default parameters. | process |

The generator (#772) maps the configuration onto the domain's `DomainConfig`
(`start_at`, `random_seed = seed`). TRD-0007 then resolves the workload seed from
`random_seed` at job initialization and stores it in `workload_json`. Fleet adds no
second seed path.

### 2.1 Profiles

| Profile | Tenants | Fleets per tenant | Vehicles per fleet | Drivers per fleet | Sample interval | Duration |
|---|---|---|---|---|---|---|
| `test` | 1 | 1 | 2 | 2 | 15 min | 1 day |
| `small` | 5 | 2 | 10 | 12 | 5 min | 7 days |
| `reference_300` | 300 | 2 | 25 | 30 | 1 min | 1 day |

`reference_300` is the 300-customer preset of #758. With one sample per vehicle per
minute it reports 21.6 million samples per telemetry channel per day (15 000 vehicles
times 1 440 minutes).

Rules:

1. A profile is a `ScaleProfile`: horizon length, population and telemetry density.
   That model has no other field, so a profile cannot set the seed, the versions, the
   anomalies or any process parameter. `FleetDatasetConfig.process_parameters()`
   returns everything except scale, and it is equal for two configurations that
   differ only in scale.
2. An explicit scale field overrides the profile. A configuration may name `small`
   and set its own `population`.
3. The validated configuration holds the resolved scale values. Its hash, and so the
   dataset identity, never depends on the profile table of a later release.
4. Scale never changes a StateChart, a transition weight, an invariant or the meaning
   of a record. Processes behave the same in a 2-vehicle and a 15 000-vehicle dataset;
   only the number of cases and samples changes.

## 3. Randomness

Fleet adds no random-number generator. Every draw goes through
`sose.core.randomness`:

- `CounterRandomSource` keyed by stream, entity identity, mechanism and draw index,
  as TRD-0007 section 6 specifies for workload draws.
- Fleet streams are named by responsibility (population, assignment, trip, telemetry,
  fuel, toll, anomaly). Each issue that adds a stream states its name and keys.
- Process-global randomness (`random.random()`, an unseeded `Random()`, NumPy's global
  state) is forbidden.
- The manifest records `rng_mode: "counter"`.

## 4. Identity

All identities are `deterministic_id` (`src/sose/core/identity.py`) over logical
parts only. Implemented in `identity.py`.

| Identity | Recipe | Defined by |
|---|---|---|
| `config_sha256` | SHA-256 of the canonical JSON of the validated configuration: sorted keys, `,` and `:` separators, UTF-8 (the export contract's row encoding, `sose.export.encode_row`). | Fleet |
| `fleet_dataset_id` | `deterministic_id("sose.fleet.dataset", 1, config_sha256)`; `1` is the Fleet contract major. | Fleet |
| `job_id` | `deterministic_id("sose.fleet.job", fleet_dataset_id, shard)` | Fleet |
| `run_id` | `deterministic_id("sose.export.run", store_namespace, job_id, "fleet_management")`, the export recipe unchanged. | export contract |
| `export_id`, `dataset_id`, `batch_id` | export contract, section 4, unchanged. | export contract |
| `tenant_id` | `deterministic_id("sose.fleet.tenant", fleet_dataset_id, tenant_index)`, `tenant_index` 0-based. | Fleet |
| `fleet_id` | `deterministic_id("sose.fleet.fleet", tenant_id, fleet_ordinal)`, ordinal 0-based within the tenant. | #771 |
| `vehicle_id` | `deterministic_id("sose.fleet.vehicle", tenant_id, vehicle_ordinal)`, ordinal 0-based over the tenant, not the fleet. | #771 |
| `driver_id` | `deterministic_id("sose.fleet.driver", tenant_id, driver_ordinal)`, ordinal 0-based over the tenant. | #771 |
| `assignment_id` | `deterministic_id("sose.fleet.assignment", tenant_id, assignment_ordinal)`, ordinal 0-based over the tenant. | #764 |
| other entities | scoped by their parent, fixed by the issue that adds them (specification, section 8.1). | #766 and later |

Rules:

1. The configuration holds the seed and both versions, so a change of seed, generator
   version, schema version, scale or anomalies is a new `fleet_dataset_id`. Equal
   configurations give equal identities on any machine.
2. A tenant identity depends on the dataset, not on the shard, so resharding never
   renames a tenant.
3. The owner of a job is its `job_id` (export contract, section 2). TRD-0007 case
   identities include the owner, so two shards never collide in one store.
4. The recipe kinds `sose.fleet.dataset`, `sose.fleet.job`, `sose.fleet.tenant`,
   `sose.fleet.fleet`, `sose.fleet.vehicle` and `sose.fleet.driver` are never renamed
   (ADR-0011, item 5). Changing a recipe is a Fleet contract major.

## 5. Manifest

Each Fleet dataset has one `fleet_manifest.json`. `dataset.py` builds
(`build_fleet_manifest`), parses (`parse_fleet_manifest`) and verifies
(`verify_fleet_dataset`) it. Contract 1.1 (#777) adds optional fields, written by the
export of a workload run: `records`, `telemetry`, `anomaly_manifest`, `validation` and
`partitioning` ([export.md](export.md), section 6). A manifest without them is 1.0.

| Field | Meaning |
|---|---|
| `contract` | Always `"sose.fleet_dataset"`. |
| `contract_version` | `"MAJOR.MINOR"`; v1 is `"1.0"`. |
| `fleet_dataset_id` | Section 4. Recomputed on parse. |
| `seed` | Root seed. Must equal `config.seed`. |
| `schema_version` | Must equal `config.schema_version`. |
| `generator` | `name` (`"sose.examples.fleet_management"`), `version` (equal to `config.generator_version`), `rng_mode` (`"counter"`). |
| `config` | The validated configuration, resolved scale included. |
| `config_sha256` | Section 4. Recomputed on parse. |
| `anomalies` | Sorted names of the enabled anomalies. Must equal the keys of `config.anomalies`. |
| `producer` | `name` and `version` of the SOSE release. Operational, as in the export manifest. |
| `exports[]` | One entry per shard, in shard order `0..N-1`: `shard`, `store_namespace`, `job_id`, `run_id`, `export_id`, `next_tick`, `path`, `manifest_sha256`. |
| `counts` | Total rows per export-dataset name over all exports. |

What identifies what:

- seed, versions and configuration: `seed`, `generator`, `schema_version`, `config`,
  `config_sha256`;
- schemas: each export manifest's `datasets[].columns`, `schema_version` and `row_key`;
- files and partitions: each export manifest's `datasets[].path`, under its
  `run_id=<run_id>/next_tick=<next_tick>/` partition;
- hashes: `manifest_sha256` pins each export manifest, which pins each file by
  `content_sha256`.

Verification (`verify_fleet_dataset`) reads each export manifest, checks its hash,
parses it with `sose.export.parse_manifest`, checks that it belongs to the shard
(namespace, job, owner, domain `fleet_management`, `export_id`, `next_tick`),
validates every dataset file with `sose.export.validate_dataset_file`, and checks
`counts` against the row counts.

The manifest has no wall-clock field; parsing refuses the field names the export
contract forbids (`exported_at`, `generated_at`, and so on). Two generations of equal
configurations at the same cut have equal manifests, except `producer.version`.

### 5.1 Layout

```text
<sink root>/sose_fleet/v1/fleet_dataset_id=<fleet_dataset_id>/
    fleet_manifest.json
    sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/
        manifest.json
        <export dataset name>.jsonl
```

Each export directory is the export contract's layout (section 7), placed under the
Fleet dataset directory. Paths in `fleet_manifest.json` are relative to it.
`fleet_manifest.json` is written after every export manifest and is the commit marker
of the Fleet dataset. A reader ignores a Fleet dataset directory with no
`fleet_manifest.json`.

## 6. Evolution

Versions follow the export contract's rule (section 9). A minor version may only add
an optional manifest field, a profile, an anomaly kind, or an optional configuration
field that the canonical JSON omits while it holds its default (`population.tenant_skew`,
#771, is one). None of these changes the hash of an existing configuration. Anything
else is a major version: adding, removing or renaming any other configuration field
(the resolved configuration is hashed with its defaults, so such a field would change
every `fleet_dataset_id`), removing or renaming
a manifest field, changing a rule of section 2, or changing an identity recipe. Each
export keeps its own `contract_version` and dataset `schema_version`.

## 7. Where Fleet extends the canonical export

1. **Grouping.** The export contract describes one run at one cut. A Fleet dataset
   groups the exports of its shards under `fleet_manifest.json`.
2. **Generation provenance.** The export manifest identifies a run by its job and
   configuration hashes. The Fleet manifest adds the seed, generator version, Fleet
   schema version, resolved configuration, profile and enabled anomalies.
3. **Identity recipes.** `sose.fleet.dataset`, `sose.fleet.job` and
   `sose.fleet.tenant` are new kinds. `run_id`, `export_id`, `dataset_id` and
   `batch_id` are reused unchanged, with `domain_name = "fleet_management"`.
4. **Telemetry and transactions.** The export contract v1 has the kinds `entity`,
   `state_entry`, `resource_interval` and `job_trigger`. Whether telemetry
   observations and fuel and toll transactions export as entity datasets or need a
   new export kind (a minor change of the export contract) was decided by #777:
   transactions are canonical entity datasets, telemetry and the anomaly variants are
   Fleet record tables listed in the manifest's 1.1 `records` field
   ([export.md](export.md), section 4). #774 fixed what it starts from: telemetry is not persisted as entities but
   regenerated deterministically from the stored trips and the seed, as a stream of
   JSON-ready rows ([telemetry.md](telemetry.md), section 8).

Fleet changes nothing in `src/sose/export/` and nothing in canonical mode.

## 8. Out of scope

- No metric, KPI, analytical schema or Medallion layer.
- No workload wiring, telemetry or export producer here: they are #772 to #777
  ([export.md](export.md) for the export). The population (#771) is described in
  [population.md](population.md).
- No new `WorkloadSpec`, arrival process or random-number generator.

## 9. Fixtures and evidence

[`dataset-v1/`](dataset-v1/) holds `config.json` (the `test` profile with seed 7),
the `fleet_manifest.json` of that configuration, and one export with one illustrative
export dataset, `entity.fleet_vehicle`, of two rows. The row values and the export
dataset's columns are hand-written and illustrative. #763 fixed the entity attributes
([entities.md](entities.md)); The real columns are the export's
([export.md](export.md), #777); the fixture is unchanged. The identities,
`config_sha256` and every hash are real.

`tests/unit/sose/examples/fleet_management/test_fleet_dataset_contract.py` recomputes
them, verifies the fixture end to end, and checks the validation rules of this
document.
