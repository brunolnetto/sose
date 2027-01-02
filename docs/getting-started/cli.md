# SOSE command-line interface

The `sose` command is a thin wrapper over the public declarative job APIs.

It does not implement a second orchestration model.

## Create a configuration

Generate an editable `sose.toml` directly from a domain's validated defaults:

```bash
sose init --domain mro
```

Choose job identity and persistence location explicitly when needed:

```bash
sose init \
  --domain mro \
  --job-id plant-maintenance \
  --persistence sqlite_incremental \
  --persistence-path state/mro.sqlite3
```

The generated `[domain.parameters]` table comes from the selected
`DomainConfig` model. SOSE does not maintain a separate handwritten template
schema.

Existing files are not overwritten unless `--force` is supplied.

## Validate configuration

```bash
sose validate --config sose.toml
```

This validates:

- TOML structure;
- domain existence;
- domain-specific parameter schema;
- persistence adapter name;
- runtime backend name.

## Apply edited configuration

Editing the file alone does not mutate an existing durable job.

Apply the desired domain parameters explicitly:

```bash
sose apply --config sose.toml
```

The command increments `config_revision` only when the effective domain
configuration changed. Repeating the same apply is a no-op.

A real change is rejected while another trigger owns an unresolved tick.

## Run one durable tick

```bash
sose run --config sose.toml --trigger-id scheduler-2026-09-28T18:00
```

Each invocation advances exactly one logical tick and exits.

A recurring scheduler should invoke the command again with a new stable trigger
identifier.

To explicitly recover the same failed/crashed trigger:

```bash
sose run \
  --config sose.toml \
  --trigger-id scheduler-2026-09-28T18:00 \
  --recover
```

## Inspect without advancing

```bash
sose inspect --config sose.toml
```

The command reads the durable job checkpoint, persisted domain configuration,
and SimulationPosition. It does not initialize or advance the job.

## Export the canonical datasets

```bash
sose export --config sose.toml --output exports/
```

Writes the job's [canonical export](../architecture/canonical-export-contract.md)
at its current cut (`next_tick`) under
`exports/sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/`: one
`entity.<type>.jsonl` and one `state_entry.<type>.jsonl` per entity type the
job's transitions name, one `resource_interval.<resource>.jsonl` per resource on
which the job has a waiting or occupying request stamped with its owner, one
`resource_occupancy.<resource>.jsonl` per resource on which it has a recorded
grant (occupying or released), and
`job_trigger.jsonl` with its completed triggers, then `manifest.json`. The job must rest between
triggers. Exporting the same cut again changes nothing; different content for
an exported cut is an error. Stores without a namespace export as `"sose"`; pass
`--store-namespace` to tell two such stores apart.

## Generate an integrated commerce export

```bash
sose commerce-export --profile small --output out/commerce [--state run.sqlite3] [--max-triggers N]
sose commerce-export --config commerce.toml --output out/commerce
```

Runs one organization's storefront, fulfillment, P2P, warehouse network and
logistics jobs under one root seed to a common cutoff, and writes every job's
canonical export at that cut with bindings, ODCS contracts, the seed manifest, a
referential check and `commerce-manifest.json` (#1029). See
[Generate an integrated commerce export](commerce-export.md).

## Run and export any declared organization

```bash
sose organization-export --organization commerce --profile small --output out/commerce
sose organization-export --organization <id or declaration.toml> --config run.toml --output out/org \
  [--state run.sqlite3] [--max-triggers N]
```

Admits, runs and exports an organization declared as data (#1078);
`commerce-export` is this command for `commerce`. See
[Run and export any declared organization](organization-export.md).

## Inject known data faults into a copy of an export

```bash
sose inject-faults --export exports/sose_export/v1/run_id=<run_id>/next_tick=<n>/ \
  --profile profile.json --output faults/ [--control]
```

Reads one published export partition and writes a faulted copy of every dataset,
with a fault ledger and the measured data-quality counts, under
`faults/sose_faults/v1/run_id=<run_id>/next_tick=<n>/profile_id=<id>/mode=<faulted|control>/`
([TRD-0009](../technical/requirements/trd-0009-export-fault-injection.md)). The
profile is a `sose.fault_profile` document. `--control` injects nothing and
writes the comparable fault-free baseline. The export partition and the job's
store are only read; an output inside the canonical export is refused. Running
the command again for the same partition and profile changes nothing.

## Discover builtin domains

```bash
sose domains
```

## Discover persistence adapters

```bash
sose persistence
```

## Scheduler usage

A simple cron-style deployment can run:

```text
external scheduler
      |
      v
sose run --trigger-id <external-run-id>
      |
      v
one durable tick
      |
      v
process exits
```

The selected persistence adapter, not the process lifetime, owns the job
checkpoint.

That same CLI contract can later be used from Airflow, Databricks Jobs,
Kubernetes CronJobs, GitHub Actions, or another orchestrator.
