# Troubleshooting index

This page lists the common recovery and consistency failures. For each one it gives
the diagnostic path: the command or API that shows it, the issue code or error text
it reports, and the document that explains it. Every path below reads durable
semantic state through public commands and APIs. None of them needs a backend's
private tables, files or process state.

Start with the read-only commands. None of them changes the job or advances it:

| Command | What it shows | Exit status |
|---|---|---|
| `sose doctor --config sose.toml` | Config validity, durable job identity, config drift, trigger ownership, job vs `SimulationPosition` coherence, and every runtime diagnostic issue (the job's own, then the unattributed ones). | 0 healthy, 1 issues, 2 config or loading error |
| `sose inspect --config sose.toml` | The durable job checkpoint, its stored config and the `SimulationPosition` (durable recovery position). | 0; 2 on error |
| `sose storage --config sose.toml` | The authoritative adapter, its capabilities, analytical sinks and storage issues. | 0; 1 on an `error`-severity issue; 2 on error |
| `sose persistence` | The capability surface of the installed adapters. | 0; 2 on error |

From Python, `Engine.diagnostics()` or `collect_runtime_diagnostics(persistence,
owner_id=...)` returns the same runtime diagnostics: position, counts, issues and the
`unattributed` section ([runtime diagnostics](runtime-diagnostics.md)).

## Issue codes

Callers may match on these codes. The list is frozen in
[`diagnostic-issue-codes.v1.json`](diagnostic-issue-codes.v1.json), generated from the
source by `tests/support/diagnostic_issue_codes.py`.
`tests/unit/sose/architecture/test_diagnostic_issue_codes.py` fails when a code is
added, renamed or removed without review, or when this table has no row for it.

| Code | Reported by | Meaning | Diagnostic path |
|---|---|---|---|
| `scheduled.command_missing` | runtime diagnostics, `sose doctor` | A ScheduledWork row names a command that is not stored. Recovery would enqueue work it cannot execute. | Message names the work id and command id. Do not rebuild until it is explained: diagnostics never repair state. [Runtime diagnostics](runtime-diagnostics.md#consistency-warnings), [recovery phases](runtime-recovery-phases.md). |
| `resource.definition_missing` | runtime diagnostics, `sose doctor` | A Resource demand, reservation or release intent names a resource with no definition. | The message names the record and resource. Definitions are global, so an owned record that names a definition of another owner is consistent; this fires only when no definition exists. [Owner scope](runtime-diagnostics.md#owner-scope). |
| `store.definition_missing` | runtime diagnostics, `sose doctor` | A Store item, put intent, get request or get result names an unknown store. | Store records carry no owner, so this usually appears under `unattributed`. [Owner scope](runtime-diagnostics.md#owner-scope). |
| `container.definition_missing` | runtime diagnostics, `sose doctor` | A Container state, operation intent or result names an unknown container. | As above; reported under `unattributed`. |
| `preemptive.definition_missing` | runtime diagnostics, `sose doctor` | A preemptive Resource demand, reservation, release intent or preemption result names an unknown resource. | As above; reported under `unattributed`. |
| `sink.delivery_failed` | runtime diagnostics, `sose doctor` | A pending sink delivery of the owner's job has a recorded failed attempt. The tick stays committed; the sink checkpoint does not advance. | The message carries the sink name and last error. Fix the sink; the next recurring invocation retries the same `batch_id`. [Analytical sinks](analytical-sinks.md#failure-semantics). |
| `sink.delivery_pending` | `sose doctor` | A sink delivery of the job is still pending (with its last error, if any). | Same path as `sink.delivery_failed`. [Analytical sinks](analytical-sinks.md#observability). |
| `job.domain_mismatch` | `sose doctor` | The durable job belongs to another domain than `sose.toml` selects. | Check `job.id` and `persistence` in `sose.toml` against `sose inspect`. |
| `job.config_invalid` | `sose doctor` | The stored config revision is not valid JSON. | `sose inspect` shows the stored config. The durable state is damaged: do not advance the job until the cause is known. |
| `job.config_drift` | `sose doctor` | `sose.toml` differs from the durable config revision. | Apply the change explicitly with `sose apply --config sose.toml`, then rerun doctor. [Recurring jobs](../getting-started/recurring-job.md#doctor). |
| `job.failed` | `sose doctor` | The job is in `failed` status; the message is its last error. | `sose inspect` shows `status`, `phase` and `last_error`. |
| `job.trigger_unresolved` | `sose doctor` | A trigger still owns the job (a run crashed or was killed mid-tick). New triggers are refused with `job has unresolved trigger`, and `sose apply` with `cannot change config while trigger is unresolved`. | Retry the **same** trigger id with `sose run --trigger-id <id> --recover`. [Trigger identity](../getting-started/recurring-job.md#trigger-identity). |
| `job.batch_trigger_unresolved` | `sose doctor` | A batch trigger completed only some of its ticks. | Resume it with `sose trigger --trigger-id <id> --recover`; SOSE resumes at the first unfinished tick. [Minimal operational loop](../getting-started/recurring-job.md#minimal-operational-loop). |
| `job.position_missing` | `sose doctor` | The job checkpoint advanced but no `SimulationPosition` is stored for the job. | Compare `job.next_tick` and `position` in `sose inspect`. Do not advance the job until the cause (for example a partial restore) is known. |
| `job.tick_mismatch` | `sose doctor` | The job's `next_tick` differs from the durable `SimulationPosition`. | As for `job.position_missing`. |
| `job.time_mismatch` | `sose doctor` | The job's `logical_time` differs from the durable `SimulationPosition`. | As for `job.position_missing`. |
| `storage.authoritative_not_process_durable` | `sose storage`, `sose validate` (under `storage`) | The authoritative adapter cannot keep recurring job state across processes (warning). | Choose a process-durable, transactional adapter (`sose persistence`), or declare it with `[persistence] require`. [Storage config](../getting-started/storage-config.md). |
| `storage.authoritative_append_only` | `sose storage`, `sose validate` (under `storage`) | The authoritative adapter is append-oriented, so replay grows with history (warning). | Check replay growth for long-lived jobs. [Persistence capability matrix](persistence-capability-matrix.md). |

## Failures reported as errors

These failures stop the command with an error rather than an issue code. The CLI
prints `error: <message>` and exits with status 2.

| Error | Where | Meaning | Diagnostic path |
|---|---|---|---|
| `persistence adapter '<name>' lacks required capabilities: ...` | `sose validate`, `sose doctor`, job construction | The configured adapter does not provide a capability listed in `[persistence] require`. | `sose persistence` lists what each adapter provides. [Recurring jobs](../getting-started/recurring-job.md#persistence-capability-requirements). |
| `StaleWriterError` | Any transaction of a writer whose lease was taken over | Another writer claimed the lease (scoped or namespace-wide), so this writer is fenced and its in-flight transaction fails. | Expected when a second worker takes over, and on every global-lease holder after `--rebind-scoped`. A long-lived holder must re-claim. [Job-scoped lease](pc6-durable-recovery-scheduling.md#the-job-scoped-lease-and-re-binding-a-013-global-job-637-635). |
| `recovery job was created under the namespace-wide writer lease, removed in SOSE 0.14.0 ...` | `sose composition-recovery` | A recovery job created by 0.13 or earlier under the global lease. | Re-bind it once with `sose composition-recovery --rebind-scoped ...`; rerunning reports `"status": "already_scoped"`. Finish an in-flight occurrence with 0.13 first. [Job-scoped lease](pc6-durable-recovery-scheduling.md#the-job-scoped-lease-and-re-binding-a-013-global-job-637-635). |
| `OwnerMigrationError: migrated database failed runtime diagnostics: <codes>` | `sose migrate-owners` | The migrated copy has runtime diagnostic issues; nothing was written to the source. | Look up each code in the table above. Other `OwnerMigrationError` messages name the refused argument or source. |

## Recovery position and subsystem ownership

- **Durable recovery position.** `sose inspect` prints the job's
  `SimulationPosition`; `Engine.diagnostics().position` returns it for any owner.
- **Owner attribution.** `diagnostics.counts`, `issues` and `healthy` cover only the
  owner's records; ownerless records are in `diagnostics.unattributed`. The family
  table is in [runtime diagnostics](runtime-diagnostics.md#owner-scope).
- **Recovery participants.** The Engine validates, then rebuilds, the subsystems in a
  fixed order: context, resources, stores, preemptive resources, containers, then
  scheduled work ([runtime recovery phases](runtime-recovery-phases.md)).
