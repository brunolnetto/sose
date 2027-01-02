# Dataset bindings manifest (v1)

- **Status:** Accepted with #753 (fourth child of #749)
- **Date:** 2026-12-06
- **Builds on:** [canonical-export-contract.md](canonical-export-contract.md) (ADR-0013,
  [TRD-0008](../technical/requirements/trd-0008-canonical-export-contract.md) §3.5)
- **Consumer:** `meta_metrics` ([metric-catalog-derivation.md](metric-catalog-derivation.md), #704)
- **Code:** `src/sose/export/registry/` (semantic registry data and its JSON Schemas),
  `src/sose/export/semantics.py` (loader and compatibility checks),
  `src/sose/export/bindings.py` (build and check),
  `src/sose/sinks/canonical_export/bindings.py` (files and CLI)
- **Example:** [`examples/dataset-bindings/v1/bindings.json`](examples/dataset-bindings/v1/bindings.json),
  built from the [`canonical-export/v1`](examples/canonical-export/v1/) fixtures
- **ODCS contracts:** section 7 (#1031, ADR-0023 decision 3), example in
  [`examples/odcs-contracts/v1/`](examples/odcs-contracts/v1/)

A catalog that registers SOSE datasets needs to know what each column means, not
only its name and type. The bindings manifest gives it that, for one published
export, without restating the export's schema and without SOSE touching the catalog.

## 1. One schema source

The export's `manifest.json` stays the only schema: dataset names, versions, row
keys and every column's `type`, `nullable`, `role`, `source` and `derivation`. The
bindings manifest is **derived** from it:

- `build_bindings(manifest, manifest_sha256=..., declared=...)` copies each column's
  declaration from the export manifest and adds its meaning from the semantic
  registry (`sose.export.semantics.SEMANTICS`, keyed by dataset kind and schema
  major, loaded from the registry files of section 1.1) or, for an entity attribute, from the domain's `export_attributes`.
  A declaration with `emit="when_observed"` (#1041) binds its column only in an
  export that has the column; an export without it has no binding for it, so the
  document of a run without the opt-in feature is unchanged.
- The registry holds meanings, value kinds and fidelities only. It never declares a
  type, role or nullability; it is checked against the export's declarations.
- `check_bindings(document, manifest_raw, files)` rebuilds the document from the
  published export and fails on the first field that differs, after checking every
  dataset file against the manifest (`validate_dataset_file`).

### 1.1 The registry files (#1032, ADR-0023 decision 7)

The registry is declarative data shipped in the package, not Python literals:

- `src/sose/export/registry/<kind>.v<major>.json`: one file per dataset kind and
  schema major. It holds `kind`, `schema_major`, `describes`, `grain`, `absent_when`
  (omitted for a kind present at every cut), `attribute_columns` (entity only),
  `money_columns` (each `money_minor` column's currency and exponent columns) and
  `columns`: per column its `semantic_id`, `value_kind`, `fidelity`, `meaning` and,
  unless `exact`, its `note`. Each file is self-contained: the shared `run_id` and
  `batch_id` bindings are repeated in each one.
- `src/sose/export/registry/gaps.json`: the gaps, in document order, and their
  tracking issue.
- `kind.schema.json` and `gaps.schema.json` (JSON Schema 2020-12) sit beside them. The
  tests validate every file against them; their value-kind and fidelity
  enumerations must equal `VALUE_KINDS` and `FIDELITIES`. An unknown value kind,
  fidelity or key fails there, not at import: the loader needs no `jsonschema`.

`semantics.py` reads the files through `importlib.resources`, checks that each file's
name matches its kind and major, and keeps the compatibility checks against the
export manifest. The ODCS generator (section 7) reads the same registry: its
`money_columns` come from the kind files, everything else from the bindings document.
A new dataset kind is one new file (plus its gaps, if it has any).

The bindings document is written **outside** the export partition. The partition's
files and its commit marker are unchanged, so export bytes and the #702 guard are
unaffected.

## 2. Document

```text
contract            "sose.dataset_bindings"
contract_version    "1.0"
export              contract, contract_version, export_id, manifest_sha256, producer
run                 copy of the export manifest's run (run_id, store_namespace, job_id,
                    owner_id, domain_name, config_revision, config_sha256,
                    workload_sha256, organization)
cut                 next_tick, logical_time
time_basis          "sose_logical_time": every timestamp is SOSE logical time
datasets[]          one per dataset of the export, in manifest order
absent_datasets[]   dataset kinds this release produces that the export does not hold,
                    with the reason; a kind newer than the export's contract_version
                    (posting_entry in a 1.2 export) is not listed
gaps[]              quantities with no column at all, each "missing", with an optional
                    labelled proxy
```

Each `datasets[]` entry:

| Field | Meaning |
|---|---|
| `dataset_id`, `batch_id`, `path`, `row_count`, `content_sha256` | From the export manifest. |
| `name`, `kind`, `entity_type`, `schema_version`, `row_key` | From the export manifest. |
| `family` | `<name>@<schema major>`. Datasets of one family from different runs share a meaning, never rows: every row carries `run_id`. Families of different majors are not interchangeable. |
| `domain` | The run's `domain_name`, the owner of the semantics. |
| `describes`, `grain` | What one row is (`entity`, `state_entry`, `resource_request`, `resource_grant`, `job_trigger`, `posting_line`) and the row grain in words. |
| `schema_sha256` | SHA-256 of the canonical JSON (export row encoding) of `name`, `kind`, `entity_type`, `schema_version`, `row_key`, `columns` as the export manifest declares them. |
| `bindings[]` | One per column, in column order. |

Each binding:

| Field | Meaning |
|---|---|
| `column`, `type`, `nullable`, `role`, `source`, `derivation` | The export manifest's declaration of the column. |
| `semantic_id` | Stable SOSE identifier of the quantity, such as `sose.state_entry.entered_at`. Entity attributes use `sose.entity.attribute` with the `attribute` object. |
| `value_kind` | `identifier`, `category`, `text`, `timestamp`, `count`, `ordinal`, `quantity`, `money_minor` (an integer amount in minor units; its currency is another column, #1033), `flag` or `document`. Each kind admits only some column types. |
| `fidelity` | `exact`, `assumed`, `proxy` or `missing` (section 3). |
| `meaning` | What the value is, in words. |
| `note` | Required unless `exact`: the assumption, the stand-in, or why the value is missing. |
| `attribute` | `null`, or `domain`, `entity_type`, `name`, and whether the domain declared the attribute's type, meaning and value kind. |

## 3. Fidelity

| Fidelity | Meaning | Rule the check enforces |
|---|---|---|
| `exact` | The column holds the named quantity, copied or derived by its declared rule. | Never on a `projected` column. |
| `assumed` | The value rests on a stated assumption. | `note` required. |
| `proxy` | A nearby quantity standing in for the named one. | `note` required. |
| `missing` | The column exists but SOSE does not persist the value. | Column nullable; every row null. |

v1 marks:

- `resource_interval.interval_start` **assumed**: occupancy is assumed to start at the
  grant (`acquired_at`).
- `resource_interval.interval_end` **missing**: that dataset shows the queue at
  the cut and the queue deletes a reservation on release. The effective release is
  `resource_occupancy.released_at` (#838).
- `resource_occupancy.released_at` and `interval_end` **assumed**: the release is
  recorded at the logical time of its release intent, also when restart recovery
  finishes it. `interval_start` is **assumed** as in `resource_interval`.
- `release_requested_at` is exact *as a release intent*; its note says it is never
  the effective release, and the `sose.resource.released_at` gap says it is not a
  proxy of it.
- `capacity`, `priority`, `requested_at` are exact with notes: capacity is
  store-wide. In `resource_interval`, priority and request time are null once a
  request is granted. `resource_occupancy` keeps them for granted requests, null
  only for a grant recorded before the history existed.
- An entity attribute the domain does not declare is **assumed**: its type was
  inferred from the values at this cut. Its meaning is reported as not declared
  (`meaning_declared: false`); a consumer must get it from the domain owner rather
  than guess it from the name.

Gaps (`gaps[]`, all `missing`, tracked by #838): initial state entry time (proxy
`entity.created_at`, labelled), state exit time, a trigger's scheduled or wall-clock
time (proxy `job_trigger.logical_time`, labelled), failed or active triggers. The
effective release time and the request time of a granted request left this list in
#838: `resource_occupancy` carries them. Preemption left it in #909:
`resource_preemption` carries it. TRD-0008 section 3.4
records the decision on each remaining gap.

## 4. Registering in the catalog (consumer side)

The catalog's ingestion contract is not versioned in this repository. These are
**assumptions** about the `dataset` and `attribute_binding` objects named by #704,
to be confirmed with the consumer. SOSE implements none of them and never connects
to the catalog.

- **Assumption A.** A catalog `dataset` row needs a stable identifier, a physical
  location, a grain or entity, and a version. Use `family` (or `dataset_id` when the
  catalog registers one dataset per run), `path` under the export partition,
  `describes`/`grain`/`entity_type`, and `schema_version` with `schema_sha256`.
- **Assumption B.** A catalog `attribute_binding` row maps a catalog semantic
  attribute to a dataset column. Choose the column by `semantic_id` (and, for
  attributes, `attribute.domain`/`entity_type`/`name`), never by column name.
  Carry `fidelity` and `note` with the binding; bind a `proxy` or `assumed` column
  only to a catalog attribute flagged as such, and never bind a `missing` one.
- **Assumption C.** The catalog keeps provenance: `run.run_id`, `run.owner_id`,
  `run.config_sha256`, `run.workload_sha256` and `export.export_id`. Rows of
  different runs are told apart by `run_id`.
- Before registering, run the check (`sose check-bindings --bindings FILE --export
  PARTITION`, or `check_published_bindings`). It needs only the files.
- A metric's formula stays in the catalog. A binding is not evidence that a metric is
  computable or informative.

## 5. Versioning

`contract_version` is `MAJOR.MINOR`. A minor version may add document fields,
semantics for a new dataset kind or schema major, a gap, or a binding for a column a
minor export schema added. Anything else is a major version: changing a
`semantic_id`, `value_kind` or `meaning` of an existing binding, raising a fidelity
(for example `assumed` to `exact`), or removing a gap. A new export schema major has
no bindings until the registry gains a file for it; `build_bindings` refuses it.

## 6. Producing it

```bash
sose export --config sose.toml --output out/ --bindings out/bindings.json
sose check-bindings --bindings out/bindings.json \
    --export out/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/
```

In Python: `write_bindings(partition, output, job.definition.export_attributes)` and
`check_published_bindings(bindings, partition)` from `sose.sinks.canonical_export`.

## 7. ODCS v3 contracts (#1031)

ADR-0023 makes an Open Data Contract Standard (ODCS) v3 document the source
declaration of each exported dataset for the OLAP repository (dbt on DuckDB). SOSE
derives one contract per dataset from the export's `manifest.json` and this bindings
manifest. A contract is never a second schema source.

- **Code:** `src/sose/export/contracts.py` (`build_contracts`, `check_contracts`),
  `src/sose/sinks/canonical_export/contracts.py` (files and CLI).
- **Example:** [`examples/odcs-contracts/v1/`](examples/odcs-contracts/v1/), one
  `<dataset name>.odcs.yaml` per dataset of the `canonical-export/v1` fixtures. A test
  rebuilds them byte for byte.
- **ODCS version:** pinned in the envelope as `apiVersion: v3.2.0`
  (`sose.export.ODCS_API_VERSION`). The tests validate every generated contract offline
  against the official ODCS v3.2.0 JSON Schema, vendored unmodified with its Apache-2.0
  license under `tests/fixtures/odcs/v3.2.0/`.

### Mapping

| ODCS field | Value | From |
|---|---|---|
| `apiVersion`, `kind` | `v3.2.0`, `DataContract` | fixed |
| `id`, `name`, `version` | `dataset_id`, dataset `name`, `schema_version` | manifest |
| `status`, `domain`, `tags` | `active`, the run's `domain_name`, `[sose, sose.canonical_export, <kind>]` | manifest |
| `description` | `purpose` (what a row describes and its grain), `usage` (the reading rules below), `limitations` (time basis; the `missing` columns, if any) | bindings |
| `schema[0]` | one object: `name`, `physicalName` (`<name>.jsonl`), `physicalType: file`, `logicalType: object`, `dataGranularityDescription` (grain) | manifest, bindings |
| `schema[0].properties[]` | one per column, in column order | manifest |
| `customProperties` (top level) | generator and its version, export contract and version, `exportId`, `manifestSha256`, bindings contract and version, `runId`, `jobId`, `ownerId`, `nextTick`, `logicalTime`, `timeBasis` | manifest, bindings |
| `schema[0].customProperties` | `kind`, `entityType`, `family`, `describes`, `rowKey`, `schemaSha256`, `fileFormat: jsonl` | manifest, bindings |

Each property:

| ODCS field | Value | From |
|---|---|---|
| `name`, `physicalName` | the column name | manifest |
| `physicalType` | the export column `type` | manifest |
| `logicalType` | `string`, `integer`, `number`, `boolean`, `timestamp` (with `logicalTypeOptions.timezone: true`). A `json` column has none: it holds an object or an array, and ODCS has no union type. | manifest |
| `required` | `not nullable` | manifest |
| `primaryKey`, `primaryKeyPosition` | set on each `row_key` column, positions from 1 | manifest |
| `description` | `meaning` | bindings |
| `tags` | `["fidelity:<fidelity>"]` | bindings |
| `customProperties` | `semanticId`, `valueKind`, `fidelity`, `fidelityNote` (unless `exact`), `consumable`, `currencyColumn`, `exponentColumn` and `scale` (money columns only, #1033), `role`, `source`, `derivation` (if any), `attribute` (entity attributes) | manifest, bindings |

Every custom property carries `vendor: sose`.

### Refusing a missing column

A column whose fidelity is `missing` has `consumable: false`, the tag
`fidelity:missing`, `required: false`, and is named in the contract's
`description.limitations`. ADR-0023 decision 4 forbids a metric to read it: a consumer
selects columns by `semanticId` and refuses any with `consumable: false`. A `proxy` or
`assumed` column stays consumable, but its `fidelity` and `fidelityNote` travel with it.

### Checking

`check_contracts(contracts, bindings, manifest_raw, files)` first runs
`check_bindings` on the published export, then rebuilds every contract and fails on a
missing or extra contract and on the first field that differs. The comparison is
exact and type-strict, for both bindings and contracts: a leaf must match the rebuilt
value in JSON type as well as value (`required: 1` is not `true`), and a key present
on one side only fails even when its value is null. A column changed in the manifest
without regenerating the contracts fails the check. `write_contracts` removes any
`*.odcs.yaml` file of its output directory that names no dataset of the export, and
touches no other file.

### Encoding

YAML, the format ODCS tooling reads. PyYAML is already a core dependency, so no
dependency is added. Files are block-style YAML in field order (`to_yaml`). The check
compares parsed documents, not bytes.

### Versioning

A contract's `version` is the dataset's `schema_version`, so a contract follows the
export's schema evolution rules ([canonical-export-contract.md](canonical-export-contract.md)
section 9): a new nullable column is a minor, any other schema change a major. A
change of meaning follows the bindings rules (section 5). `generatorVersion` versions
the mapping above under the same rules. A new ODCS release is adopted by vendoring its
schema and raising `ODCS_API_VERSION` in one change.

### Producing it

```bash
sose export --config sose.toml --output out/ --bindings out/bindings.json
sose write-contracts --bindings out/bindings.json \
    --export out/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/ \
    --output out/contracts/
sose check-contracts --contracts out/contracts/ --bindings out/bindings.json \
    --export out/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/
```

The contracts go to a directory outside the export partition, like the bindings
document, so the partition's files and its commit marker are unchanged. In Python:
`write_contracts(partition, output, bindings)` and
`check_published_contracts(contracts, bindings, partition)` from
`sose.sinks.canonical_export`.

Not covered: the export's `gaps[]` and `absent_datasets[]` stay in the bindings
manifest only, and the contracts declare no `servers` (the partition location
depends on where the export is published).
