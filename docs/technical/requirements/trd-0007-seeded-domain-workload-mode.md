# TRD-0007 — Seeded workload mode: WorkloadSpec, arrivals and case creation

- **Status:** Accepted
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-06
- **Satisfies PRD(s):** [PRD-0007](../../product/requirements/prd-0007-seeded-domain-workload-mode.md)
- **Related ADRs:** [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md), [ADR-0003](../../architecture/decisions/adr-0003-ground-truth-taxonomy.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Implementation PRs:** #697 (first delivery: spec, driver, tutorial reference)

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
   `support.create_case(...)`, save the case, save the arrival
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
    case_entity_type: EntityType        # chart with a pre-arrival initial state
    arrival_command: str                # transition out of that state
    create_case: CreateCase             # (context, *, key, index, arrived_at, attributes) -> Entity
    reconcile_cases: ReconcileCases     # (persistence, engine, backend, config, case_ids) -> None
    attributes: Mapping[str, frozenset[str]] = {}   # name -> accepted distribution kinds
    seed: Callable[..., object] | None = None
    decision_points: Mapping[str, DecisionPoint] = {}   # sampled decisions (§13)
    service_model: ServiceModelFactory | None = None    # offered load (§14.1)
```

`DomainDefinition.workload: WorkloadSupport | None = None`. In workload mode
the job uses `support.seed` (or no seed) and `support.reconcile_cases` instead
of the domain's canonical `seed` and `reconcile_tick`, so a workload job holds
only workload cases. `reconcile_cases` receives the IDs of the cases scheduled
for the tick that just ran (from the cursor), so its cost does not grow with the
cases so far. The case entity type and the cursor type are registered into the
engine's registry only for workload jobs: canonical jobs keep their registry and
their bytes. `create_case` must create the declared type with the given key; the
driver checks it and adds the `workload_index` and `arrived_at` attributes.

**Not supported in #697** (refused at initialization, before any write): a
domain warehouse (its delivery outbox is keyed by entity version, and the cursor
changes attributes within one version) and attested jobs (organization or
transition authority). Each is a follow-up.

### 4.3 Public Python API

`sose.workload`: `WorkloadSpec` and its parts, `WorkloadSupport` and
`arrival_offset_us(spec, *, domain, index, previous_us)`. Provisional under
ADR-0011 until it is re-exported through `sose.api`.
`DurableScheduler.schedule_in(uow, commands, *, priority)` is the additive
scheduler helper of §3.3.

## 5. Data model and ownership

- **Workload cursor entity** (engine store, owned by the job): attributes
  `next_index`, `last_offset_us`, `exhausted`, and the case range of the last
  topped-up tick (`tick`, `tick_first`, `tick_last`). Its chart has an `open`
  state and it takes no transitions while the job runs. It is simulator bookkeeping in the sense of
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

The cursor entity's attributes give the position; arrival commands carry the
case index. `sose validate`, `sose plan` and `sose domains --name` report the
workload and the domain's support. Validation errors name the domain and the
offending field. A workload line in `sose inspect` is a follow-up.

## 11. Testing and conformance

- Unit: spec validation; arrival computation for the three kinds; order
  independence of draws; integer-time accumulation; attribute contracts.
- Integration (memory, SQLite, PostgreSQL): N cases created with stable IDs;
  identical stored data across adapters; restart after every trigger equals a
  continuous run; crash between top-up and tick advance; `tick_step` changed between triggers; spec change
  refused; unsupported domain refused before writing.
- Byte identity: canonical jobs of every builtin domain keep their persisted bytes,
  compared per persisted collection with a baseline generated from the
  pre-ADR-0012 source commit (#702, `docs/testing/canonical-byte-identity.md`).
- Statistical: Poisson counts over a seed sample within a pre-declared tolerance
  (about 4.5 standard deviations of the mean count), as an early #699 case.

## 12. Rollout

The reference vehicle is `tutorial_job`. Its workload cases use a separate
entity type and chart (`tutorial_workload_job`: pending → queued → running →
completed), so the canonical `tutorial_job` chart is unchanged. ITSM (#700) and
Operations (#742–#744) adopt `WorkloadSupport` in their own PRs.

## 13. Sampled decisions (#698)

The second ADR-0012 foundation reuses `ProbabilisticTransitionGraph` and keeps
the engine's dispatch path:

- `sose.workload.DecisionPoint(name, candidates, bounds)`, declared in
  `WorkloadSupport.decision_points`. Construction refuses a point whose candidates
  the case chart excludes from sampling or does not weight explicitly.
- `WorkloadSpec.decisions`: per-point weight overrides, validated against the
  candidates and bounds at initialization (FR-5 applies).
- `reconcile_cases(..., run)` receives a `WorkloadRun`; `run.decide(engine, case,
  point, visit=0)` chooses among the enabled candidates and dispatches the choice
  through `Engine.dispatch`.
- The draw is `uniform(stream="workload/" + stream, entity_id=(domain, index),
  mechanism="decision:<point>:<visit>")` from the workload's fixed seed: the
  existing `Engine.choose_transition()` keys its draw by tick and uses the domain's
  mutable seed, which a `tick_step` or `random_seed` change would alter.
- The tutorial reference samples `admission` (start 0.9, cancel 0.1).
- `visit` distinguishes repeated decisions of one case at one point. It may be
  any non-negative integer below the case's current version; a domain whose
  cases loop (ITSM reopen, #700) keys it by the case version at the decision, so
  a retried decision reuses its key and a later round never does.

Domain decision points belong to #700 and #742–#744; aggregate frequency claims
to #699.

## 14. Ground truth for workload runs (#699)

`sose.workload.ground_truth.assess_job(job)` reads a finished or paused workload job and
returns one `ClaimResult` per claim, using the ADR-0003 taxonomy
(`GroundTruthClaim`, `GroundTruthKind`, `GroundTruthComparisonRule`):

- **Invariants** (`sose.workload.invariants.CHECKS`, `EXACT`, every run):
  index continuity, exactly one arrival transition per case, arrival replay
  (offsets and `arrived_at` recomputed from the configuration and seed up to the
  observed window), transition precedence (each event leaves the case's current
  state along an edge of the case chart, and the stored state is the chain's end)
  and the horizon.
- **Mechanistic claims**, derived only from the configuration:
  - the arrival count: exact for `deterministic` and `schedule` arrivals; for
    `poisson`, mean `rate × window` with an `ABSOLUTE_TOLERANCE` of `z·√mean`;
  - at a decision point declared `always_enabled`, each candidate's share: the
    normalized static weight `p`, tolerance `z·√(p(1−p)/n)`; forced 0/1 weights
    are `EXACT`.
- `StatisticalRule(z=4.0, min_expected=10.0)` is fixed before the run. A claim
  whose expected count is below `min_expected`, whose weight is dynamic, whose
  point is not always enabled, or whose horizon `max_cases` can bind is
  **ineligible**: reported with the reason, neither passed nor failed. Offered
  load is ineligible for a domain that declares no service model (§14.1), such
  as the tutorial reference.
- `pool_results(runs)` counts outcomes per claim across seeds and refuses claims
  whose expectations differ. Results of different claims are never combined.

Decisions are counted from the command id
`decision_command_id(owner, case, point, visit)`, which equals the id the engine
derives for the dispatched command. Mutation tests (a lost arrival, a wrong
predecessor, a shifted arrival, a biased draw, …) must each fail a named claim.

### 14.1 Offered load (#700)

`WorkloadSupport.service_model` is an optional `(spec) -> ServiceModel | None`.
A `ServiceModel` names the case attribute that holds each case's first-round
service `S`, its time unit, `E[S]` and `E[S²]`, all read from the spec.
`sose.workload.service.attribute_service_model(name, unit=..., default=...)`
derives them for a `uniform` (`E[S] = (a+b)/2`, `E[S²] = (a²+ab+b²)/3`) or
`constant` attribute, and from `default` when the spec omits the attribute. ITSM
declares `handle_minutes` in minutes with default 30.

The claim `workload.mechanistic.offered_load` (unit: erlangs over the observed
window `T`) compares `Σ S_i / T` over the cases whose arrival transition is in
the window, with each `S_i` read from the persisted case attributes, to:

- Poisson arrivals: `λT·E[S] / T`, tolerance `z·√(λT·E[S²]) / T` (the variance
  of a compound Poisson sum). `λT` and its eligibility are the arrival-count
  claim's: ineligible below `min_expected` or when `max_cases` can bind.
- Fixed arrivals (`deterministic`, `schedule`): `N·E[S] / T` with `N` the
  configured count in the window, tolerance `z·√(N·Var S) / T`. A constant `S`
  gives the exact product (a float-rounding floor only); a random `S` needs
  `N ≥ min_expected`.
- No service model, an attribute absent without a default, a distribution
  without moments (categorical, possibly negative, non-numeric), or an empty
  window: ineligible.

It is first-round work only: reopened rounds and escalation time are outcomes
of sampled decisions and are not part of the offered load.

### 14.2 ITSM support metrics (#700)

`sose.examples.itsm.workload_metrics.job_support_metrics(job)` computes the
support metrics of an ITSM workload job only from persisted records: the
`entity.state_transition` events of the workload incidents (`trigger`,
`from_state`, `to_state`, `occurred_at`), the `itsm_workload.reservation_released`
events, the reservations still held and the resource definitions. No wall-clock
time is read. The window is `[start_at, observed_until]` (the configured start
and the last completed tick); the population of every incident metric is the
incidents whose `arrive` transition is in the window. Reconciler actions run at
tick boundaries, so assignment, resolution and releases are quantized by
`tick_step` (§3.4).

| Metric | Definition | Unit |
|---|---|---|
| Volume | incidents with an `arrive` transition in the window | incidents |
| First response | first `assign` − `arrive` (not triage: triage happens at the next tick for every incident, with or without a free agent); incidents not yet assigned are `censored` | minutes |
| Resolution time | first transition into `resolved` − `arrive`; incidents not yet resolved are `censored` | minutes |
| Escalation rate | incidents with ≥ 1 `escalate` / incidents with ≥ 1 outcome decision (a transition out of `worked`) | share of incidents |
| Reopen rate | incidents with ≥ 1 `reopen` / incidents with ≥ 1 closure decision (a transition out of `resolved`) | share of incidents |
| First-response SLA breach | breached when the first `assign` is after `arrive + sla_delay`, or there is none and that deadline is before the window end; a response at the deadline meets it; not assigned with the deadline ahead is `pending`, outside the denominator. `sla_delay` is the declared deadline read from the job configuration (`ITSMConfig.sla_delay`) | share of incidents with a known outcome |
| Backlog | step series: incidents in `opened`, `triaged` or `waiting` (open and not yet assigned, including reopened incidents queued again; `waiting`, §14.3) after every transition at that time | incidents |
| Utilization | per resource, held time of its reservation intervals clipped to the window, over `capacity × window` (capacity of the persisted resource definition) | share of capacity-time |

Released reservations leave no record in the reservation store, so the ITSM
workload appends one `itsm_workload.reservation_released` event before each
release: the reservation id, request id, resource and `acquired_at` of the
persisted reservation, and the logical release time. It is keyed by the
reservation and its grant time, so a retried tick does not write it twice. A
reservation still held at the window end is an open interval cut at the window
end. Utilization never uses nominal capacity alone or the configured load.

Weights are model parameters: escalation and reopen rates are outcomes to be
compared with them, never estimates of them.

### 14.3 ITSM customer contacts and first-contact resolution (#709)

Contacts are modelled only in workload mode and only for incidents whose spec
declares the `customer` attribute (`categorical` or `constant`): declaring it is
the opt-in. The canonical `itsm_incident` reference never records contacts, and
a workload run without `customer` keeps its records (no contact events, no
`follow_up` decisions).

A contact is one customer-initiated interaction about one incident; it is not
the incident and not the customer. `sose.examples.itsm.contacts` records it as
append-only events with `entity_type = itsm_workload_contact` and the
deterministic identity `(incident, sequence)`:

| Record | Logical timestamp | Payload |
|---|---|---|
| `itsm_workload.contact_received` | `received_at`: the arrival (reason `initial`), the decision tick (`follow_up`, `reopen`) | `contact_id`, `incident_id`, `customer_id`, `sequence`, `reason`, `cause`, `received_at` |
| `itsm_workload.contact_responded` | `responded_at`: the incident's next `assign` at or after receipt (an agent was granted; triage is not a response) | `contact_id`, `incident_id`, `responded_at` |

Follow-up and reopen contacts carry the deciding command's id
(`decision_command_id`) as `causation_id`, the command that also caused the
incident's `follow_up` or `reopen` transition. Each record is written before the
transition that follows from it and is keyed by identity (and the contact's
`cause`, the decision visit), so a retried tick neither loses nor duplicates it;
the contact choice is the same seeded draw the dispatch makes.

The workload chart gains a `waiting` state and the sampled decision point
`follow_up` (`always_enabled`): candidates `follow_up` (the customer contacts
again) and `wait`, declared weights 0.25 and 0.75, overridable through
`[domain.workload.decisions]`. It is taken at most once per round, by a case
with a customer identity that is still `triaged` and unassigned at a tick
boundary after the one at which it was queued; both events move it to
`waiting`, which counts in the backlog like `triaged`.

`sose.examples.itsm.contact_metrics.job_contact_metrics(job, fcr_window=24h)`
reads only persisted records; window and population are §14.2's. An incident is
linked when it has a customer identity and its first contact (sequence 1,
`initial`) is recorded at its arrival; any unlinked incident in the population
makes the contact metrics non-exact (value `None`, `unlinked` > 0).

| Metric | Definition | Unit |
|---|---|---|
| Contacts per incident | contacts received by the window end, per linked incident | contacts |
| Contact response | `responded_at` − `received_at` of every contact; unanswered contacts are `censored` | minutes |
| First response (contacts) | the first contact's response; equals §14.2's first response | minutes |
| First-contact resolution | resolved on first contact: the incident's `close` (terminal) is at or before first contact + `fcr_window` and it has exactly one contact. Not: a second contact received by the window end, a close after the deadline, or no close with the deadline at or before the window end. Otherwise `pending`, outside the denominator | share of linked incidents with a known outcome |

FCR does not use the absence of escalation or reopen: an escalated incident
closed with one contact is resolved on first contact, and an incident with a
follow-up contact is not even if it was never escalated or reopened. A reopened
incident stays one incident in the denominator; its earlier contacts are kept.

### 14.4 Multi-seed statistical characterization (#906)

§14 makes per-run claims. `sose.examples.workload_characterization_runner.characterize`
runs one configuration under a fixed seed list and reads back what the runs stored
(`observe_job`); the pure `sose.workload.characterization` pools those observations
and tests each quantity against the expectation derived from the configuration alone.
It imports nothing from `sose.jobs`, `sose.backends` or `sose.persistence`. A
mechanistic expectation is not empirical truth, and a sample is not the policy;
the report shows both. Generator semantics and canonical mode are unchanged.

| Quantity | Source (§14 claim) | Test |
|---|---|---|
| `arrivals.total` | `workload.mechanistic.arrival_count` | two-sided exact Poisson test of the pooled count, mean `Σ rate × span` (exact count for fixed arrivals) |
| `arrivals.dispersion` | `workload.mechanistic.arrival_count` | two-sided index of dispersion `Σ(x−x̄)²/x̄ ~ χ²(k−1)` over equal intervals of every seed |
| `decision.<point>.shares` | `workload.mechanistic.decision.<point>.<event>` | chi-square goodness of fit to the normalized weights, df = candidates − 1, every expected count ≥ 5; zero weights are exact |
| `service.values` | `workload.mechanistic.offered_load` | one-sample KS against the declared uniform; a constant is exact |
| `service.durations` | `workload.mechanistic.offered_load` | the same test on a declared `ServiceProbe` transition pair, kept only for rounds started at least the longest service before the window end (no censoring) |

A quantity without a mechanistic expectation (contention-shaped waits, Fleet
service) is reported `not_derivable` with its reason, never tested. Too little
evidence is `insufficient`, never a pass: an expected count below 5 in any
chi-square cell or dispersion interval, or fewer than 20 KS values.

**Aggregate verdict.** `reject` if any quantity rejects (a statistical test or an
exact check); otherwise `insufficient` if any statistical quantity is
insufficient; otherwise `pass`. `not_derivable` quantities are listed but do not
affect the aggregate, since they are out of scope by declaration. The default
suite asserts `pass` for both domains at `CI_SEEDS`.

Statistics are pure Python (no scipy): chi-square and Poisson tails through the
regularized incomplete gamma function, and the KS tail through the
Dvoretzky-Kiefer-Wolfowitz bound with Massart's constant, `P(D_n ≥ d) ≤ 2e^(−2nd²)`,
which is conservative for every `n`. Each is pinned by unit tests against
published tables (NIST chi-square, Poisson, Massey's KS critical values). The
level is exact for the Poisson count test and conservative for KS (DKW), for any
sample size; the chi-square goodness-of-fit and dispersion tests are asymptotic,
so their level holds approximately under the expected-count floor of 5.

**False alarms.** Each characterization has a family-wise budget α = 0.01, split
by Bonferroni over the `m` statistical tests (ITSM `m = 7`, Fleet `m = 2`), so each
test rejects at p ≤ 0.01/m. Whether a quantity is statistical, hence `m`, depends only on the
configuration; an exact check that fails within a statistical quantity still
rejects. Exact checks
cannot reject a correct generator and spend no budget. The seed lists are fixed in
`sose.examples.workload_characterization` before any run: `CI_SEEDS` (8 seeds) in
the default suite, `SCALE_SEEDS` (200 seeds) under `slow`. The generator is
deterministic for a seed, so CI cannot flake: α bounds the probability that a
list chosen in advance rejects a correct configuration, and the same list gives
the same report, byte for byte. A failure means the generator or its expectation
changed; the seed list is never re-drawn to make it pass.

**Power.** A planted bias, generated with other weights while the expectation keeps
the reference (`characterize(..., generated=...)`), must be rejected: ITSM
`outcome` 0.8/0.2 → 0.6/0.4 at the CI scale, and 0.75/0.25 at scale. Every
passing test reports the smallest effect it detects with power 0.9.

**Domains.** ITSM covers arrivals, the `outcome`, `closure` and `follow_up` shares,
`handle_minutes` and the `start → work` transition, which the domain schedules
exactly `handle_minutes` after `start`. Fleet declares no decision point and no
service model: it contributes arrivals only, and its report says so.

**Report.** `report` (and `characterize`) return plain data (`sose.workload.characterization.v1`);
`render_json` and `render_markdown` render it. Per quantity: sources, test,
expected value, observed distribution summary, statistic, p-value or bound (and
its kind: exact, asymptotic or bound), verdict and power.
`python -m sose.examples.workload_characterization OUT_DIR [--scale]` writes both.

## 15. Open questions

| Question | Proposed answer |
|---|---|
| Does adding a pre-arrival state to an existing chart change canonical bytes or frozen digests? | Avoided in the reference: workload cases use a separate type and chart. Each adopting domain decides, checked by the byte-identity gate (#702). |
| Does the workload cursor entity belong in the exported data product? | Decided by the export contract (#750). |
| With a domain warehouse, where does the cursor entity live? | Not supported yet (§4.2); a follow-up keeps it in the authoritative engine store. |
