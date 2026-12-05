# PRD-0007 — Seeded workload mode for domain references

- **Status:** Draft
- **Owner:** SOSE maintainers
- **Created:** 2026-12-05
- **Last updated:** 2026-12-05
- **Related TRDs:** [TRD-0007](../../technical/requirements/trd-0007-seeded-domain-workload-mode.md)
- **Related ADRs:** [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md) (Accepted), [ADR-0003](../../architecture/decisions/adr-0003-ground-truth-taxonomy.md), [ADR-0011](../../architecture/decisions/adr-0011-deprecation-policy.md)
- **Related issues/PRs:** #703 (tracking), #697–#702, #742–#744, #712

## 1. Problem

Every builtin domain reference runs exactly one configured case per job. Its happy
or sad path is chosen by configuration. The data is exact and explainable, but a
population metric (a rate, a duration distribution, a utilization) computed over it
is always 0, 1 or a single value. The metric catalog derivation
(`docs/architecture/metric-catalog-derivation.md`) names this as the first blocker
for every population metric. Analysts who consume SOSE data cannot get volume or
variation without leaving SOSE, and doing that loses the causal evidence SOSE exists
to provide.

## 2. Users and use cases

- **Analytics and metric authors** (meta_metrics, ADR-0005 consumers) need many
  cases per run, with arrivals over time and branch variation, to compute and
  validate population metrics.
- **Domain authors** need one shared mechanism for arrivals instead of writing
  bespoke loops per domain.
- **Operators** run workload jobs exactly like canonical jobs: `sose apply`, then
  one logical tick per trigger from cron, Airflow or Kubernetes.

## 3. Goals

- A job can opt into a workload: an arrival process and a horizon, declared in
  configuration, generate many cases of one domain over logical time.
- The same configuration and seed reproduce the same stored data. A run restarted
  at every trigger equals a continuous run.
- Canonical reference jobs (no workload configured) keep byte-identical stored data.

## 4. Non-goals

- Sampled StateChart transitions at decision points (#698).
- Ground-truth claims and tolerances for workload runs (#699).
- Domain integrations beyond one reference vehicle: ITSM (#700) and Operations
  (#742–#744) are separate deliveries.
- Changing any default. A workload never starts without explicit configuration.
- Exogenous input series (#710) and fault injection (#707).

## 5. Requirements

### Functional

- **FR-1:** A validated, versioned, domain-neutral `WorkloadSpec` declares an
  arrival process (`poisson`, `deterministic` or an explicit `schedule`), a horizon
  (a maximum case count, a logical end offset, or both) and optional per-case
  attribute distributions.
- **FR-2:** Each arrival is durable, scheduled work executed at its own logical
  time. It is recorded as a causal event.
- **FR-3:** Each arrival creates one case through the domain's own case
  constructor. The case's identity is deterministic and stable across restarts and
  worker counts.
- **FR-4:** Every random draw (inter-arrival times, attribute draws) comes from a
  counter-keyed stream scoped by seed, domain, stream and case index. No draw
  depends on execution order.
- **FR-5:** A workload configured for a domain that does not declare workload
  support is rejected at validation, before any state is written.
- **FR-6:** The workload specification is bootstrap-only: it cannot change after
  the job is initialized.
- **FR-7:** Discovery (`sose domains <name>`) states whether a domain supports
  workload mode and which case attributes it accepts.

### Quality / operational

- **QR-1:** Each trigger still advances exactly one logical tick. No hidden loop
  runs a workload to completion.
- **QR-2:** A job without a workload produces the same persisted bytes as before
  this change, on every authoritative adapter.
- **QR-3:** Restart equivalence: a run restarted after every trigger, and a run
  with a crash between the arrival commit and case materialization, equal a
  continuous run.
- **QR-4:** Per-tick cost is proportional to the arrivals in that tick, not to the
  arrivals so far.

## 6. Success metrics

| Metric | Baseline | Target | Measurement |
|---|---:|---:|---|
| Cases per run for a workload-enabled reference | 1 | configurable, ≥ 1000 in tests | integration test |
| Canonical persisted-byte differences | 0 | 0 | byte-identity gate (#702) and existing digests |
| Restart-equivalence mismatches | n/a | 0 | per-trigger restart test on memory, SQLite, PostgreSQL |
| Observed Poisson arrival count vs `rate × horizon` | n/a | within a pre-declared tolerance | statistical test across a seed sample |

## 7. Constraints

- ADR-0012 (Accepted): workload mode is additive and opt-in; canonical mode and
  frozen evidence stay byte-identical.
- Kernel invariants: no wall clock in domain logic; every draw from a scoped,
  seeded stream; every state change produces an immutable event; a tick commits
  only after its effects are durable.
- ADR-0011: any change to a default or a public contract follows the deprecation
  policy.
- Quality ratchet (ADR-0010): new modules respect the size and complexity limits.

## 8. User / system workflow

```mermaid
sequenceDiagram
  participant Op as Operator
  participant Job as Recurring job
  participant WL as Workload source
  participant Dom as Domain
  Op->>Job: sose apply (sose.toml with [domain.workload])
  Job->>WL: seed source, schedule arrivals of the first tick
  loop one trigger = one logical tick
    Job->>WL: due arrivals fire at their logical times (durable events)
    Job->>Dom: reconcile: materialize arrived cases via the case constructor
    Job->>WL: schedule arrivals of the next tick, until the horizon
    Job->>Dom: domain reconcile advances its cases
  end
```

## 9. Acceptance criteria

- [ ] `WorkloadSpec` validates arrival kinds, horizon and attribute distributions,
      and rejects unknown fields.
- [ ] A domain without workload support rejects a workload configuration with a
      clear error, and nothing is written.
- [ ] The reference vehicle domain produces N cases for a deterministic process
      and the expected count for an explicit schedule.
- [ ] Same seed and configuration produce identical stored data on memory,
      SQLite and PostgreSQL.
- [ ] Restart after every trigger, and a crash between arrival and
      materialization, equal a continuous run.
- [ ] Jobs without a workload keep their persisted bytes.
- [ ] The workload specification cannot be changed after initialization.

## 10. Rollout expectations

Additive. The capability ships behind explicit configuration; no migration of
existing jobs or data. Domains gain support one at a time (#700, #742–#744). The
final compatibility statement for ADR-0012 is the byte-identity gate (#702).

## 11. Risks and open questions

| Item | Impact | Resolution / owner |
|---|---|---|
| Cases are materialized at the end of the tick that contains their arrival | Up to one `tick_step` between arrival and first domain action | TRD-0007 §3.4: `arrived_at` is recorded exactly; domains schedule from it; the lag bound is documented and testable |
| Order-dependent RNG consumption | Breaks replay | Counter-keyed draws (TRD-0007 §6) |
| Case-identity collisions between jobs sharing a store | Corrupt data | Identity includes the job's owner ID (TRD-0007 §6) |
| Large workloads on PostgreSQL | Slower ticks | Benchmarks under #610; QR-4 bounds per-tick work |
