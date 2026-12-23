# Runtime diagnostics

SOSE diagnostics are a read-only view over durable semantic truth.

They are deliberately **not** a logging framework and do not inspect
backend-native continuation state.

## API

```python
diagnostics = engine.diagnostics()

print(diagnostics.healthy)
print(diagnostics.position)
print(diagnostics.counts.scheduled_work)

for issue in diagnostics.issues:
    print(issue.code, issue.message)
```

The same collector is available directly:

```python
from sose.api import collect_runtime_diagnostics

diagnostics = collect_runtime_diagnostics(persistence, owner_id="org:dispatch")
```

`owner_id` is required: diagnostics always describe one owner. On an Engine it
is the Engine's `owner_id`; for a job it is the job id.

## Snapshot contents

The snapshot includes:

- durable recovery position;
- event count;
- ScheduledWork count;
- scenario decisions and active activations;
- normal Resource demands, reservations, and release intents;
- Store items, pending puts/gets, and terminal get results;
- Container pending/completed operations;
- preemptive Resource demands, reservations, release intents, and preemption
  results;
- pending and failed sink deliveries.

These counts are semantic state counts, not backend queue/process metrics.

## Owner scope

Several owners can share one durable store (organization composition, #496).
`diagnostics.counts`, `diagnostics.issues` and `diagnostics.healthy` describe
only the records that carry the owner's identity (#857):

| Family | Attributed to the owner by |
|---|---|
| events, ScheduledWork | the record's `owner_id` |
| recovery position, scenario decisions and activations | the owner key they are stored under |
| normal Resource demands, reservations, release intents | the record's `owner_id` |
| sink deliveries (pending, failed) | the batch's `job_id`; a job's Engine owner is its job id |

Definitions (Resource, Store, Container, preemptive Resource) carry no owner and
are global. An owned record that names a global definition is consistent; it is
a missing reference only when no definition of that name exists at all.

The other record families carry no owner field: Store items, put intents, get
requests and get results; Container states, operation intents and results;
preemptive Resource demands, reservations, release intents and preemption
results. Normal Resource records written by an Engine's own `DurableResourceManager`
(which is not given an owner; job runs give it the job id) carry `owner_id=None`.
None of these can be attributed to an owner, so SOSE does not guess. They are
reported separately, in `diagnostics.unattributed`, with their own `counts`,
`issues` and `healthy`. That section is the same for every owner of the store and
never enters the owner's own counts, issues or health; the owner's counts for the
ownerless families are therefore zero. Events, ScheduledWork, scenario state and
sink deliveries are always attributed, so their unattributed counts are zero.
Records owned by a different owner appear in neither section.

```python
diagnostics = collect_runtime_diagnostics(persistence, owner_id="org:dispatch")

diagnostics.healthy                # the owner's own records only
diagnostics.unattributed.healthy   # records no owner can claim
diagnostics.unattributed.counts.store_items
```

The Engine rebuilds every Store, Container and preemptive record of its store,
attributed or not, so callers that decide whether a runtime can proceed still
check both sections: `sose doctor` reports the job's issues followed by the
unattributed ones, and the owner migration refuses a migrated database with an
issue in either section.

## Consistency warnings

The collector reports stable issue codes for durable references that cannot be
resolved, including:

- `scheduled.command_missing`;
- `resource.definition_missing`;
- `store.definition_missing`;
- `container.definition_missing`;
- `preemptive.definition_missing`;
- `sink.delivery_failed` (a pending sink delivery of the owner's job whose last
  attempt failed).

Each issue is reported in the section (owner or `unattributed`) that holds the
record it is about.

The complete, frozen list of issue codes (these and the `sose doctor` and storage
codes) and the diagnostic path for each is in the
[troubleshooting index](troubleshooting.md).

Diagnostics never repair state. A caller may inspect problems before attempting
`Engine.rebuild_backend(...)`, exporting support information, or deciding on a
migration/recovery action.

## Observability boundary

The initial contract is intentionally pull-based and deterministic:

```text
Persistence
   |
   v
collect_runtime_diagnostics()
   |
   +-- counts
   +-- recovery position
   +-- consistency issues
```

A future logging, metrics, or OpenTelemetry integration should adapt this
semantic surface rather than making the core runtime depend on a telemetry SDK.

This preserves the architecture rule:

> durable truth is authoritative; execution/telemetry infrastructure is an
> observer.

## Stability

`RuntimeDiagnostics`, `RuntimeCounts`, `DiagnosticIssue`, and
`collect_runtime_diagnostics` are exported from `sose.api` and therefore
participate in the public compatibility contract. `RuntimeDiagnostics.unattributed`
(an `UnattributedDiagnostics` from `sose.core.diagnostics`) defaults to an empty
section, so code that builds a `RuntimeDiagnostics` itself keeps working.
