# Workforce and Recruiting — Specification

**Status:** Reference implementation.

- **Issue:** #734 (child of #711); metric plan #704,
  [`metric-catalog-derivation.md`](../../architecture/metric-catalog-derivation.md)
- **Code:** `src/sose/examples/workforce_recruiting/`
- **Domain name:** `workforce_recruiting`, admitted by
  `sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog`
  (pinned by the #702 byte-identity baseline). Its PC5 process manifest is
  `workforce_recruiting.process_audit.process_manifest()`; it stays out of the
  builtin manifest list and the organization matrix until a reviewed decision.
- **Consumer:** #748 (employee engagement) reads the experience events of §7.3
  ([workforce-engagement-experience.md](../../architecture/workforce-engagement-experience.md)).

## 1. Purpose and scope

One approved job opening is filled from a stream of candidates, and the person
hired is followed through employment until exit. The domain answers the HR
metrics of the catalog (§11) from persisted lifecycle timestamps, and keeps
outcomes in configuration (canonical mode) or in sampled decisions (workload
mode), never in an entity attribute.

Inside the slice: job requisition, applications, screening, interviews, offers,
hire, onboarding, absence, role change, resignation or dismissal, notice and exit.

Outside the slice: candidate sourcing and job boards, pay and recruiting cost,
performance reviews, training and development, team allocation and workload,
labour markets and competitor demand, more than one opening per requisition,
rehire. These are not modelled and no metric is derived from them.

## 2. Operational story

A requisition for one opening (`role`, `department`) is open from the start of the
run. Candidates apply one after another (`application_interval`). A recruiter
screens each application (`screening_duration`); one recruiter screens one
application at a time, so a later candidate waits. A screened candidate is either
rejected or invited to an interview `interview_lead` later. At the interview time
the candidate withdraws, does not show up, or is interviewed by an interviewer
(`interview_duration`, one interview per interviewer at a time) and shortlisted.

While the requisition has no outstanding offer, the earliest shortlisted
candidate receives an offer valid for `offer_validity`. The candidate accepts or
declines after `offer_response_after`, or does not answer and the offer expires at
its exact expiry time. A decline or expiry reopens the requisition for the next
shortlisted candidate. An acceptance is the hire: the requisition is filled, the
posting closes (later candidates never apply) and every candidate still in the
pipeline is rejected with reason `requisition_filled`. If every configured
candidate has applied and ended without a hire, the requisition is cancelled
(`cancel_when_exhausted`, reason `candidate_pool_exhausted`).

The hired employee onboards (`onboarding_duration`) and becomes active. Measured
from the end of onboarding, the employee may take one absence (`absence_kind`,
`absence_after`, `absence_duration`), change role once (`new_role`,
`role_change_after`) and leave (`separation`: resignation or dismissal,
`separation_after`), serving `notice_period` before the exit takes effect.

## 3. Domain entities

| Entity type | Responsibility | Relevant attributes | Does not own |
|---|---|---|---|
| `workforce_job_requisition` | One approved opening and whether it is open, awaiting an offer answer, filled or cancelled | `role`, `department`, `openings` (1), `offered_application_id`, `cancellation_reason` | candidates' progress |
| `workforce_application` | One candidate's progress for the requisition | `requisition_id`, `ordinal`, `candidate_id`, `screening_started_at`, `interview_at`, `interview_started_at`, `rejection_reason` | the offer's answer, the outcome path |
| `workforce_offer` | One offer to one shortlisted application; ends exactly once | `application_id`, `requisition_id`, `role`, `expires_at` | the hire's employment |
| `workforce_employee` | Employment of the hired candidate, from hire to exit | `application_id`, `requisition_id`, `offer_id`, `candidate_id`, `role`, `previous_role`, `department`, `onboarded_at`, `absence_count`, `separation_id` | absence and exit facts |
| `workforce_absence` | One absence spell | `employee_id`, `kind` (`sickness`, `vacation`), `planned` | the employee's state |
| `workforce_separation` | One exit: notice and effective date | `employee_id`, `kind` (`voluntary`, `involuntary`), `reason`, `effective_at` | the employee's state |

**A hire is not an entity.** It is one reconciliation step: the offer's `accept`,
the application's `hire`, the requisition's `fill` and the creation of the
employee (its `created_at` is the hire time). No generic HR entity exists.

The configured candidate path is never stored. `rejection_reason` records an
observed fact after the transition decision, not an input to it.

## 4. Persistent data model / ERD

### 4.1 Business entities ERD

```mermaid
erDiagram
  JOB_REQUISITION ||--o{ APPLICATION : receives
  APPLICATION ||--o| OFFER : "is offered"
  JOB_REQUISITION ||--o| EMPLOYEE : "is filled by"
  APPLICATION ||--o| EMPLOYEE : "becomes"
  OFFER ||--o| EMPLOYEE : "accepted as"
  EMPLOYEE ||--o{ ABSENCE : takes
  EMPLOYEE ||--o| SEPARATION : "leaves by"
```

### 4.2 Durable operational ERD

| Record | Owner | Meaning |
|---|---|---|
| resource definitions `recruiter`, `interviewer` | seed | finite capacity (`recruiter_capacity`, `interviewer_capacity`) |
| resource demand / reservation `recruiter:<application>` | screening | a waiting or granted screening |
| resource demand / reservation `interviewer:<application>` | interview | a waiting or granted interview |
| scheduled command `expire` on the offer | offer extension | the expiry, at its exact time |
| `entity.state_transition` events | engine | every lifecycle step with `occurred_at`, `trigger`, `from_state`, `to_state`, causation and the requisition's correlation |
| `engine.command_consumed` events | engine | at-most-once markers of reconciler steps |

### 4.3 Persistence ownership

All records are written through the job's domain persistence, so the domain runs
on memory, SQLite and PostgreSQL, with a separate domain warehouse and under a
transition authority (attested attribute saves).

## 5. StateCharts

All charts are strict (`allow_event_without_transition = False`): an event the
state does not allow raises. No canonical event is sampled.

```mermaid
stateDiagram-v2
  state "JobRequisition" as R {
    [*] --> open
    open --> offer_pending: extend_offer
    offer_pending --> open: reopen
    offer_pending --> filled: fill
    open --> cancelled: cancel
  }
```

```mermaid
stateDiagram-v2
  [*] --> applied
  applied --> screening: begin_screening
  screening --> interview_scheduled: pass_screening
  interview_scheduled --> interviewing: begin_interview
  interview_scheduled --> no_show: record_no_show
  interviewing --> shortlisted: complete_interview
  shortlisted --> offered: extend_offer
  offered --> hired: hire
  offered --> offer_declined: decline_offer
  offered --> offer_expired: expire_offer
  applied --> rejected: reject
  screening --> rejected: reject
  interview_scheduled --> rejected: reject
  interviewing --> rejected: reject
  shortlisted --> rejected: reject
  applied --> withdrawn: withdraw
  interview_scheduled --> withdrawn: withdraw
  shortlisted --> withdrawn: withdraw
```

```mermaid
stateDiagram-v2
  [*] --> onboarding
  onboarding --> active: complete_onboarding
  active --> on_leave: start_absence
  on_leave --> active: end_absence
  active --> active: change_role
  active --> serving_notice: resign
  active --> serving_notice: dismiss
  serving_notice --> exited: separate
```

Offer: `extended` → `accepted` | `declined` | `expired` (each once).
Absence: `ongoing` → `closed`. Separation: `notice_period` → `completed`.

## 6. Process specifications

### 6.1 Happy path (default configuration, `tick_step` one day)

Candidate paths `decline_offer`, `accept_offer`, `reject_at_screening`. Day 5 is
the start (Monday 2026-01-05 09:00 UTC); reconciler steps happen at day
boundaries.

| Day | Step |
|---|---|
| 6 | candidates 1 and 2 apply; 1 is screened, 2 waits for the recruiter |
| 7–8 | 1 passes screening; 2 and then 3 are screened |
| 9 | 1 is interviewed; 3 is rejected at screening |
| 10 | 1 is shortlisted and offered; 2 is interviewed |
| 12 | 1 declines; the requisition reopens and 2 is offered |
| 14 | 2 accepts: hire, requisition filled, employee onboarding |
| 19 | onboarding complete |
| 22–24 | sickness absence |
| 29 | role change to `senior_analyst` |
| 39 | resignation; notice of 7 days |
| 46 | exit |

The terminal outcomes are `filled` (or `cancelled`) for the requisition and
`exited` for the employee.

### 6.2 Sad paths

| Path | Evidence |
|---|---|
| screening rejection, withdrawal, interview no-show, offer declined, offer expired (each with an exhausted pool and a cancelled requisition) | `test_workforce_sad_paths.py` |
| offer expiry by durable schedule at its exact time, then reopen and hire | same |
| filled requisition rejects competitors and closes the posting | same |
| recruiter contention (day 6–8 above) and interviewer contention | `test_workforce_happy_path.py`, `test_workforce_sad_paths.py` |
| dismissal (involuntary exit) | `test_workforce_sad_paths.py` |
| a step due during an absence waits for the return | same |

## 7. Commands and domain events

### 7.1 Recruiting

Each reconciler step is a command keyed by `(entity, event, occurrence)` and
dispatched at most once, so a retried tick never repeats it. Transitions carry
the requisition's flow correlation (`flow_correlation_id`).

### 7.2 Timestamps

| Fact | Persisted timestamp |
|---|---|
| requisition opened | requisition `created_at` |
| application arrived | application `created_at` |
| screening, interview, offer, answer, hire, fill, reopen, cancel | `occurred_at` of the transition |
| offer expiry | `occurred_at` of the scheduled `expire` (exact, not tick-rounded) |
| hire | `occurred_at` of the application's `hire`; employee `created_at` |
| absence start / end | absence `created_at` and employee `start_absence`; absence `close` |
| exit | employee `separate` (notice: `resign` or `dismiss`) |

### 7.3 Employee experience events (for #748)

`employee_experience(persistence, employee_id)` returns, in order: `hire` (role at
hire), `complete_onboarding`, `start_absence` (kind), `end_absence`, `change_role`
(new role), `resign` or `dismiss` (voluntary or involuntary), `separate`. Every
employee who exited stays in the record with the full timeline, so a survey
population can include leavers by rule.

Not modelled, so not available to #748: training and development, team or
project allocation, workload, pay, manager relationship, performance. If an
engagement model needs one of them, the metric stays unavailable; it is not
proxied by hiring or retention state. The #748 adapter
(`engagement.py`, [design](../../architecture/workforce-engagement-experience.md))
reads onboarding, unplanned absence and role changes up to each employee's
survey instant (window end, or exit for leavers); notice and exit are never
signals.

## 8. Invariants

- WF-1: a requisition has at most one outstanding offer; it is filled at most once.
- WF-2: an application is hired only through screening, interview, shortlist and
  an accepted offer; an offered application is never rejected or withdrawn.
- WF-3: an offer ends exactly once (accept, decline or expire); an answered offer
  has no pending expiry.
- WF-4: exactly one employee exists per hire, created at the hire time; no
  candidate applies after the requisition is filled or cancelled.
- WF-5: screening holds a recruiter and an interview holds an interviewer; both
  are released when the step ends or the requisition closes.
- WF-6: an employee is counted in headcount from hire until exit
  (`onboarding`, `active`, `on_leave`, `serving_notice`).
- WF-7: no persisted attribute encodes a configured outcome.

## 9. Durable truth and ownership

The requisition owns the opening; the application owns the candidate's progress;
the offer owns its answer; the employee owns employment status; absence and
separation own their kind and timing. Resource truth is in the durable resource
ledger; the offer expiry is durable scheduled work.

## 10. Restart semantics

The recurring job reopened on the same SQLite or PostgreSQL store, completed
triggers replayed, and ticks crashed after a committed transition and recovered
(`recover=True`) all end in the same entities and transition log as one
uninterrupted run (`test_workforce_durable_backends.py`). A rebuilt runtime
restores pending resource demands and fires a pending offer expiry at its exact
time (`test_workforce_restart_equivalence.py`).

## 11. Metrics

`derive_hr_metrics(persistence, start=, end=)` maps the twelve `hr.*` metrics of
the catalog. Fidelity uses the export vocabulary; evidence class is `ModelSpec`'s.
`observed` means read by an explicit rule from the persisted record of a
synthetic run, never empirical.

| Metric | Fidelity | Evidence class | Formula and timestamps |
|---|---|---|---|
| `hr.headcount` | exact | observed | employees with hire ≤ t < exit |
| `hr.headcount_growth_rate` | exact | observed | (HC(end) − HC(start)) / HC(start); none when HC(start) = 0 |
| `hr.retention_rate` | exact | observed | employed at start and at end / HC(start); none when HC(start) = 0 |
| `hr.voluntary_turnover_rate` | exact | observed | voluntary exits in (start, end] / time-weighted mean headcount |
| `hr.involuntary_turnover_rate` | exact | observed | involuntary exits in (start, end] / time-weighted mean headcount |
| `hr.offer_acceptance_rate` | exact | observed | accepted / resolved (accepted, declined, expired) offers in window; outstanding offers censored |
| `hr.time_to_fill` | exact | observed | requisition `fill` − requisition `created_at`, days |
| `hr.time_to_hire` | exact | observed | application `hire` − application `created_at`, days |
| `hr.absenteeism_rate` | **proxy** | assumed | unplanned absence time / employed time; assumes every employed calendar day is scheduled work (no schedule is modelled) |
| `hr.cost_per_hire` | **missing** | — | no recruiting cost model |
| `hr.revenue_per_employee` | **missing** | — | revenue is cross-domain or exogenous (#710) |
| `hr.employee_engagement_score` | **missing** | — | not a fact of the record; the synthetic, assumed engagement survey is `engagement.job_engagement_metrics` (#748) |

Tick rounding: reconciler steps happen at tick boundaries, so every duration
except an offer expiry is rounded up to `tick_step`.

**Ground truth.** In canonical mode every path is configured, so these values
are consequences of the configuration, not evidence about variation, and no
claim is eligible. In workload mode (§12) the arrival count and every decision
share are mechanistic ground truth (ADR-0003, #699); population offer
acceptance is the `offer_response` share of `accept_offer`. Headcount, turnover,
retention and absenteeism need employment, which workload cases do not have.

## 12. Workload mode

Opt-in with a `[domain.workload]` section (ADR-0012, TRD-0007). Each case is a
`workforce_workload_application` that arrives from the configured arrival
process and advances one step per tick. Three decisions are sampled with
assumed weights:

| Decision point | Candidates and default weights |
|---|---|
| `screening_outcome` | `pass_screening` 0.5, `reject` 0.4, `withdraw` 0.1 |
| `interview_attendance` | `begin_interview` 0.9, `record_no_show` 0.1 |
| `offer_response` | `accept_offer` 0.7, `decline_offer` 0.2, `expire_offer` 0.1 |

Every point is always enabled, so its weights are ground-truth eligible. The
same seed and configuration replay the same cases; canonical jobs never
register the case type.

## 13. Configuration

`WorkforceRecruitingConfig` (`config.py`): `start_at`, `tick_step` (1 day),
`random_seed`, `role`, `department`, `candidate_paths` (1–20 of
`reject_at_screening`, `withdraw`, `no_show`, `decline_offer`,
`let_offer_expire`, `accept_offer`), `application_interval`,
`recruiter_capacity`, `interviewer_capacity`, `screening_duration`,
`interview_lead`, `interview_duration`, `offer_response_after` (must be shorter
than `offer_validity`), `offer_validity`, `cancel_when_exhausted`,
`onboarding_duration`, `absence_kind` (or none), `absence_after`,
`absence_duration`, `new_role` (or none), `role_change_after`, `separation`
(`none`, `resignation`, `dismissal`), `separation_after`, `notice_period`,
`auto_progress`. Every duration is an assumed parameter.

## 14. Executable evidence

| Claim | Tests |
|---|---|
| StateCharts and illegal events | `tests/unit/sose/examples/workforce_recruiting/test_workforce_statecharts.py` |
| happy path and timeline | `tests/integration/sose/examples/workforce_recruiting/test_workforce_happy_path.py` |
| sad paths, resources, configuration | `tests/integration/sose/examples/workforce_recruiting/test_workforce_sad_paths.py` |
| SQLite and PostgreSQL durability, replay, crash recovery | `tests/integration/sose/examples/workforce_recruiting/test_workforce_durable_backends.py` |
| restart of schedules and resource demands | `tests/e2e/sose/examples/workforce_recruiting/test_workforce_restart_equivalence.py` |
| metrics | `tests/unit/sose/examples/workforce_recruiting/test_workforce_metrics.py` |
| synthetic engagement (#748) | `tests/unit/sose/examples/workforce_recruiting/test_workforce_engagement.py`, `tests/integration/sose/examples/workforce_recruiting/test_workforce_engagement_durable.py` |
| workload and ground truth | `tests/unit/sose/examples/workforce_recruiting/test_workforce_workload.py` |
