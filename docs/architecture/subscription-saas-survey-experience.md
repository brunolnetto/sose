# Subscription SaaS CSAT, NPS and health from lifecycle experience (v1)

- **Status:** Accepted, under [ADR-0014](decisions/adr-0014-behavioral-survey-response-model.md)
- **Date:** 2026-12-06
- **Issue:** #747 (child of #708)
- **Related:** [behavioral-response-contract.md](behavioral-response-contract.md) (#745),
  ADR-0003 (ground-truth taxonomy), ADR-0012 (seeded workloads),
  [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Models:** `src/sose/examples/subscription_saas/survey_models/`
  (`saas-plan-change-csat-v1`, `saas-relationship-nps-v1`) and
  `src/sose/examples/subscription_saas/health_models/` (`saas-lifecycle-health-v1`)
- **Code:** `sose.examples.subscription_saas.experience`, `.survey`, `.health`

This is the Subscription SaaS adapter of the behavioral response contract. It
derives **synthetic** CSAT (1–5) and NPS (0–10) responses from what a customer
account lived through, as the store records it, and a **derived** lifecycle health
score (0–100). Every parameter and weight is **assumed**. No score here is
empirical sentiment, and no claim about one may be EMPIRICAL, ANALYTICAL or
REFERENCE_SIMULATION (`check_claim_kind`). Health is neither a survey response nor
an observation.

## 1. What the domain persists (audit)

| Record | Persisted facts | Used |
|---|---|---|
| `saas_subscription` | `customer_id`, `plan_code`, `term_start_at`, `term_end_at`; transitions `request_cancel`, `withdraw_cancel`, `end` | identity, tenure, lifecycle state |
| `saas_change_request` | `ordinal`, `from_plan`, `to_plan`, `effective_at`; transitions `apply`, `cancel` | plan-change population |
| `saas_subscription_occurrence` (`kind = plan_change`) | `change_request_id`; transition `commit` (entitlement switch committed) | switch wait |
| `saas_entitlement` | `plan_code`, `effective_at`; `supersede`, `revoke` | not needed (the occurrence carries the switch) |

In a job (`SimulationJob`), only the plan change is driven: it is applied at its
`effective_at` and the reconcile hook commits the entitlement switch at the next
tick boundary. Cancellation and withdrawal exist only through the domain API
(`request_cancellation`, `withdraw_cancellation`); the adapter reads them
whenever they are persisted.

### Gaps: not persisted, not derived

| Dimension | Status |
|---|---|
| Individual person / contact behind an account | Not persisted. `customer_id` names an account. |
| Product usage / telemetry | Not persisted. No usage signal, no engagement health. |
| Billing, invoices, payment failures, dunning | Not persisted. |
| Renewal at term end | Not modeled (a term ends only after a cancellation). |
| Support contacts or incidents | Not persisted in this domain. |
| Price or tier order of plans (upgrade vs downgrade) | Not persisted. Plan codes are opaque. |
| When a plan change was requested | Not persisted (no timestamp on creation). No lead-time signal. |
| Lateness against the promised effective instant | Always zero by construction (`apply` is scheduled at `effective_at`). |

None of these receives a proxy. A model that declares such a signal is refused
(`does not persist signals`), and a health document that names such a component
is refused (`unknown health component`).

## 2. Respondent and populations

The respondent is the **customer account** a subscription declares
(`customer_id`). It is never the subscription itself and never a person. A blank
or missing `customer_id` has no respondent (`without_customer`).

| Instrument | Unit (one record each) | Case | Trigger and `observed_at_us` | Outside the population |
|---|---|---|---|---|
| CSAT `saas-plan-change-csat` | plan change applied and whose switch was committed by the window end | the change request | `plan_change.provisioned`, the commit instant | `pending` (scheduled, or applied without a committed switch), `cancelled` (never delivered), `without_customer` |
| NPS `saas-relationship-nps` | customer account with at least one subscription not ended by the window end | the account's earliest such subscription | `relationship.window_end`, the window end | `without_customer`, `churned` (ended), `merged` (further subscriptions of an account already surveyed) |

- NPS is one record per account, not per subscription. Signals aggregate all
  current subscriptions of the account. `units = sum(excluded) + eligible`.
- NPS surveys current customers only. Churned accounts are counted, not surveyed,
  so the NPS describes survivors. Consumers must not read it as the population's.
- An eligible unit whose declared signal is unknown gets no record and counts as
  `unavailable`. The metric is then `None` (no imputation). For NPS this happens
  when an applied change of the account has no committed switch yet.
- Each observation is one survey as of its window end (wave 0). Observing a later
  window recomputes the same survey with the later experience. It is not a
  second wave.

## 3. Signals and models

| Signal | Source | CSAT | NPS |
|---|---|---|---|
| `provisioning_hours` | `apply` transition of the change to the `commit` of its plan-change occurrence. NPS: worst over the account's applied changes, 0 without one. | −0.8 | −0.7 |
| `tenure_days` | `term_start_at` to the window end. NPS: longest over the account's current subscriptions. | no | +0.3 |

| Model | Scale | Non-response |
|---|---|---|
| `saas-plan-change-csat` 1.0 | 1–5, top-two-box | MAR, base 0.3, `provisioning_hours` +0.4 |
| `saas-relationship-nps` 1.0 | 0–10, % 9–10 minus % 0–6 | MCAR, base 0.25 |

Declared hypotheses (also in each model's `rationale`):

- The switch wait is the only delivered-service fact the domain records for a
  change. Reconciler actions are quantized by `tick_step`, so it is a logical
  simulation time in `[0, tick_step)`, not a perceived time.
- **Cancellation is not an NPS or CSAT signal.** A cancellation request is the
  customer's own retention decision, likely a consequence of the sentiment being
  modeled. Using it would mix churn with declared sentiment. It enters only health.
- Tenure is a weak, assumed positive effect on NPS. It is not usage.

The documents are the source of truth; these tables summarize them. A parameter
change is a new `model_version` and a new `parameters_hash`.

## 4. Health: a derived composite

`saas-lifecycle-health` 1.0 (`kind: derived_composite`, `parameter_status:
assumed`) is a deterministic weighted sum, on 0..100, per subscription not ended
by the window end. No draw, no seed, no identity needed.

| Component (0..1, 1 is healthy) | Source | Weight |
|---|---|---|
| `retained` | 1 if `active` at the window end, 0 if `cancellation_pending` | 0.5 |
| `no_cancellation_request` | 1 if no `request_cancel` by the window end | 0.3 |
| `provisioning` | `1 - min(worst switch wait / 4 h, 1)`; a switch not committed counts its wait so far; 1 without an applied change | 0.2 |

- Components come from a fixed table. A document can change weights and the cap,
  not add a component. Weights must sum to 1.
- **No survey response is an input.** Health never explains itself with the metric
  it would be compared with. Tests check that seeds and survey models leave health
  unchanged, and that health weights leave the survey records unchanged.
- **Shared feature.** `provisioning` is also a CSAT and NPS signal, so a
  correlation between health and CSAT or NPS is partly by construction. Health is
  not independent evidence about them. Health is not an alias of NPS: it reads
  cancellation, which NPS does not.
- Health v1 is lifecycle health only. It must not be read as product engagement
  or account value (section 1 gaps). `HealthResult.observed` is always `false`.

## 5. Determinism and persistence

- `root_seed` is the job's `random_seed`, stored in its config. Subscription SaaS
  has no workload mode, so this is the run seed. A negative seed is refused.
- Draw keys come from the contract (instrument, question, domain, entity type,
  case, account, wave), so restart, replay and evaluation order give the same
  records.
- The window is `[start_at, logical_time]` of the job. Transitions after its end
  are not read, and subscriptions whose term starts after it are not observed.
- **Responses and health are projections.** They are computed on demand
  (`job_experience_metrics`, `experience_metrics`) and never written to the store.
  Canonical mode and runs that do not ask for them keep their bytes.

## 6. Metrics

`SaaSExperienceMetrics` holds `csat` and `nps` (`SurveyResult`) and `health`
(`HealthResult`):

| Field | Meaning |
|---|---|
| `SurveyResult.metric` | Contract headline over respondents only; `None` if nobody responded or the coverage is not exact. |
| `SurveyResult.coverage` | `units`, `excluded` (by reason), `eligible`, `unavailable`, `responded`, `non_response`, `response_rate`, `exact`. |
| `SurveyResult.evidence`, `parameter_status` | Always `synthetic` and `assumed`. |
| `HealthResult.scores` | Per subscription: `components` and `score`. `mean` over them. |
| `HealthResult.kind`, `parameter_status`, `observed` | Always `derived_composite`, `assumed`, `false`. |

## 7. Tests

- `tests/unit/sose/examples/subscription_saas/test_saas_survey_adapter.py`:
  populations and coverage, account versus subscription, unavailable signals, no
  account identity, cancellation not an NPS signal, labels, determinism,
  mechanistic agreement with the closed-form category probabilities, MAR response
  rate, and mutation tests (a score drawn from a fixed experience, a signal not read
  from the experience, surveying a subscription without an account).
- `tests/unit/sose/examples/subscription_saas/test_saas_health.py`: hand-checked
  components and bounds, ended subscriptions, refused components (`nps`, `csat`,
  usage, billing) and documents, independence from draws and survey models.
- `tests/integration/sose/examples/subscription_saas/test_subscription_saas_survey.py`:
  hand-checked signals on a job, tick quantization of the switch wait, pending
  changes, window bounds, restart, run seed, blank identity, store unchanged, and
  the cancellation lifecycle through the domain API.
