# TRD-0007 — Seeded workload mode: WorkloadSpec, arrivals and case materialization

- **Status:** Draft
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
| FR-2 | One durable `ScheduledWork` per arrival on the job's *workload source* entity; its `arrive` transition is the arrival event (§3.2) | integration: events and due times |
| FR-3 | `WorkloadSupport.create_case()` on the `DomainDefinition`; identity from `deterministic_id` (§6) | integration: case IDs stable across restart |
| FR-4 | Counter-keyed draws scoped by seed, domain, stream and case index (§6) | unit: permutation of evaluation order gives identical draws |
| FR-5 | `SOSEConfig` validation consults `definition.workload` before `apply` writes | unit + CLI test |
| FR-6 | Spec persisted with the job state and compared on every load | integration: changed spec is refused |
| FR-7 | `describe_workload()` on the definition; `sose domains <name>` prints it | CLI test |
| QR-1 | Arrivals are scheduled one tick ahead; no loop beyond the tick window | test: trigger count = tick count |
| QR-2 | No new field is serialized when the workload is absent | byte-identity test over canonical jobs (#702 extends it) |
| QR-3 | Atomic materialization with a durable cursor (§7) | restart-per-trigger and crash-window tests |
| QR-4 | Persisted cursor; per tick, only that tick's arrivals are computed | complexity test with a counting draw source |

## 3. Proposed design

### 3.1 Components

- `sose/workload/spec.py`: `WorkloadSpec`, arrival processes, horizon, attribute
  distributions.
- `sose/workload/arrivals.py`: pure arrival computation from a cursor.
- `sose/workload/source.py`: the workload source entity type, its StateChart and
  the driver used by the job runner.
- `DomainDefinition.workload: WorkloadSupport | None = None`: the domain's opt-in.
  `None` (every domain today) means no workload support.

### 3.2 Arrival as durable scheduled work

Each workload job owns one **workload source** entity
(`entity_type="sose.workload_source"`, deterministic ID per job). Its StateChart
has one state, `open`, and a self-transition `arrive`, plus `open → exhausted` on
`exhaust`. The transition is excluded from probabilistic sampling.

An arrival with index *k* and logical time *tₖ* is a `Command("arrive",
payload={"index": k})` on the source entity, scheduled through the existing
`DurableScheduler` at `due_at = tₖ`. When the tick that contains *tₖ* runs,
`Engine.advance_tick()` dispatches it at its exact logical time. The
`entity.state_transition` event it records is the arrival's causal anchor. The
command and work IDs are deterministic in (job, k).

### 3.3 Scheduling window

Arrivals are scheduled one tick ahead, so no due time is ever in the past:

- `seed`: schedule every arrival with `tₖ ∈ [start_at, start_at + tick_step]`;
- after the tick that ends at *T*, during reconcile: schedule every arrival with
  `tₖ ∈ (T, T + tick_step]`.

`tick_step` is read from the job's current config, so a runtime change of
`tick_step` (already a mutable field) widens or narrows the next window only.
When the horizon is reached, the driver schedules `exhaust` instead.

### 3.4 Case materialization

In the reconcile phase, before the domain's `reconcile_tick()`, the driver reads
the arrival events recorded since its cursor. For each arrival, in index order and
in **one transaction per tick**, it:

1. draws the case's declared attributes (§6);
2. calls `support.create_case(context, index=k, arrived_at=tₖ,
   attributes=…, causation_id=<arrival event id>)`, which returns the entities
   to save; the domain does not open a transaction;
3. saves those entities and advances the cursor on the source entity
   (`materialized_through = k`).

The case starts in its chart's initial state; `arrived_at` is an attribute. Its
first domain action happens in the domain's own `reconcile_tick()` of the same
trigger. The domain schedules from `arrived_at` where its process needs the exact
time. **Bound:** a case is materialized at most one `tick_step` after its arrival.
Population metrics must measure from `arrived_at`. This bound is a documented
property of workload mode, tested explicitly.

Why not create the case inside the arrival transaction: `ScheduledWork` only runs
transitions on existing entities, and an engine hook that creates entities from
scheduled work would change the kernel's dispatch contract for every domain. The
two-step design keeps the kernel unchanged. It can be revisited by a later ADR if
the one-tick bound proves too coarse.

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
    create_case: Callable[..., tuple[Entity, ...]]
    attributes: Mapping[str, AttributeContract]   # name -> accepted kinds and domain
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

- **Workload source entity** (engine store, owned by the job): attributes
  `scheduled_through`, `next_offset_us`, `materialized_through`, `exhausted`.
  It is simulator bookkeeping in the sense of kernel invariant 9; whether it is
  exported to the data product is decided by the export contract (#750).
- **Arrival commands and events**: ordinary commands, `ScheduledWork` and
  `entity.state_transition` events, with `correlation_id` = the job's workload ID.
- **Cases**: domain entities with `arrived_at` and `workload_index` attributes;
  their creation event's `causation_id` is the arrival event ID.
- **Job state**: `SimulationJobState.workload_json: str | None = None`, the
  canonical JSON of the spec at initialization. The codec omits the field when it
  is `None` (QR-2).

## 6. Determinism and reproducibility

- Root seed: the domain config's `random_seed` (already persisted).
- Inter-arrival draw *k*: `CounterRandomSource(root_seed).uniform(stream="workload/"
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

- **Arrival**: committed with the tick (same transaction as every due item).
- **Materialization**: one transaction per tick saves the cases and advances
  `materialized_through`. A crash before commit leaves the cursor behind and the
  next reconcile redoes it with the same IDs; a crash after commit finds the cursor
  advanced. Existing case IDs are a hard error if the cursor says they are not
  materialized (detects corruption rather than skipping).
- **Scheduling the next window**: idempotent through `scheduled_through` and
  deterministic work IDs; `find_pending` guards a duplicate schedule.
- **Fencing and leases**: unchanged; every write goes through the job's owner
  transaction, so the existing writer fences apply.
- **Spec changes**: a different `workload_json` at load is refused (FR-6).

## 8. Performance and scalability

Per tick: O(arrivals in the next window) draws and schedules, O(arrivals in the
current tick) materializations. The cursor makes Poisson generation O(1) per
arrival. Larger runs make PostgreSQL's per-transaction cost visible (ADR-0012);
benchmarks belong to #610.

## 9. Security and privacy

Not applicable: no new trust boundary, credential or external data.

## 10. Observability

The source entity's attributes give the cursor positions; arrival events carry
the index; `sose inspect` gains a workload line (scheduled, arrived,
materialized, exhausted). Validation errors name the domain and the offending
field.

## 11. Testing and conformance

- Unit: spec validation; arrival computation for the three kinds; order
  independence of draws; integer-time accumulation; attribute contracts.
- Integration (memory, SQLite, PostgreSQL): N cases created with stable IDs;
  identical stored data across adapters; restart after every trigger equals a
  continuous run; crash between arrival commit and materialization; spec change
  refused; unsupported domain refused before writing.
- Byte identity: canonical jobs of every builtin domain keep their persisted bytes
  (seed of the #702 gate).
- Statistical: Poisson counts over a seed sample within a pre-declared tolerance
  (a two-sided 99% interval of the Poisson count), as an early #699 case.

## 12. Rollout

The reference vehicle is `tutorial_job` (its chart and reconcile already handle
one queued → running → completed case and extend to many). ITSM (#700) and
Operations (#742–#744) adopt `WorkloadSupport` in their own PRs.

## 13. Open questions

| Question | Proposed answer |
|---|---|
| Should the one-tick materialization bound be removed by an engine hook? | Not in #697; revisit with evidence from #700. |
| Does the workload source entity belong in the exported data product? | Decided by the export contract (#750). |
| With a domain warehouse, where does the source entity live? | In the authoritative engine store, like commands and scheduled work; verified by a test with a warehouse configured. |
