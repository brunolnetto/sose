# Workforce employee engagement from experience (v1)

- **Status:** Accepted, under [ADR-0014](decisions/adr-0014-behavioral-survey-response-model.md)
- **Date:** 2026-12-06
- **Issue:** #748 (child of #708)
- **Related:** [behavioral-response-contract.md](behavioral-response-contract.md) (#745),
  [Workforce and Recruiting specification](../examples/workforce-recruiting/specification.md)
  (#734, §7.3), ADR-0003 (ground-truth taxonomy), ADR-0012 (seeds),
  [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Model:** `src/sose/examples/workforce_recruiting/engagement_models/workforce-employee-engagement-v1.model.json`
- **Code:** `sose.examples.workforce_recruiting.engagement`

This is the Workforce and Recruiting adapter of the behavioral response contract.
It derives **synthetic** engagement responses (1–5) from what an employee went
through, as `employee_experience` returns it from the store. Every parameter is
**assumed**. No score here is empirical sentiment, and no claim about one may be
EMPIRICAL, ANALYTICAL or REFERENCE_SIMULATION (`check_claim_kind`).

## 1. What the domain models (audit)

`employee_experience(persistence, employee_id)` (#734) returns these events. The
adapter reads nothing else.

| Event | Persisted as | Used |
|---|---|---|
| `hire` (role at hire) | employee `created_at` | start of onboarding time |
| `complete_onboarding` | employee transition | onboarding time; eligibility |
| `start_absence` (kind), `end_absence` | employee transitions; absence `kind` | unplanned absence time; on leave |
| `change_role` (new role) | employee transition | role changes |
| `resign` / `dismiss` (voluntary / involuntary) | employee transition; separation `kind` | **not a signal** |
| `separate` | employee transition | survey instant of a leaver; **not a signal** |

### Gaps: not modelled, not derived

Training and development, team or project allocation, workload, pay, manager
relationship and performance (`NOT_MODELLED`). A model that declares a signal
for one of them is **not derivable**: `engagement` draws nothing, the result has
`derivable = False` and names the `missing_signals`, and its metric is `None`.
None of them receives a proxy. Hiring, notice, exit, tenure and the employee's
lifecycle state are deliberately not score signals: they are retention facts, and
using them would equate retention with engagement. Workload runs (#734 §12) have
no employees, so they have no engagement population.

## 2. Respondent and population

The respondent is the **employee** (`workforce_employee`). The employee is also
the case. A requisition, an application or an offer is never a respondent.

| Rule | Value |
|---|---|
| Units | employees hired by the window end (`hire <= end`) |
| Eligible | employed at some instant of the window, and onboarded by the survey instant |
| Survey instant (`observed_at_us`) | the earlier of the window end and the employee's exit (`separate`) |
| Outside the population | `exited_before_window` (exit at or before the window start), `onboarding` (onboarding not completed by the survey instant) |
| Records | one per eligible employee (wave 0): a response or a non-response |

- **Leavers stay in the denominator.** An employee who exits inside the window
  is surveyed at the exit instant, from the experience before it, and counted in
  `coverage.leavers`. The population is everyone employed during the window, not
  the survivors at its end.
- Employees serving notice or on leave at the window end are eligible.
- `units = sum(excluded) + eligible`. An eligible employee whose signal is unknown
  (an absence without a recorded kind) gets no record and counts as
  `unavailable`; the metric is then `None` (no imputation).
- One observation is one survey as of its window. Observing a later window
  recomputes it with the later experience. It is not a second wave.

## 3. Signals and model

All signals are read up to the survey instant (`SIGNALS`, `SIGNAL_EVENTS`).

| Signal | Source | Score | Non-response |
|---|---|---|---|
| `onboarding_days` | `hire` to `complete_onboarding` | −0.4 (center 5, spread 5) | no |
| `unplanned_absence_days` | time between `start_absence` of an unplanned kind (not `vacation`) and its `end_absence`, or the survey instant if still open | −0.5 (spread 5) | no |
| `role_changes` | count of `change_role` | +0.3 | no |
| `on_leave` | 1 if an absence of any kind is open at the survey instant | no | −1.5 |

| Model | Scale | Metric | Non-response |
|---|---|---|---|
| `workforce-employee-engagement` 1.0 | 1–5, thresholds −2.5, −1.2, 0.2, 1.8 | mean over respondents | MAR, base 0.7, `on_leave` −1.5 |

Declared hypotheses (also in the model's `rationale`):

- A longer onboarding and more unplanned absence time are assumed to lower
  engagement. Reconciler steps are quantized by `tick_step`, so durations are
  logical simulation time, not perceived time.
- Whether a role change is a promotion is not persisted. Its positive effect is
  the weakest assumption of the model.
- An employee on leave when surveyed is assumed less likely to answer. The
  lifecycle state therefore affects only who answers, never the score.

The document is the source of truth; these tables summarize it. A parameter
change is a new `model_version` and a new `parameters_hash`.

## 4. Determinism and persistence

- `root_seed` is the job's `random_seed` (ADR-0012), stored in its config. A
  negative seed is refused.
- Draw keys come from the contract (instrument, question, domain, entity type,
  employee, wave), so restart, replay, crash recovery and evaluation order give
  the same records, on memory, SQLite and PostgreSQL.
- The window of `job_engagement_metrics(job)` is `[start_at, logical_time]`.
  `engagement_metrics(persistence, start=, end=, root_seed=)` takes any window.
- **Responses are a projection.** They are computed on demand and never written
  to the store. Canonical mode, its bytes and `derive_hr_metrics` are unchanged:
  `hr.employee_engagement_score` stays `missing` there, because a synthetic
  survey response is not a fact of the record.

## 5. Result

`EngagementResult`:

| Field | Meaning |
|---|---|
| `metric` | Mean score over respondents; `None` if not derivable, nobody responded, or the coverage is not exact. |
| `derivable`, `missing_signals` | Whether the model's signals are all modelled by the domain. |
| `coverage` | `units`, `excluded` (by reason), `eligible`, `leavers`, `unavailable`, `responded`, `non_response`, `response_rate`, `exact`. |
| `responses`, `summary` | Contract records and `summarize` output (`non_response_imputed` is always false). |
| `evidence`, `parameter_status` | Always `synthetic` and `assumed`. |

## 6. Tests

- `tests/unit/sose/examples/workforce_recruiting/test_workforce_engagement.py`:
  binding to the contract, signals read only from modelled events, hand-checked
  signals on a canonical job, population limits (not hired, onboarding, exited
  before the window, leavers), sick versus planned leave, non-response,
  unavailable signals, not-derivable models, mechanistic agreement with the
  closed-form category and response probabilities, seed and order determinism,
  common random numbers across parameter versions, nothing written, and mutation
  guards (engagement is not a copy of the employment state; leavers are not
  dropped; experience moves the distribution).
- `tests/integration/sose/examples/workforce_recruiting/test_workforce_engagement_durable.py`:
  reopened stores, replayed triggers and crashed ticks on SQLite and PostgreSQL
  give the records of one uninterrupted in-memory run.
