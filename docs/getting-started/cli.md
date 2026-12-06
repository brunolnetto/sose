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
