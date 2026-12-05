# TRD-0007 — Seeded workload mode: WorkloadSpec, arrivals and case creation

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-05
- **Satisfies PRD(s):** [PRD-0007](../../product/requirements/prd-0007-seeded-domain-workload-mode.md)
- **Related ADRs:** [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md), [ADR-0003](../../architecture/decisions/adr-0003-ground-truth-taxonomy.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Implementation PRs:** TBD (#697)

## 1. Technical context

- `DomainDefinition` (`src/sose/domain/config.py`) standardizes config, runtime
  construction, `seed()` and `reconcile_tick()`. `seed()` creates the single
  reference case; `reconcile_tick()` advances it after each tick.
- The recurring job runner (`src/sose/jobs/runner_tick.py`) advances one logical
  tick per trigger: `Engine.advance_tick()` executes every durable `ScheduledWork`
  due up to the tick end inside one transaction, then a separately recoverable
  *reconcile* phase calls the domain's `reconcile_tick()`.
- `ScheduledWork` executes a StateChart transition on an **existing** entity
  (`Engine._dispatch_scheduled_in_uow`). Nothing in the engine creates entities
  from scheduled work.
- Randomness: `CounterRandomSource.uniform(stream, entity_id, mechanism,
  draw_index)` is stateless and keyed; `deterministic_id()` gives stable identities.
- The only arrival generator today is the synthetic queue reference in
  `organizational/synthetic_runner.py`, outside the job runtime.

## 2. Requirements mapping

| Requirement | Design response | Verification |
|---|---|---|
| FR-1 | `sose.workload.WorkloadSpec` (pydantic, frozen, `extra="forbid"`, `version: 1`) | unit: validation matrix |
| FR-2 | One durable `ScheduledWork` per arrival, targeting the case; its first transition is the arrival event (§3.2) | integration: events and due times |
| FR-3 | `WorkloadSupport.create_case()` on the `DomainDefinition`; identity from `deterministic_id` (§6) | integration: case IDs stable across restart |
| FR-4 | Counter-keyed draws scoped by seed, domain, stream and case index (§6) | unit: permutation of evaluation order gives identical draws |
| FR-5 | `SOSEConfig` validation consults `definition.workload` before `apply` writes | unit + CLI test |
| FR-6 | Spec persisted with the job state and compared on every load | integration: changed spec is refused |
| FR-7 | `describe_workload()` on the definition; `sose domains <name>` prints it | CLI test |
| QR-1 | Arrivals are scheduled only up to the end of the tick about to run (§3.3) | test: trigger count = tick count |
| QR-2 | No new field is serialized when the workload is absent | byte-identity test over canonical jobs (#702 extends it) |
| QR-3 | Atomic top-up with a durable cursor (§7) | restart-per-trigger and crash-window tests |
| QR-4 | Persisted cursor; per tick, only that tick's arrivals are computed | complexity test with a counting draw source |

## 3. Proposed design

### 3.1 Components

- `sose/workload/spec.py`: `WorkloadSpec`, arrival processes, horizon, attribute
  distributions.
- `sose/workload/arrivals.py`: pure arrival computation from a cursor.
- `sose/workload/driver.py`: the per-job workload cursor entity and the driver
  called by the job runner.
- `DomainDefinition.workload: WorkloadSupport | None = None`: the domain's opt-in.
  `None` (every domain today) means no workload support.

### 3.2 The arrival is the case's own first transition

Each arrival *k* with logical time *tₖ* is one durable `ScheduledWork` whose
command targets **the case itself**: the driver creates the case in the
pre-arrival state declared by the domain, and schedules the domain's declared
arrival command on it at `due_at = tₖ`. `Engine.advance_tick()` dispatches it at
its exact logical time, like any other scheduled work. The resulting
`entity.state_transition` event is the first event in the case's history and is
its arrival record. The kernel's dispatch contract is unchanged.

### 3.3 Top-up before each advance

In the *advance* phase of a trigger, before `engine.advance_tick()`, the driver
tops the schedule up to the end of the tick about to run:

1. read the cursor entity; compute every arrival with
   `tₖ ∈ (cursor time, now + tick_step]` (the first tick includes `start_at`);
2. in **one owner transaction**: for each arrival, draw the attributes (§6), call
   `support.create_case(...)`, save the returned entities, save the arrival
   `Command` and `ScheduledWork`, then advance the cursor.

`tick_step` is read at the trigger that uses it, so a runtime change of
`tick_step` can neither skip arrivals nor schedule work in the past (the engine
rejects past-due work). At the end of every completed trigger, every created case
has arrived: no case that is still in the future is visible at a trigger boundary.
When the horizon is reached the cursor is marked exhausted and the driver does
nothing more.

Scheduling inside a caller's transaction needs one additive helper on
`DurableScheduler` (today `schedule()` opens its own transaction and scans all
pending work to assign a sequence). The helper assigns sequences for a batch from
one read.

### 3.4 What the domain does after arrival

After arrival a case behaves like any case of that domain: the domain's
`reconcile_tick()` acts on it at the end of the tick. A domain declares workload
support only when its reconciler handles many cases. To keep per-tick cost
bounded, the reconciler receives the cases that arrived in this tick from the
driver; it must not scan all entities.

**Time resolution.** The arrival time is exact. Actions a domain takes in
`reconcile_tick()` happen at the tick boundary, as they do today for every
domain. Durations that start at arrival and end at a reconciler action are
therefore quantized by `tick_step`. A workload configuration should choose a
`tick_step` well below the durations it wants to measure, or the domain should
schedule its follow-up work at exact times. Ground-truth tolerances (#699) must
account for this resolution.

### 3.5 Rejected alternatives

- **Arrival events on a separate source entity, cases materialized in reconcile**
  (the first draft of this TRD). Rejected: it needs a read of the arrival events
  since a cursor, and the persistence port only exposes the whole event log; it
  adds a crash window between arrival and materialization; a `tick_step` increase
  leaves arrivals unscheduled or past-due; and the case would have no arrival
  event of its own (saving an entity records no event).
- **An engine hook that creates entities from scheduled work.** Rejected: it
  changes the kernel dispatch contract for every domain.
- **No scheduled work, cases created directly at reconcile.** Rejected: ADR-0012
  requires arrivals to be durable scheduled work at their logical time.

## 4. Interfaces and contracts

### 4.1 Configuration

```toml
[domain]
name = "tutorial_job"

[domain.workload]
version = 1
stream = "arrivals"            # optional, default "arrivals"

[domain.workload.arrival]
kind = "poisson"               # "poisson" | "deterministic" | "schedule"
rate = 6.0                     # poisson: arrivals per `per`
per = "PT1H"                   # poisson: ISO-8601 duration, default 1 hour
# interval = "PT10M"           # deterministic
# offset = "PT0S"              # deterministic: first arrival after start_at
# at = ["PT5M", "PT1H"]        # schedule: strictly increasing offsets from start_at

[domain.workload.horizon]
max_cases = 500                # optional
until = "P7D"                  # optional offset from start_at; at least one is required
                               # (a schedule is bounded by itself)

[domain.workload.attributes.priority]
kind = "categorical"
weights = { low = 0.6, high = 0.4 }
```

Attribute distributions in version 1: `categorical` (weights normalized; a
weight is ≥ 0, at least one > 0), `uniform` (`low < high`) and `constant`.
Attribute names must be declared by the domain's `WorkloadSupport.attributes`;
unknown names are rejected.

The workload is a sibling of `parameters` in `DomainSection`. It is **not** a
field of `DomainConfig`, so no domain's config schema, discovery output or stored
`config_json` changes.

### 4.2 Domain opt-in

```python
@dataclass(frozen=True, slots=True)
class WorkloadSupport:
    create_case: Callable[..., tuple[Entity, ...]]  # case in its pre-arrival state
    arrival_command: str                            # transition out of that state
    attributes: Mapping[str, AttributeContract]     # name -> accepted kinds and domain
    case_entity_type: str
```

`DomainDefinition.workload: WorkloadSupport | None = None`. With a workload
configured, `seed()` of the domain still runs (it may create shared fixtures such
as resource definitions) but the domain must not depend on a single seeded case:
a domain declares support only when its `reconcile_tick()` handles many cases.

### 4.3 Public Python API

`sose.workload`: `WorkloadSpec`, `WorkloadSupport`, `arrival_times(spec, *,
root_seed, domain, start_at, cursor, until)`. Re-exported through `sose.api` only
after the contract is accepted; until then it is provisional under ADR-0011.

## 5. Data model and ownership

- **Workload cursor entity** (engine store, owned by the job): attributes
  `next_index`, `next_offset_us`, `exhausted`. It has a registered single-state
  chart and takes no transitions. It is simulator bookkeeping in the sense of
  kernel invariant 9; whether it is exported to the data product is decided by the
  export contract (#750).
- **Arrival commands**: ordinary `Command` and `ScheduledWork` records targeting
  the case, with `payload={"index": k}` and `correlation_id` = the case ID.
- **Cases**: domain entities with `arrived_at` and `workload_index` attributes,
  created in the domain's pre-arrival state. The arrival is their first
  `entity.state_transition` event.
- **Job state**: `SimulationJobState.workload_json: str | None = None`, the
  canonical JSON of the spec at initialization, including the resolved seed (§6).
  The codec omits the field when it is `None` (QR-2).

## 6. Determinism and reproducibility

- Root seed: the domain config's `random_seed` **as it is at initialization**,
  stored in `workload_json`. Some domains allow `random_seed` to change at runtime
  (`tutorial_job` does); such a change does not affect the workload's draws.
- Inter-arrival draw *k*: `CounterRandomSource(seed).uniform(stream="workload/"
  + spec.stream, entity_id=(domain, k), mechanism="interarrival", draw_index=0)`;
  `Δₖ = −ln(1 − u) / rate`. Attribute draws use `mechanism="attribute:" + name`.
  No draw depends on evaluation order or worker count; the job ID is not part of
  any draw, so two jobs with the same configuration draw the same values.
- Arrival time: `tₖ = start_at + Σᵢ≤ₖ Δᵢ` for Poisson, `start_at + offset + k ×
  interval` for deterministic, the listed offset for schedules. Times are kept in
  integer microseconds (`next_offset_us`) so no float drift accumulates across
  restarts.
- Identities: case ID `deterministic_id("sose.workload.case", owner_id, domain,
  stream, k)`; arrival command and work IDs likewise. The owner ID is part of
  identity (not of draws) so jobs sharing a store never collide.

## 7. Failure, recovery, and concurrency semantics

- **Top-up**: one owner transaction saves the cases, their arrival work and the
  cursor. A crash before commit leaves nothing; the retried trigger redoes it with
  the same IDs. A crash after commit and before the tick advance leaves the job in
  its `advance` phase; the retry finds the cursor already at the tick end and
  schedules nothing. A case ID that already exists beyond the cursor is a hard
  error (it detects corruption instead of skipping).
- **Arrival**: committed with the tick, in the same transaction as every due item.
- **Fencing and leases**: unchanged; every write goes through the job's owner
  transaction, so the existing writer fences apply.
- **Spec changes**: a different `workload_json` at load is refused (FR-6).

## 8. Performance and scalability

Per tick: O(arrivals in that tick) draws, case saves and schedules, in one
transaction. The cursor makes Poisson generation O(1) per arrival. Two existing
costs remain and are outside #697: the PostgreSQL adapter's per-transaction cost
grows with state (ADR-0012), and a reconciler that scans all entities is O(cases)
(§3.4 avoids it for new arrivals). Benchmarks belong to #610.

## 9. Security and privacy

Not applicable: no new trust boundary, credential or external data.

## 10. Observability

The cursor entity's attributes give the position; arrival events carry the
index; `sose inspect` gains a workload line (created, arrived, exhausted). Validation errors name the domain and the offending
field.

## 11. Testing and conformance

- Unit: spec validation; arrival computation for the three kinds; order
  independence of draws; integer-time accumulation; attribute contracts.
- Integration (memory, SQLite, PostgreSQL): N cases created with stable IDs;
  identical stored data across adapters; restart after every trigger equals a
  continuous run; crash between top-up and tick advance; `tick_step` changed between triggers; spec change
  refused; unsupported domain refused before writing.
- Byte identity: canonical jobs of every builtin domain keep their persisted bytes
  (seed of the #702 gate).
- Statistical: Poisson counts over a seed sample within a pre-declared tolerance
  (a two-sided 99% interval of the Poisson count), as an early #699 case.

## 12. Rollout

The reference vehicle is `tutorial_job` (queued → running → completed), which
gains a pre-arrival state and a many-case reconciler. ITSM (#700) and
Operations (#742–#744) adopt `WorkloadSupport` in their own PRs.

## 13. Open questions

| Question | Proposed answer |
|---|---|
| Does adding a pre-arrival state to an existing chart change canonical bytes or frozen digests? | Verified per domain by the byte-identity gate; if it does, the domain uses a separate workload chart. |
| Does the workload cursor entity belong in the exported data product? | Decided by the export contract (#750). |
| With a domain warehouse, where does the cursor entity live? | In the authoritative engine store, like commands and scheduled work; verified by a test with a warehouse configured. |
