# ITSM CSAT and customer effort from workload experience (v1)

- **Status:** Accepted, under [ADR-0014](decisions/adr-0014-behavioral-survey-response-model.md)
- **Date:** 2026-12-06
- **Issue:** #746 (child of #708)
- **Related:** [behavioral-response-contract.md](behavioral-response-contract.md) (#745),
  ADR-0003 (ground-truth taxonomy), ADR-0012 and TRD-0007 §14 (ITSM workload, #700),
  #709 (contacts and exact FCR), [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Models:** `src/sose/examples/itsm/survey_models/` (`itsm-workload-csat-v1`, `itsm-workload-ces-v1`)
- **Code:** `sose.examples.itsm.experience`, `sose.examples.itsm.survey`

This is the ITSM adapter of the behavioral response contract. It derives
**synthetic** CSAT (1–5) and customer effort (CES, 1–7) responses from what a
workload incident's customer lived through, as the store records it. Every
parameter is **assumed**. No score here is empirical sentiment, and no claim about
one may be EMPIRICAL, ANALYTICAL or REFERENCE_SIMULATION (`check_claim_kind`).

## 1. Respondent and population

| Item | Definition |
|---|---|
| Case | `itsm_workload_incident` (workload mode, #700). The canonical `itsm_incident` is never surveyed. |
| Window | `[start_at, observed_until]` of the job, as `workload_metrics`; records after the end are not read. |
| Trigger | `incident.closed`: the incident's `close` transition is in the window. |
| Respondent | The case's `customer` attribute (#709). One respondent per incident, wave 0. |
| Eligible | Arrived in the window, closed by its end, with a customer identity. |
| `open` | Arrived, not closed yet: not yet eligible (censored, not a non-response). |
| `without_customer` | Closed, no customer identity: outside the population. A spec without `customer` has no population and no metric. |
| `unavailable` | Eligible, but a declared signal is not persisted (CES: contacts not linked). No record, no imputation; the metric is then `None`. |

Every eligible incident with its signals gets exactly one record: a response or a
non-response.

## 2. Signals

Read only from persisted records: the incident's `entity.state_transition`
events, the case's `customer` attribute, and the `itsm_workload.contact_received`
events (#709). Neither model reads a survey record, the incident's current
version or any wall clock.

| Signal | Source | CSAT | CES |
|---|---|---|---|
| `resolution_hours` | first transition to `resolved` minus `arrive` | yes | no |
| `escalated` | any `escalate` transition | yes | yes |
| `reopened` | any `reopen` transition | yes | yes |
| `sla_breached` | first `assign` later than `arrive + ITSMConfig.sla_delay` (as the support metrics) | yes | no |
| `repeat_contacts` | received contacts by the window end, minus the initial one | no | yes |

Declared hypotheses (also in each model's `rationale`):

- CSAT uses the time to **first** resolution. The extra time of a reopened round
  is carried by `reopened` alone, so it is not counted twice.
- CSAT does not use contacts. Follow-ups come from the same waiting that
  `sla_breached` carries.
- CES does **not** use elapsed time. The model does not assume that resolution
  time equals perceived effort. Effort is what the customer had to do: contact
  again, be handed over (escalation), report a failed resolution.
- A reopen is both a contact and the `reopened` flag in CES. The flag is the
  assumed extra burden of a failed resolution beyond the contact itself.
- Reconciler actions are quantized by `tick_step` (TRD-0007 §3.4), so durations
  are logical simulation times, not perceived times.

## 3. Models

| Model | Scale | Score terms (all `negative`) | Non-response |
|---|---|---|---|
| `itsm-workload-csat` 1.0 | 1–5 | `resolution_hours` −0.5, `escalated` −0.6, `reopened` −1.0, `sla_breached` −0.8 | MAR, base 0.35, `reopened` +0.5, `sla_breached` +0.3 |
| `itsm-workload-ces` 1.0 | 1–7 (higher is less effort) | `repeat_contacts` −0.7, `escalated` −0.5, `reopened` −1.0 | MCAR, base 0.3 |

The documents are the source of truth; this table is a summary. A parameter
change is a new `model_version` and a new `parameters_hash`.

## 4. Determinism and persistence

- `root_seed` is the workload seed stored with the job (`WorkloadSpec.seed`,
  resolved from `random_seed`). A spec without a resolved seed is refused.
- Draw keys come from the contract (instrument, question, domain, entity type,
  incident id, customer, wave), so restart, replay and evaluation order give the
  same records.
- `observed_at_us` is the logical closure instant in microseconds since the epoch.
- **Responses are a projection.** They are computed from the store on demand
  (`job_survey_metrics`) and never written to it. The incident's authoritative
  state does not change, and canonical mode and workload runs without a survey
  keep their bytes.

## 5. Metrics

`ITSMSurveyMetrics` holds one `SurveyResult` per instrument:

| Field | Meaning |
|---|---|
| `metric` | CSAT: share of 4 and 5 (top-two-box). CES: mean. Over respondents only; `None` if nobody responded or the coverage is not exact. |
| `coverage` | `incidents`, `open`, `without_customer`, `eligible`, `unavailable`, `responded`, `non_response`, `response_rate`, `exact`. |
| `summary` | The contract's `SurveySummary` (`non_response_imputed` is always `false`). |
| `evidence`, `parameter_status` | Always `synthetic` and `assumed`. |

First-contact resolution stays the contact-defined metric of
`contact_metrics` (#709). It is not a survey signal, and no survey score is a
proxy for it.

## 6. Tests

- `tests/unit/sose/examples/itsm/test_itsm_survey_adapter.py`: population and
  coverage, unavailable signals, no customer identity, labels, determinism,
  mechanistic agreement with the closed-form category probabilities, MAR
  response rate, and mutation tests (a score drawn from a fixed experience, a
  signal not read from the experience, surveying without a customer).
- `tests/integration/sose/workload/test_itsm_survey.py`: hand-checked signals on
  a small run, the SLA deadline, escalations and reopens, open incidents, runs
  without customer identity, restart and reseeding, and the store and FCR
  unchanged.
