# Product usage — Reference specification

**Status: executable reference domain, admitted by `metric_domain_catalog()` (see [README](README.md)).**

Issue #731, a child of #711. The metric plan is #704 and
[`metric-catalog-derivation.md`](../../architecture/metric-catalog-derivation.md).
The code is in `src/sose/examples/product_usage/`.

## 1. Purpose and scope

The domain models a self-serve (product-led) SaaS product from the moment a user
signs up until the user stops using it. It is the process behind the catalog's
20 Product metrics. Those metrics include activation, onboarding, retention,
active users, sessions, feature adoption and trial or free-to-paid conversion.

**Inside the slice**

- a user signs up into a free trial of fixed length;
- a guided onboarding checklist, made of features flagged as onboarding steps;
- sessions with a start and an end, and feature uses inside them;
- an activation milestone: a configured number of key-feature uses within the
  first product days;
- a purchase, made at the end of a session: a trial conversion while the trial
  runs, or a free-to-paid upgrade after the trial has expired to the free tier;
- business exceptions: account closure (with an open or a planned session) and
  feature retirement.

**Outside the slice**

- Prices, invoices, billing, plan changes and cancellation of a paid plan. These
  belong to `subscription_saas` and to finance (#739, #741). The purchase is the
  handoff.
- Visitors before signup and acquisition cost. Signups are exogenous arrivals;
  visitors belong to the marketing funnel (#733).
- Finite resources. A self-serve product serves every session, so no capacity
  gates any transition. No resource is invented: the domain audits at PC2
  (section 13).

## 2. Operational story

A user signs up and its trial starts. At the next planning boundary (the next
tick, so at most one `tick_step` later) the product opens the user's trial,
onboarding and activation records, and the user's first session starts. The
product day of that session is the user's **first-session day**, its day 0.
Retention cohorts and the onboarding and activation windows count whole product
days from it.

During each session the user uses a few features. A use of an onboarding-step
feature ticks that step off the checklist. A use of a key feature counts towards
activation. When the checklist is complete within `onboarding_days`, onboarding
is **completed**; otherwise it **lapses**. When `activation_threshold`
key-feature uses happen within `activation_days`, the user is **activated**;
otherwise activation is **missed**.

On later days the user may come back for one session a day. In a session the
user may decide to buy. The purchase happens at the session's end. While the
trial runs it **converts** the trial. After the trial has **expired** to the
free tier, it **upgrades** the user. A user may also close the account, and the
product may retire a feature.

## 3. Domain entities

### ProductUser (`product_user`, canonical) and the workload user

**Responsibility:** the account and its signup time (`signed_up_at`). The
canonical user is `active` until it is `closed`. The workload user
(`product_usage_workload_user`) also records its sampled engagement and purchase
decisions (section 5.2).

**Does not own:** the trial, onboarding, activation or sessions.

### ProductFeature (`product_feature`)

**Responsibility:** the feature catalogue: `feature_key` and the
`onboarding_step` and `key_feature` flags from the configuration. A feature is
`available` until it is `retired`.

### ProductTrial (`product_trial`)

**Responsibility:** the free trial (`started_at`, `ends_at`) and its commercial
outcome: `converted`, `expired` (on the free tier), `upgraded` (bought from the
free tier) or `cancelled`. **Does not own:** prices or billing.

### ProductOnboarding (`product_onboarding`)

**Responsibility:** the checklist: `required_steps`, `completed_steps`,
`completed_at` (the time of the use that completed it), `deadline_at`, and its
outcome (`completed`, `lapsed` or `cancelled`).

### ProductActivation (`product_activation`)

**Responsibility:** `first_day` (the user's first-session product day),
`window_end_at`, `threshold`, `key_uses`, `milestone_use_id` and `milestone_at`
(the use that reached the threshold), and the outcome (`activated`, `missed` or
`cancelled`).

### ProductSession (`product_session`)

**Responsibility:** one visit: the user, its `day` after day 0, its product day,
its planned start and end, its feature uses, and whether the user decided to buy
in it. Its `start` and `end` transitions are the observed session times.

### ProductFeatureUse (`product_feature_use`)

**Responsibility:** one use of one feature in one session. Its `use` transition
is the observed use time. A use that never happens is `void`.

## 4. Persistent data model / ERD

### 4.1 Business entities ERD

```mermaid
erDiagram
    USER ||--|| TRIAL : "starts"
    USER ||--|| ONBOARDING : "works through"
    USER ||--|| ACTIVATION : "is tracked by"
    USER ||--o{ SESSION : "holds (at most one a day)"
    SESSION ||--o{ FEATURE_USE : "contains"
    FEATURE ||--o{ FEATURE_USE : "is used in"
```

Relationships are deterministic identities, not foreign keys. A trial,
onboarding or activation record is keyed by the user's ID. A session is keyed
by `(user, day)` and a use by `(session, ordinal)`. Each record also stores
`user_id`.

### 4.2 Durable operational ERD

```mermaid
erDiagram
    TRIAL ||--o| SCHEDULED_WORK : "expire at ends_at"
    TRIAL ||--o| SCHEDULED_WORK : "purchase at a session end"
    SESSION ||--o{ SCHEDULED_WORK : "start / end"
    FEATURE_USE ||--o| SCHEDULED_WORK : "use at planned_at"
    SCHEDULED_WORK ||--|| COMMAND : "executes"
    COMMAND ||--o| EVENT : "entity.state_transition"
    WORKLOAD_CURSOR ||--o{ WORKLOAD_USER : "creates (workload mode)"
```

`SimulationPosition` holds the job's logical time. Every future effect is a
durable `ScheduledWork` with its `Command`. No resource, Store or Container is
used.

### 4.3 Persistence ownership

| Business fact | Durable owner |
|---|---|
| signup time | user entity `signed_up_at` (the workload case's arrival) |
| session start and end | session `start` / `end` transition events |
| a feature use and its time | feature-use `use` transition event |
| a planned future effect | `ScheduledWork` + `Command` |
| checklist and key-use progress | onboarding / activation attributes, folded once per finished day |
| commercial outcome | trial transitions |
| a sampled decision (workload) | the workload user's decision transition, consumed once |

The SimPy backend is rebuilt from scheduled work at every tick and owns nothing.

## 5. StateCharts

State and event names match `statecharts.py` and `workload.py` exactly. No
canonical chart takes a sampled transition.

### 5.1 Canonical charts

```mermaid
stateDiagram-v2
    state "product_trial" as T {
        [*] --> active
        active --> converted : purchase
        active --> expired : expire
        expired --> upgraded : purchase
        active --> cancelled : cancel
        expired --> cancelled : cancel
    }
```

| Chart | Current state | Command | Preconditions | Next state | Durable evidence |
|---|---|---|---|---|---|
| user | active | close | the user deletes the account | closed | close event |
| feature | available | retire | — | retired | retire event |
| trial | active | purchase | a session in which the user decided to buy has ended | converted | purchase event at session end |
| trial | active | expire | `ends_at` reached | expired | expire event at `ends_at` |
| trial | expired | purchase | as above | upgraded | purchase event |
| trial | active, expired | cancel | account closed | cancelled | cancel event |
| onboarding | in_progress | complete | `completed_at` set by folding | completed | complete event |
| onboarding | in_progress | lapse | `deadline_at` reached, not completed | lapsed | lapse event |
| onboarding | in_progress | cancel | account closed | cancelled | cancel event |
| activation | tracking | activate | `milestone_at` set by folding | activated | activate event |
| activation | tracking | miss | `window_end_at` reached, no milestone | missed | miss event |
| activation | tracking | cancel | account closed | cancelled | cancel event |
| session | scheduled | start | `planned_start_at` | open | start event |
| session | open | end | `planned_end_at`, or account closed | ended | end event |
| session | scheduled | cancel | account closed | cancelled | cancel event |
| feature use | planned | use | `planned_at` | used | use event |
| feature use | planned | discard | account closed or feature retired | void | discard event |

Every other event is refused: the state and the event log are unchanged.

### 5.2 Workload user chart (`product_usage_workload_user`)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> active : sign_up
    active --> active : return_visit / stay_away / buy / defer_purchase
    active --> abandoned : abandon
```

Default weights, all **assumed**:

- `engagement` decision: `return_visit` 0.4, `stay_away` 0.5, `abandon` 0.1;
- `purchase` decision: `buy` 0.05, `defer_purchase` 0.95.

`[domain.workload.decisions]` can override them. `abandoned` is **latent**: a
real product never observes it. No metric reads it, nor any decision.

## 6. Process specifications

### 6.1 Happy path (canonical default configuration)

1. **Signup.** Seeding creates the user at `start_at` (2027-05-03 09:00 UTC)
   and the feature catalogue.
2. **Enrolment (10:00, the first boundary).** One transaction creates the
   trial (ending at day 14), onboarding (deadline day 14) and activation
   (window ends at day 7). The trial's `expire` is scheduled. The day-0 session
   starts now. Its three uses (`create_project`, `invite_teammate`,
   `run_report`) are scheduled at 10:05, 10:10 and 10:15, and its `end` at 10:20.
3. **Folding (day 1, 09:00).** Day 0 is over. The checklist is complete, with
   `completed_at` at 10:10, so onboarding is `completed`. One key use is counted.
4. **Return visits.** On days 1, 2, 4 and 8 a session starts at 10:00. The third
   key use, at day 2 10:15, is the activation milestone. Activation is
   recognized at day 3 09:00: `time_to_activation` = 49.25 h.
5. **Purchase.** On day 8 the user buys. The trial is `converted` at the end of
   that session (day 8 10:20), before its day-14 expiry. No work is left pending.

### 6.2 Sad paths

| Sad path | Trigger | Expected behaviour | Durable truth | Recovery / terminal |
|---|---|---|---|---|
| account closed mid-session | `close_account` while a session is open | the session ends now; its planned uses are void; the trial, onboarding and activation are cancelled; the user is closed | close, end, discard and cancel events; no scheduled work left | terminal; later ticks plan nothing |
| account closed before a session | `close_account` while a session is scheduled | the session is cancelled; its uses are void | as above | terminal |
| trial expires unpaid | no purchase before `ends_at` | `expire` at `ends_at`; a later purchase is an upgrade | expire event at `ends_at` | `expired` is the free tier |
| activation missed | fewer than `threshold` key uses before `window_end_at`, including uses after the window | `miss` at the window boundary | miss event; `key_uses` | terminal |
| onboarding lapses | checklist incomplete at `deadline_at` | `lapse` at the deadline | lapse event; `completed_steps` | terminal |
| feature retired | `retire_feature` | planned uses of it are void; planning a session with it is refused | discard and retire events | other uses go ahead |
| crash during planning | a process dies after a session was saved and before its work was scheduled | the recovered tick schedules what the session still owes | session entity + deterministic command IDs | equal to an uninterrupted run |
| crash after a sampled decision (workload) | dies after the decision transition | the recovered tick replays the same draw and does not dispatch the decision again | decision command consumed once | equal to an uninterrupted run |

## 7. Commands and domain events

| Command | Target | Meaning | Preconditions |
|---|---|---|---|
| `sign_up` | workload user | the user signed up (the arrival) | `pending` |
| `return_visit` / `stay_away` / `abandon` | workload user | the day's engagement decision | `active`, day ≥ 1 |
| `buy` / `defer_purchase` | workload user | the purchase decision for a session | `active`; trial `active` or `expired` |
| `start` / `end` / `cancel` | session | see section 5 | see section 5 |
| `use` / `discard` | feature use | see section 5 | see section 5 |
| `purchase` / `expire` / `cancel` | trial | see section 5 | see section 5 |
| `complete` / `lapse` / `cancel` | onboarding | see section 5 | see section 5 |
| `activate` / `miss` / `cancel` | activation | see section 5 | see section 5 |
| `close` / `retire` | user / feature | see section 5 | see section 5 |

Every transition emits one `entity.state_transition` event, carrying the
logical `occurred_at`, `trigger`, `from_state` and `to_state`. The correlation
ID is the user's flow ID, or the workload case ID for decisions.

## 8. Invariants

- **PU-01** A user has at most one trial, onboarding and activation record, and
  at most one session per day after its first-session day.
- **PU-02** A session starts before its uses, and its uses happen before it ends;
  a return session starts and ends within its product day.
- **PU-03** A purchase happens only at the end of a session in which the user
  decided to buy, and only while the trial is `active` or `expired`.
- **PU-04** Onboarding completes only with uses before `deadline_at`. Activation
  counts only key uses before `window_end_at`. A day is folded once, and only
  after it is over.
- **PU-05** A closure ends open work now and cancels planned work. It never
  produces an expiry, lapse or miss.
- **PU-06** A retired feature is never used after its retirement.
- **PU-07** Every step is idempotent: repeating a planning boundary, or
  recovering from a crash at it, gives the same records as one uninterrupted run.
- **PU-08** No metric reads the latent `abandoned` state or a decision.

## 9. Durable truth and ownership

| Concept | Durable owner | Why |
|---|---|---|
| when things happened | transition events | logical time from the engine, never wall-clock time |
| what will happen | `ScheduledWork` + `Command` | the backend is rebuilt from them each tick |
| progress counters | onboarding / activation attributes plus `next_fold_day` | updated in one transaction with the fold position |
| decisions (workload) | decision transitions keyed by `(case, point, day)` | consumed once; the draw is keyed by the seed, case, point and day |

Ephemeral: the SimPy backend and the in-memory engine of a tick.

## 10. Restart semantics

The crash boundaries are:

- after a session and its uses were saved but before their work was scheduled;
- after a sampled decision was dispatched but before its session was planned;
- between a tick's advance and its reconcile, which the job runner recovers;
- with a session open, or scheduled for later.

A restarted job, a job restarted at every trigger, and a job that crashed and
recovered at those boundaries persist the same entities and events as a
continuous job. The tests check this on memory, SQLite and PostgreSQL.

## 11. Scenario specification

The domain declares no scenarios. Exceptions are commands (closure, retirement)
or configuration (no purchase, no key-feature use).

## 12. Time semantics

- Product day `k` is `[start_at + k days, start_at + (k + 1) days)`.
  `tick_step` must divide one day, so day starts are planning boundaries.
- The first session starts at the first planning boundary after signup. This
  delay, at most one `tick_step`, is the only tick quantization of an observed
  time (TRD-0007 §3.4).
- Return sessions start at a seeded offset within their day. Uses are spread
  evenly through the session, and session ends, uses, trial expiry and purchases
  happen at exact scheduled times.
- `complete`, `lapse`, `activate` and `miss` are recognized at the day boundary
  that folds the deciding day. Metrics read the exact milestone (`completed_at`,
  `milestone_at`), not the recognition time.
- Decisions, feature choices and session offsets are keyed by the day after the
  first-session day. For a user enrolled on the same product day, a different
  `tick_step` replays the same return sessions (tested).

## 13. Configuration (`ProductUsageConfig`)

All behavioural values are **assumed** model parameters (EvidenceClass
`assumed`).

| Field | Default | Meaning |
|---|---|---|
| `features` | `create_project` (3, step), `invite_teammate` (1, step), `run_report` (4, key), `export_data` (2) | catalogue, mix weights and roles |
| `trial_duration` | 14 days | trial length from signup |
| `onboarding_days` / `activation_days` | 14 / 7 | windows in product days from day 0 |
| `activation_threshold` | 3 | key uses that make a user activated |
| `uses_per_session` | 3 | feature uses per workload session |
| `session_minutes` | 20 | canonical session length; the workload attribute overrides it per user |
| `visit_days`, `session_start_offset`, `session_features`, `purchase_day` | (1, 2, 4, 8), 1 h, the three journey features, 8 | the canonical journey |
| `auto_progress` | true | when false, the canonical journey stops planning |
| `subscription_intake` | unset | opt-in subscription intake (section 13.1, #1079): `source_job_id` (required, the producing job), `usage_days` (14), `daily_use_probability` (0.7), `uses_min` (1), `uses_max` (8). Replaces the configured user; requires `auto_progress`. Omitted from the serialized configuration when unset |

Workload attributes: `session_minutes` (uniform or constant, under one day) and
`acquisition_channel` (categorical or constant). `acquisition_channel` is a label
for attribution joins (#733, #741) and changes no behaviour. Decision points:
`engagement` and `purchase` (section 5.2).

### 13.1 Subscription intake (#1079)

Opt-in through `subscription_intake`; the digital service provider
(`sose.examples.digital_service`) composes it. The job then has no configured user
or feature. At each tick it consumes every `subscription_saas.subscription_activated`
v1 and `subscription_saas.subscription_churned` v1 boundary message (ADR-0006)
produced by then, both contracts merged in production order, each claim, consume
and acknowledge in one transaction with everything it writes. A job in workload mode
never runs this reconciler, so the intake runs in simulation mode.

- An activation creates one `product_entitlement` (subscription, opportunity and
  marketing lead ids, plan, boundary message id), `granted` (`pending -> active`)
  at the receipt instant. For each day `1..usage_days` after the grant, with
  probability `daily_use_probability`, one `product_entitled_use` with `uses` drawn
  in `[uses_min, uses_max]` and its `used_at` that day is booked (`pending ->
  recorded`) one tick after `used_at`. The job learns of a churn only at the end of
  the tick the churn falls in, after that tick's due work ran; the booking lag means
  a use is booked only once any churn before it has been read.
- A churn is the compensation, as of its `churned_at`: the entitlement is
  `revoke`d (`active -> revoked`, or `pending -> revoked` before its grant ran) at
  the receipt instant with the churn's message id (`revocation_message_id`) and
  `revoked_at` (the churn's `churned_at`), and every use with `used_at` after
  `churned_at` is withdrawn in the same transaction (its durable `ScheduledWork`
  and command are deleted), including a use between `churned_at` and the receipt.
  No use after a churn is ever recorded. A churn whose entitlement was never
  granted breaks causal order and fails the tick.
- The intake reads only the messages of its producer, `source_job_id` (required):
  each message's identity is qualified by its publishing job and its payload names
  it (`source_owner_id`), so two organizations on one store never read each
  other's messages. The first message it cannot claim stops the pass, so a churn is
  never read before its grant.

Draws are counter draws of stream `product_usage/subscription_intake`, keyed by the
subscription and the day (mechanisms `active_day`, `uses`). Code:
`subscription_intake.py`.

## 14. Metrics: derivability, formula, timestamps and evidence

`metric_catalog.py` declares each of the 20 catalog Product metrics once.
`metrics.py` computes them from persisted records. A metric with no population
or no complete period is `not_computable`, with a reason. A metric the domain
cannot supply is `not_derivable`. Neither is reported as 0.

The evidence class of every derived value is **observed**: it is read from
records the simulation persisted. Every parameter that generated those records
is **assumed**, so no value is empirical truth. The window is
`[start_at, observed_until)`.

| Metric | Status | Formula | Timestamps | Ground truth |
|---|---|---|---|---|
| `product.activation_rate` | derived | activated / (activated + missed) | activate / miss | none |
| `product.avg_session_duration` | derived | mean(end − start) of sessions ended in the window | start, end | none |
| `product.dau` | derived | mean daily distinct users with a session start | start | none |
| `product.dau_mau_ratio` | derived | mean DAU over the last 30 complete days / their distinct users | start | none |
| `product.feature_adoption_rate` | derived | per feature: adopting users / active users | use, start | none |
| `product.feature_usage_frequency` | derived | per feature: uses / adopting users | use | none |
| `product.free_to_paid_rate` | derived | upgraded / expired | expire, purchase from `expired` | none |
| `product.mau` | derived | distinct users active in the last 30 complete days | start | none |
| `product.north_star_value` | **proxy** | key-feature uses in the last 7 complete days | use | none |
| `product.onboarding_completion_rate` | derived | completed / (completed + lapsed) | complete / lapse | none |
| `product.product_revenue_per_user` | **not derivable** | — | — | — |
| `product.retention_d1` | derived | share of the day-0 cohort with a session start on day 1 | start, `first_day` | **mechanistic** |
| `product.retention_d7` | derived | as d1, day 7 | start, `first_day` | **mechanistic** |
| `product.retention_d30` | derived | as d1, day 30 | start, `first_day` | **mechanistic** |
| `product.session_frequency` | derived | sessions in the last 7 complete days / their active users | start | none |
| `product.signup_conversion_rate` | **not derivable** | — | — | — |
| `product.time_to_activation` | derived | mean(milestone use time − `signed_up_at`) | signup, milestone use | none |
| `product.trial_to_paid_rate` | derived | converted / (converted + expired + cancelled) | purchase from `active`, expire, cancel | none |
| `product.user_growth_rate` | derived | weekly change of registered users (signed up, not closed) | signup, close | none |
| `product.wau` | derived | distinct users active in the last 7 complete days | start | none |

- **Proxy.** The catalog leaves the north star product-specific.
  `north_star_value` assumes that the north-star action is a use of a
  configured key feature.
- **Not derivable.** `product_revenue_per_user` has no price, invoice or
  payment in this domain. It needs plan prices and billing (`subscription_saas`
  tier-2 attributes and #739). `signup_conversion_rate` has no visitors before
  signup; it needs the marketing funnel's website sessions (#733).
- **Configured definitions.** Activation and onboarding completion follow the
  configured threshold, windows and feature flags.
- **Mechanistic ground truth (workload mode).** A surviving user takes one
  engagement decision a day, and a session on day `n` happens only after
  `return_visit`. So `E[retention_dn] = r (1 − a)^(n − 1)`, where `r` and `a`
  are the normalized weights of `return_visit` and `abandon`.
  `ground_truth.product_claims` compares the measured retention within
  `z = 4` binomial standard deviations. The claim is eligible only when
  `min(n p, n (1 − p)) ≥ 10`. Every other product metric gets an ineligible
  claim with its reason. The generic workload claims also apply (#699):
  invariants, arrival count, and the shares of each decision.

**Downstream use (#741 and others).** CAC, LTV and LTV/CAC need acquisition cost
and revenue, which this domain does not have. This domain supplies:

- the signup cohort (`signed_up_at`, `acquisition_channel`);
- the time of a paid conversion (trial `purchase`), and whether it came from
  the trial or from the free tier;
- usage-based retention curves.

The marketing funnel (#733), the sales pipeline (#732) and subscription billing
supply the rest.

## 15. Executable evidence

| Specification area | Implementation | Tests |
|---|---|---|
| charts and illegal events | `statecharts.py`, `workload.py` | `tests/integration/sose/examples/product_usage/test_product_usage_statecharts.py` |
| happy path and time semantics | `journey.py`, `progress.py`, `simulation.py` | `test_product_usage_happy_path.py` |
| sad paths, replay | `account.py`, `journey.py` | `test_product_usage_sad_paths.py` |
| restart, crash recovery, SQLite and PostgreSQL | `journey.py` | `tests/e2e/sose/examples/product_usage/test_product_usage_restart_equivalence.py` |
| workload, decisions, ground truth, SQLite and PostgreSQL | `workload.py`, `ground_truth.py` | `tests/integration/sose/workload/test_product_usage_workload.py` |
| metric catalog and computation | `metric_catalog.py`, `metrics.py` | `tests/unit/sose/examples/product_usage/test_product_usage_metrics.py` |
| configuration | `config.py` | `tests/unit/sose/examples/product_usage/test_product_usage_config.py` |
| process manifest (PC2, no resource) | `process_audit.py` | `tests/unit/sose/examples/product_usage/test_product_usage_process_audit.py` |
