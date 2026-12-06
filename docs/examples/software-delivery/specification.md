# Software delivery — Reference specification

**Status: executable reference domain, admitted by `metric_domain_catalog()` (see [README](README.md)).**

Issue #735, a child of #711. The metric plan is #704 and
[`metric-catalog-derivation.md`](../../architecture/metric-catalog-derivation.md).
Workload mode follows ADR-0012 and #697–#699. The code is in
`src/sose/examples/software_delivery/`.

## 1. Purpose and scope

The domain models how a change reaches production and what happens when it
breaks production: a change request is reviewed and built by continuous
integration (CI), merged, released as a versioned artifact, rolled out to
production and watched for a bake window. A deployment that breaks production
opens an incident, which the on-call responder resolves by rolling back or by
shipping a hotfix through the same pipeline. These are the causes behind the
DORA-style Engineering metrics of the catalog: deployment frequency, change
lead time, change failure rate, failed-deployment recovery time, rework rate,
release success and availability.

In scope: change review rounds, CI runs, merges, releases, rollout attempts and
their retries, bake windows, production failures, incidents, rollbacks,
hotfixes and the fallback from a failed hotfix to a rollback.

Out of scope, by decision: request traffic to the service (so `error_rate` is
not derivable, section 14), infrastructure outages that no deployment causes,
change freezes, feature flags, multiple environments before production
(staging is folded into CI), and the artifact stack (a rollback is modelled as
a revert deployment that removes the faulty releases and keeps the others).
The issue's word "request" is read as *change request*; no service request is
simulated.

### Finite resources (each one really binds)

| Resource | Default capacity | Held by | From – until | Why it binds |
|---|---|---|---|---|
| `ci_runner` | 1 (`ci_runners`) | a CI pipeline run | `start` – the boundary after `succeed`/`fail` | a shared build fleet: builds queue for runners, and the wait is part of lead time |
| `production_deploy_lock` | 1 (`deploy_slots`) | a deployment | `begin` – the boundary after `abort`/`verify`/`fail` | production is changed by one rollout plus its bake window at a time, so a failure can be attributed to one release; deployments serialize behind it |
| `on_call_responder` | 1 (`responders`) | an incident | `engage` – the boundary after `restore` | one primary on-call engineer: a second incident waits until the first is restored |

Remediation work (a rollback deployment, a hotfix's build and deployment)
requests with priority 10, routine work with priority 100: a rollback overtakes
a routine deployment that queued before it (tested). Reviewers are not a
modelled resource: review time is a configured delay, because review queueing
is not what any catalog metric reads and inventing a reviewer pool would add
an unobserved capacity parameter. The domain owns no money, people or
inventory beyond these three.

## 2. Operational story

1. A developer submits a change (`delivery_change`, `drafted -> in_review`).
2. After `review_time` the reviewer approves it, requests changes (the author
   revises for `revision_time` and resubmits, starting a new round) or the
   change is abandoned.
3. An approved change gets a CI pipeline run (`delivery_pipeline_run`) that
   waits for a `ci_runner`, runs for `ci_time`, and passes or fails. A pass
   merges the change; a failure sends it back to revision.
4. A merged change becomes a release (`delivery_release`, a versioned
   artifact) with a first deployment attempt (`delivery_deployment`), which
   waits for the `production_deploy_lock`.
5. The rollout takes `rollout_time` and either goes live or aborts (the
   deployment tooling's health check stops it before traffic shifts). An
   aborted attempt is retried, up to `max_rollout_attempts`; then the release
   and its change are withdrawn.
6. A live deployment is watched for `bake_time`. It is verified (the release is
   certified stable) or it fails: the release broke production.
7. A failure opens an incident (`delivery_incident`) at the next boundary. The
   incident waits for the `on_call_responder`, who engages with a method:
   - **rollback**: a rollback deployment (under the lock, `rollback_time`)
     removes the faulty release; service is restored when it goes live; the
     release is `rolled_back` and its change `reverted`;
   - **hotfix**: the responder writes a hotfix change, approved by an
     expedited review after `hotfix_time`, built by CI (priority) and rolled
     out (priority). Service is restored when the hotfix deployment passes its
     bake window; the faulty release is `patched`. A hotfix whose build fails,
     whose rollout is withdrawn or whose deployment fails makes the responder
     fall back to a rollback, which removes every faulty release of the flow.

Everything one root change causes is its **flow**; `flow_id` on every entity is
the root change's id.

## 3. Domain entities

| Entity type | Meaning | Key attributes (set at creation unless noted) |
|---|---|---|
| `delivery_change` | a change request (pull request) | `flow_id`, `kind` (`feature`/`hotfix`), `incident_id` (hotfix only), `submit_at`, `round` and `builds` (counters advanced by transitions), `deployment_id` (written by `deploy`) |
| `delivery_pipeline_run` | one CI run of a change's current build | `change_id`, `ordinal`, `kind`, `runner_reservation_id` (written by `start`) |
| `delivery_release` | a versioned artifact of one merged change | `change_id`, `kind`, `incident_id` (hotfix only), `patched_by` (written by `patch`) |
| `delivery_deployment` | one rollout attempt, or one rollback | `kind` (`release`/`rollback`), `release_id`, `change_id`, `incident_id` (set for remediation), `attempt`, `lock_reservation_id` |
| `delivery_incident` | a production failure caused by one deployment | `deployment_id`, `release_id`, `detected_at` (the cause's `fail` time), `method` and `fell_back` (written by `engage`/`fall_back`), `restored_by` |

Identities are deterministic (`identity.py`): a run is keyed by its change and
ordinal, a release by its change, a deployment by its release and attempt, an
incident by the deployment that failed, a hotfix change and a rollback by the
incident. A retried planning step therefore finds the record it saved.

## 4. Persistent data model / ERD

### 4.1 Business entities ERD

```mermaid
erDiagram
    DELIVERY_CHANGE ||--o{ DELIVERY_PIPELINE_RUN : "is built by"
    DELIVERY_CHANGE ||--o| DELIVERY_RELEASE : "becomes"
    DELIVERY_RELEASE ||--|{ DELIVERY_DEPLOYMENT : "is rolled out by (attempts)"
    DELIVERY_DEPLOYMENT ||--o| DELIVERY_INCIDENT : "opens when it fails"
    DELIVERY_INCIDENT ||--o| DELIVERY_CHANGE : "hotfix written for"
    DELIVERY_INCIDENT ||--o| DELIVERY_DEPLOYMENT : "rollback written for"
```

### 4.2 Durable operational ERD

Entities, the `entity.state_transition` event log, durable commands and
scheduled work (each keyed by target, target version and event), resource
definitions, demands and reservations. Workload mode adds the
`software_delivery_workload_change` case entity and the workload cursor.

### 4.3 Persistence ownership

All records belong to the job (`owner_id`). The domain writes nothing outside
its own entity types and resources.

## 5. StateCharts

All charts set `allow_event_without_transition = False`: an event the state or
a guard does not allow raises, so a wrong step is an error and never a no-op.

| Chart | States (final in bold) | Transitions and guards |
|---|---|---|
| `ChangeChart` | drafted, in_review, revising, approved, merged, deployed, **abandoned**, **withdrawn**, **reverted** | `submit`; `approve`; `request_changes`; `resubmit` (round + 1); `abandon` from in_review or revising; `merge` **guard**: the passed run of the current build (`pipeline_run_id` = run of `builds`, `run_state` = passed); `reject_build` **guard**: the failed run of the current build; `deploy` **guard**: a `deployment_id`; `withdraw` **guard**: `release_state` = withdrawn; `revert` **guard**: a `rollback_id` |
| `PipelineRunChart` | queued, running, **passed**, **failed** | `start` **guard**: a granted runner `reservation_id`; `succeed`; `fail` |
| `ReleaseChart` | candidate, live, faulty, **stable**, **withdrawn**, **rolled_back**, **patched** | `promote` and `fault` **guard**: a `deployment_id`; `certify`; `withdraw`; `roll_back` **guard**: a `rollback_id`; `patch` **guard**: another release's id (`hotfix_release_id`) |
| `DeploymentChart` | queued, rolling_out, baking, **aborted**, **verified**, **failed** | `begin` **guard**: a granted lock `reservation_id`; `go_live`; `abort`; `verify`; `fail` |
| `IncidentChart` | open, mitigating, **restored** | `engage` **guard**: a granted responder `reservation_id` and `method` in {rollback, hotfix}; `fall_back` (self) **guard**: method is hotfix (sets rollback); `restore` **guard**: its own remediation — the rollback deployment of this incident, or a deployment of this incident's hotfix release |

### 5.2 Workload change chart (`software_delivery_workload_change`)

`pending -arrive-> active -complete-> completed`, and on `active` one
self-transition per sampled event: `approve_change`, `request_changes`,
`abandon_change` (point `review`); `pass_build`, `fail_build` (`build`);
`complete_rollout`, `abort_rollout` (`rollout`); `pass_bake`, `fail_bake`
(`bake`); `roll_back`, `hotfix` (`recovery`). Declared weights: 0.7/0.25/0.05,
0.85/0.15, 0.95/0.05, 0.85/0.15, 0.6/0.4 (assumed).

## 6. Process specifications

### 6.1 Happy path (default configuration, 15-minute ticks)

Two changes are drafted at 09:00 and submitted at the 09:15 boundary. Both are
approved at 13:15. One runner: the first build runs 13:15–13:45, the second
waits and runs 13:45–14:15. The first change merges at 13:45, takes the lock
and goes live at 14:05 (promote, deploy and go_live share that instant), is
verified at 16:05 and certified at the 16:15 boundary, where the second
deployment gets the lock; it goes live at 16:35 and is verified at 18:35.
Lead times: 4 h 50 min and 7 h 20 min.

### 6.2 Sad paths

| Sad path | Configuration | Outcome |
|---|---|---|
| changes requested / build failed | `reviews`, `builds` | revision rounds; a failed run sends the change back to review |
| change abandoned | `reviews` ending in `abandon` | change `abandoned`, no build |
| rollout aborted and retried | `rollouts=["abort","complete"]` | second attempt verified |
| release withdrawn | `rollouts=["abort"]` | both attempts aborted; release and change `withdrawn`; no incident |
| deployment failed, rolled back | `bake="fail"`, `recovery="rollback"` | incident restored at the rollback's go_live; release `rolled_back`, change `reverted` |
| deployment failed, hotfixed | `recovery="hotfix"` | restored when the hotfix deployment is verified; release `patched` |
| hotfix build failed / hotfix withdrawn / hotfix failed in production | `hotfix_build`, `hotfix_rollouts`, `hotfix_bake` | `fall_back`, then rollback of every faulty release; a failed hotfix opens no second incident |
| capacity contention | `ci_runners`, `deploy_slots`, `responders` | builds, deployments and incidents wait; remediation overtakes routine deployments |
| crash after any saved step | (fault injection) | the recovered tick yields byte-identical records |

## 7. Commands and domain events

Every state change is a chart transition dispatched by the `Engine` as a
command (keyed by target id, target version and event) and recorded as an
`entity.state_transition` event with its trigger and logical `occurred_at`.
Outcomes due later are durable scheduled commands at their exact time.

## 8. Invariants

Checked after every boundary in the tests (`invariants.py`), in both modes:

1. `capacity_respected`: no resource has more reservations than its capacity.
2. `work_holds_its_resource`: every `running` run holds a runner, every
   `rolling_out`/`baking` deployment holds the lock, every `mitigating`
   incident holds a responder — and no finished work holds anything.
3. `shipped_changes_passed_ci`: every merged, deployed, reverted or withdrawn
   change has a passed run for its last build (guard-backed).
4. `incidents_follow_failures`: every incident's cause is a failed deployment
   that failed before the incident was opened.

## 9. Durable truth and ownership

Durable truth is the entities, the event log, the commands and scheduled
work, and the resource demands and reservations. The backend (SimPy) is
ephemeral and rebuilt from them at every tick.

## 10. Restart semantics

A job restarted at every trigger, a job that crashes after any saved step and
recovers, and the same job on SQLite and PostgreSQL hold byte-identical
entities, events, reservations and demands (e2e and workload tests). Planning
steps only act while their target is in the expected state; a resource is
released before its holder's owner moves on, so a retried step never leaks one.

## 11. Scenario specification

No external scenario hooks: every sad path is a configuration of the canonical
`ChangeSpec` or a workload decision weight.

## 12. Time semantics

The reconciler runs at tick boundaries. A step plans its target's next
transition from the time the target entered its current state, so review,
revision, CI, rollout, bake and recovery times are exact; the release's
`promote` and the change's `deploy` are scheduled at the deployment's
`go_live` instant, and the incident's `restore` at the remediation's
`go_live` (rollback) or `verify` (hotfix). Waiting for a resource, opening an
incident and releasing a resource happen at boundaries, so waits are quantized
by `tick_step` (TRD-0007 §3.4). A rollback's own `verify` is taken at the
boundary after it goes live.

## 13. Configuration (`SoftwareDeliveryConfig`)

| Field | Default | Meaning |
|---|---|---|
| `tick_step` | 15 min | planning boundary |
| `ci_runners`, `deploy_slots`, `responders` | 1, 1, 1 | resource capacities |
| `review_time`, `revision_time` | 4 h, 6 h | review and revision delays |
| `ci_time`, `rollout_time`, `bake_time` | 30 min, 20 min, 2 h | build, rollout and bake durations |
| `rollback_time`, `hotfix_time` | 10 min, 1 h | rollback rollout; hotfix authoring plus expedited review |
| `max_rollout_attempts` | 2 | attempts before a release is withdrawn |
| `changes` | two default changes | canonical `ChangeSpec`s: `key`, `submit_after`, `reviews`, `builds`, `rollouts`, `bake`, `recovery`, `hotfix_build`, `hotfix_rollouts`, `hotfix_bake` |
| `auto_progress` | true | pause switch |

Every value is an assumed model parameter (EvidenceClass `assumed`). A scripted
path that could not end (a last review of `request_changes`, a last build of
`fail` after a last approval) is refused.

## 14. Metrics: derivability, formula, timestamps and evidence

Computed by `metrics.py` from persisted transitions only, in the window
`[start_at, observed_until)`. Attributes read: deployment `kind` and
`incident_id`, incident `deployment_id` — each set when the record is created,
saying why it exists, never how it ended. No decision, no case state and no
scripted outcome is read; a test removes every other attribute and every
workload case and gets the same values. Evidence class of every value:
`observed` (of the simulation); the parameters behind it are `assumed`.

| Metric | Status | Formula | Timestamps | Ground truth (workload) |
|---|---|---|---|---|
| `engineering.deployment_frequency` | derived | deployments that went live / window days | `go_live` | none: depends on arrivals and queueing |
| `engineering.change_volume` | derived | changes deployed (feature and hotfix) | change `deploy` | none |
| `engineering.change_lead_time` | derived | median of (deploy − submit), hours | `submit`, `deploy` | none; assumption: lead time starts at submission (first commit not modelled) |
| `engineering.change_fail_rate` | derived | release deployments that `fail` / release deployments that `verify` or `fail` (rollbacks excluded) | `verify`, `fail` | mechanistic: `bake.fail_bake` |
| `engineering.deployment_rework_rate` | derived | live remediation deployments (rollbacks and hotfix rollouts) / live deployments | `go_live` | none |
| `engineering.failed_deployment_recovery_time` | derived | median of (incident `restore` − causing deployment `fail`), hours | `fail`, `restore` | none; assumption: impact counted from detection |
| `engineering.release_success_rate` | derived | releases `certify` / releases concluded (`certify`, `roll_back`, `patch`, `withdraw`) | those transitions | mechanistic: `(1 − rollout.abort_rollout^m)(1 − bake.fail_bake)`, `m` = `max_rollout_attempts` |
| `engineering.service_availability` | **proxy** | 1 − (union of [fail, restore) intervals) / window | `fail`, `restore` | none; assumptions: only deployment-caused outages exist; impact starts at detection |
| `engineering.error_rate` | **not derivable** | failed requests / requests | — | no request traffic is simulated |

The other three Engineering metrics (`incident_count`, `incident_rate`,
`mean_time_to_recover`) are tier 1 in `itsm`; this domain's incidents are only
the deployment-caused subset (`metric_catalog.OWNED_ELSEWHERE`).

A metric whose population is empty is `not_computable` with a reason, never 0.

### 14.1 Mechanistic ground truth

`ground_truth.assess_delivery_job` makes one claim per metric. The two
eligible claims follow from the normalized decision weights because every
candidate of their decision points is always enabled and each counted unit
takes them independently: one bake decision per release deployment that goes
live; up to `m` rollout decisions per release (hotfix releases included). The
observed share is compared within `z` binomial standard deviations; a claim is
ineligible below the rule's minimum expected count. The other seven claims are
ineligible with their reason.

## 15. Process audit

`process_audit.process_manifest()` declares PC5 (observable): entities,
charts, happy and sad paths, the three finite resources and their contention,
time semantics, durable state, restart equivalence, replay idempotence,
reconciliation, fault recovery, KPIs and this specification. It has no
cross-domain contract, so not PC6. The domain is not in `builtin_catalog`, the
reference conformance catalog, the organization matrix or the built-in
process audit, whose sets are pinned by the #702 baseline and need a reviewed
decision.

## 16. Executable evidence

| Evidence | Test |
|---|---|
| guards | `tests/unit/sose/examples/software_delivery/test_software_delivery_statecharts.py` |
| configuration | `tests/unit/sose/examples/software_delivery/test_software_delivery_config.py` |
| metric formulas, catalog, no outcome attribute | `tests/unit/sose/examples/software_delivery/test_software_delivery_metrics.py` |
| process manifest | `tests/unit/sose/examples/software_delivery/test_software_delivery_process_audit.py` |
| happy path | `tests/integration/sose/examples/software_delivery/test_software_delivery_happy_path.py` |
| sad paths | `tests/integration/sose/examples/software_delivery/test_software_delivery_sad_paths.py` |
| resources and contention | `tests/integration/sose/examples/software_delivery/test_software_delivery_resources.py` |
| restart, crash, SQLite, PostgreSQL | `tests/e2e/sose/examples/software_delivery/test_software_delivery_restart_equivalence.py` |
| workload, ground truth | `tests/integration/sose/workload/test_software_delivery_workload.py` |

## 17. Ambiguities the domain does not resolve

- Whether a change freeze applies while an incident is open (not modelled:
  routine deployments continue).
- What a rollback removes when later releases sit on top of the faulty one
  (modelled as a revert of the faulty releases only).
- When user impact starts (modelled from detection).
