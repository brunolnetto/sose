# Behavioral response contract (v1)

- **Status:** Accepted, with [ADR-0014](decisions/adr-0014-behavioral-survey-response-model.md)
- **Date:** 2026-12-06
- **Issue:** #745 (first child of #708)
- **Related:** ADR-0003 (ground-truth taxonomy), ADR-0012 and TRD-0007 (workload
  mode), ADR-0013 ([canonical export contract](canonical-export-contract.md)),
  [metric-catalog-derivation.md](metric-catalog-derivation.md)
- **Fixtures:** [`examples/behavioral-response/`](examples/behavioral-response/)
- **Typed models:** `src/sose/survey/`

This document defines how SOSE produces **synthetic** survey responses from
simulated operational experience. All parameters are **assumed**. A response is
never empirical sentiment, and no claim about it is EMPIRICAL. Domain adapters
(#746 ITSM, #747 Subscription SaaS, #748 Workforce) build on this contract and do
not reimplement it. This change adds no adapter and changes no domain.

## 1. Model document

A model is one JSON document, validated by `sose.survey.parse_model`.

| Field | Meaning |
|---|---|
| `contract` | Always `sose.behavioral-response`. |
| `contract_version` | `1.0`. A change of scales, instruments or record fields is a new major. |
| `model_id` | Stable slug of the model. |
| `model_version` | `MAJOR.MINOR`. Any parameter change is a new version. |
| `parameter_status` | Always `assumed` in v1. `calibrated` and `empirical` are rejected. |
| `rationale` | Why these assumptions were chosen. Required, non-blank. |
| `instrument` | Section 2. |
| `signals` | Section 3. |
| `score` | Section 4. |
| `response` | Section 5. |

Unknown fields are rejected. `parameters_hash` is `sha256:` over the canonical JSON
of the validated model (`BehavioralResponseModel.canonical_json()`). It is recorded
in every response.

## 2. Instruments, scales and populations

| Kind | Scale | Respondent | Question meaning | Headline metric (`metric_value`) |
|---|---|---|---|---|
| `csat` | 1–5 | customer | satisfaction with one interaction or case | share of 4 and 5, 0..1 |
| `nps` | 0–10 | customer | likelihood to recommend | % of 9–10 minus % of 0–6, −100..100 |
| `ces` | 1–7 | customer | agreement that the issue was easy to handle (higher is less effort) | mean |
| `engagement` | 1–5 | employee | agreement with an engagement statement | mean |

On every v1 scale, higher is the favourable end. The scale and the respondent role
are fixed per kind. Another scale is another instrument, not a parameter. The
instruments are never converted into one common scale. `summarize` refuses records
of more than one instrument or model version.

**Health is not an instrument.** A customer health score is a derived index. #747
defines it as a documented derivation over signals (and responses where
defined), not as a draw of this model.

An instrument also names its `instrument_id`, `question_id`, `wording` and
`population`:

| Population field | Meaning |
|---|---|
| `domain` | Domain whose cases are surveyed. |
| `entity_type` | Entity type of the surveyed case. |
| `trigger` | Persisted state or event that makes a case eligible, such as `incident.closed`. |
| `description` | Who exactly is eligible (one requester per incident, for example). |

Eligibility is decided by the adapter from persisted experience, before any draw.
`respond` rejects a subject from another domain or entity type. An eligible unit
always produces a record, a response or a non-response.

## 3. Experience signals

| Field | Meaning |
|---|---|
| `name` | Slug used by the score and response terms. |
| `source` | The persisted field or derivation the adapter reads. |
| `kind` | `duration`, `count`, `flag` (0 or 1) or `ratio` (may be negative). Durations and counts are >= 0. |
| `unit` | Unit of the raw value. |
| `center`, `spread`, `cap` | Normalization: `x = clip((value - center) / spread, -cap, cap)`; defaults 0, 1, 3. |

Rules:

- **No leakage.** A signal named `score`, `response`, `responded`, `status` or an
  instrument kind, or with a source under `survey.`, is rejected. Responses are
  outputs and never explain themselves.
- **No imputation.** `respond` needs exactly the declared signals. A missing one
  makes the response unavailable (an error), and an undeclared one is rejected.
  If a domain cannot supply a signal, the metric stays unavailable. It is not given
  an arbitrary proxy.
- Signal values must be finite.

Candidate experience signals per domain. Each adapter confirms its own and does
not presume that the domains are equivalent.

| Domain | Persisted experience available | Instrument |
|---|---|---|
| ITSM (#746, needs #700) | first response time, resolution time, escalation, reopen, SLA breach (`examples/itsm/workload_metrics.py`) | CSAT, CES |
| Subscription SaaS (#747) | plan changes and cancellations; failures and delays once modeled | CSAT, NPS; health as a derivation |
| Workforce (#748, on #734) | hire, onboarding completion, absence start and end (kind), role change, resignation or dismissal, exit (`examples/workforce_recruiting/observability.py`); no development, allocation or workload; adapter: [workforce-engagement-experience.md](workforce-engagement-experience.md) | engagement |

## 4. Score mechanism

Ordered logit (cumulative link). For an instrument with `K` scale points:

```
eta     = sum(score.terms[k].coefficient * x_k)
latent  = eta + logit(u_score)                 # logistic noise
score   = low + (first j with latent <= thresholds[j], else K - 1)
P(Y <= low + j) = sigmoid(thresholds[j] - eta)
```

- `thresholds` has `K - 1` strictly increasing values. Together they set the
  baseline distribution, at `x = 0`.
- `terms` maps signals to `{coefficient, effect}`. At least one term is required:
  a model with no experience term is a fixed distribution and is rejected. A
  coefficient is non-zero, and its sign must agree with its declared `effect`
  (`positive` or `negative`). For example, a longer resolution time has a
  `negative` effect on CSAT.
- `category_probabilities(signals)` returns the closed-form expected distribution
  given the realized signals.

## 5. Non-response mechanism

```
logit(p) = logit(base_rate) + sum(response.terms[k] * x_k) + latent_weight * latent
responded = u_response < p
```

| `mechanism` | Required parameters |
|---|---|
| `mcar` | no non-zero term, `latent_weight = 0` (`base_rate = 1` means complete response) |
| `mar` | at least one non-zero term, `latent_weight = 0` |
| `mnar` | `latent_weight != 0` (selective on the respondent's latent satisfaction) |

The declared mechanism must be the one its parameters imply, so a selective model
cannot be labeled random. `base_rate` is in (0, 1], and 1 is only valid for `mcar`.
`response_probability(signals)` is closed-form for `mcar` and `mar`. For `mnar` it
raises, because it depends on the latent.

`summarize` reports `eligible`, `responded`, `response_rate` and `metric`. The
metric is over respondents only, and `non_response_imputed` is always `false`.
Consumers that need population estimates must model the non-response themselves
and state it.

## 6. Identity and determinism

| Item | Recipe |
|---|---|
| draw key | `deterministic_id("survey-draw", instrument_id, question_id, domain, entity_type, case_id, respondent_id, wave)` |
| response id | `deterministic_id("survey-response", model_id, model_version, draw_key)` |
| RNG | `CounterRandomSource(root_seed)` (`counter-v1`), stream `survey.<instrument_id>`, entity `draw_key` |
| draws | mechanism `score` (latent noise) and mechanism `response` (non-response), `draw_index` 0 |

- Draws depend on logical identity, not on call order. Restart, replay and parallel
  evaluation give the same records.
- `wave` separates repeated surveys of the same case and respondent.
- The draw key excludes the model version. Two parameter versions of one
  instrument see the same uniforms for the same subject (common random numbers),
  so their differences come from the parameters alone.
- `root_seed` is the run's seed. Adapters pass the workload seed (ADR-0012) and do
  not introduce process-global randomness.

## 7. Response record

`SurveyResponse` (`contract_version` `1.0`):

| Field | Content |
|---|---|
| `response_id` | Section 6. |
| `instrument_id`, `question_id`, `instrument_kind` | Instrument and question. |
| `scale_low`, `scale_high` | Scale of the instrument. |
| `status` | `responded` or `non_response`. |
| `score` | Integer in the scale if responded, `null` otherwise. |
| `observed_at_us` | Logical instant in microseconds, set by the adapter. No wall clock. |
| `subject` | `respondent_id`, `domain`, `entity_type`, `case_id`, `wave`. |
| `signals` | Raw observed values used, keyed by signal name. |
| `provenance` | `synthetic: true`, `parameter_status: "assumed"`, `model_id`, `model_version`, `parameters_hash`, `root_seed`, `rng`, `stream`, `draw_key`. |

`synthetic` and `parameter_status` are fixed literals. A record that claims anything
else is invalid.

## 8. Claims and evidence

| Kind (ADR-0003) | Allowed | Example |
|---|---|---|
| MECHANISTIC | yes | observed score frequencies agree with `category_probabilities` of the realized signals, within a declared tolerance; MAR response rate agrees with `response_probability` |
| INVARIANT | yes | scores within scale; `eligible = responded + non-responses`; same seed gives same records |
| ANALYTICAL | no | |
| REFERENCE_SIMULATION | no | |
| EMPIRICAL | no | |

`check_claim_kind` enforces this. Mechanistic agreement is valid only relative to
the synthetic mechanism: it shows that the implementation follows its declared
model, not that people respond this way. The configured parameters are never the
ground truth of the score itself. Expectations are conditioned on realized
experience and on the non-response mechanism. Empirical validation against real
surveys is separate future work and does not relabel a v1 model.

## 9. Fixtures

- `example-csat-v1.model.json` is an illustrative CSAT model. Its population and
  signal sources show the shape and are not bound to the ITSM workload entity
  types. #746 owns the real ITSM binding and parameters.
- `example-csat-v1.responses.jsonl` holds six records drawn from it with seed
  `20261206`. A test redraws them and requires byte-identical JSON.

## Decisions

- **Ordered logit.** It is chosen for its closed-form category probabilities and
  monotone, interpretable effects. Another family is a new contract major.
- **One model per instrument.** Joint models of several instruments, such as
  correlated CSAT and NPS from the same respondent, are out of scope in v1.
- **Records, not datasets.** The contract defines records. Exporting them as a
  dataset under ADR-0013 is a later, additive step.
