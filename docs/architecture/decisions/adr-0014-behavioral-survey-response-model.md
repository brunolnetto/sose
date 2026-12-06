# ADR-0014 — Versioned, assumed behavioral model for synthetic survey responses

- **Status:** Accepted
- **Date:** 2026-12-06
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none. The contract document
  [`behavioral-response-contract.md`](../behavioral-response-contract.md) is the
  technical specification; the issue's PR plan (#745) keeps it to one ADR plus a
  contract.
- **Related issues:** #745 (this decision), #708 (umbrella), #746, #747, #748
  (domain adapters), #704 (metric catalog plan), #697 (workload identity and seeds)
- **Supersedes:** none
- **Superseded by:** none

## Context

The metric catalog plan (`docs/architecture/metric-catalog-derivation.md`, #704)
puts `support.csat`, `customer.csat`, `customer.nps`,
`customer.customer_effort_score`, `customer.customer_health_score` and
`hr.employee_engagement_score` in tier 2 or 3: they need "modeled survey
attributes". No SOSE domain produces survey responses today, and no real survey
data is collected.

The simplest generator would draw each score from a configured distribution
(for example, CSAT 4.2 on average). That is circular: the metric would reproduce its
configuration and say nothing about the simulated process. It would also invite
reading synthetic numbers as customer or employee sentiment.

The workload mode (ADR-0012, TRD-0007) now produces populations with variation
in experience: ITSM incidents have resolution times, escalations, reopens and SLA
breaches (`src/sose/examples/itsm/workload_metrics.py`). A response model can be
conditioned on that persisted experience instead.

ADR-0003 defines the claim kinds. It has no kind for a parameter that is simply
chosen. A survey generator must therefore state which of its claims are
MECHANISTIC, which are INVARIANT, and that its parameters are assumptions, not
EMPIRICAL evidence.

The adapters for ITSM (#746), Subscription SaaS (#747) and Workforce (#748) need one
contract before they write code, so that the common logic is not implemented three
times and the instruments are not mixed.

## Decision

Adopt [`behavioral-response-contract.md`](../behavioral-response-contract.md) as v1
of the behavioral response contract (`sose.behavioral-response`, version `1.0`),
with typed models and validation in `src/sose/survey/`. Its mandatory parts are:

1. **Modeling hypothesis.** A survey response is a function of the respondent's
   persisted operational experience plus seeded noise. Experience enters through
   declared *signals*. The score follows an ordered-logit (cumulative-link) model:
   `P(Y <= low + j) = sigmoid(theta_j - eta)`, with
   `eta = sum(beta_k * x_k)` over normalized signals. A model with no experience
   term is rejected, so no adapter can start from a fixed score distribution.
2. **Separate instruments and fixed scales.** CSAT (1–5, customer), NPS (0–10,
   customer), CES (1–7 agreement that the issue was easy to handle, higher is
   less effort, customer) and engagement (1–5, employee) are distinct instruments.
   v1 fixes each scale and respondent role. They are never converted to one common
   scale, and a summary refuses to mix instruments or model versions. Each has its
   own headline metric (CSAT top-two-box share, NPS promoters minus detractors,
   CES and engagement mean).
3. **Health is not a survey response.** A customer health score is a derived index
   over signals and, where defined, responses. It is not drawn by this model.
   #747 must define it as a documented derivation.
4. **Assumed parameters.** Every model carries `parameter_status: "assumed"`, a
   `rationale`, a `model_id` and a `model_version` (`MAJOR.MINOR`). Thresholds,
   coefficients and response rates are assumptions. v1 accepts no other status,
   so a model cannot be labeled calibrated or empirical. Each coefficient
   declares its assumed direction (`positive` or `negative`), and the sign must
   agree with it.
5. **Signals and leakage.** A signal names its persisted source, kind (duration,
   count, flag, ratio), unit and normalization (`clip((v - center) / spread, ±cap)`).
   A signal may not read a survey response: names such as `score` or `csat` and
   sources under `survey.` are rejected. A missing signal makes the response
   unavailable. It is never imputed or replaced by an arbitrary proxy.
6. **Population and eligibility.** An instrument names its population: domain,
   entity type and the persisted trigger that makes a case eligible
   (`incident.closed`, for example). Eligibility is decided from persisted
   experience before any draw. Eligible units always get a record, either a
   response or a `non_response`, so rates keep their denominator.
7. **Non-response.** Response propensity is
   `logit(p) = logit(base_rate) + sum(gamma_k * x_k) + latent_weight * latent`.
   The declared mechanism must match the parameters: `mcar` (constant), `mar`
   (depends on observed signals) or `mnar` (depends on the latent satisfaction).
   A model with selective propensity cannot be labeled random. Summaries report
   eligible count, response count and response rate. Their metric is over
   respondents only, and they state that non-response is not imputed.
8. **Identity and determinism.** Draws use the counter RNG
   (`CounterRandomSource`, ADR-0012) with stream `survey.<instrument_id>` and a
   `draw_key = deterministic_id("survey-draw", instrument, question, domain,
   entity type, case, respondent, wave)`. There are two mechanisms: `score` (the
   latent) and `response`. Draws depend on identity, not on call order, so restart
   and parallelism give the same records. The draw key excludes the model version,
   so parameter versions share common random numbers. `response_id` adds the model
   id and version.
9. **Record and provenance.** Each record has the instrument, question, kind,
   scale, status, score, logical instant (`observed_at_us`, no wall clock),
   subject (respondent, domain, entity type, case, wave), the raw signal values,
   and provenance: `synthetic: true`, `parameter_status: "assumed"`, model id and
   version, `parameters_hash` (SHA-256 of the canonical model JSON), root seed,
   RNG, stream and draw key.
10. **Claim semantics.** Claims about survey metrics may be MECHANISTIC or
    INVARIANT only:
    - MECHANISTIC: expectations computed from the configured parameters and the
      *realized experience signals* (the closed-form category probabilities, and
      the response probability under `mcar` or `mar`), compared within a declared
      tolerance. They are valid only relative to the synthetic mechanism.
    - INVARIANT: scale bounds, status and score consistency, determinism, the
      eligible count equal to responses plus non-responses.

    EMPIRICAL, ANALYTICAL and REFERENCE_SIMULATION claims are rejected. Empirical
    validation of a model against real surveys is separate future work. It must
    not change a v1 model's status in place.

## Decision drivers

- Metrics must carry information about the simulated process, not only replay
  their configuration (#708 circularity risk).
- Synthetic scores must never be read as empirical sentiment (ADR-0003).
- CSAT, NPS, CES and engagement measure different things on different scales.
- Biased non-response changes means and rates; it must be explicit.
- Reproducibility and restart equivalence are core guarantees (ADR-0012).
- Three domain adapters must share one implementation.

## Consequences

### Positive

- Survey metrics move with operational experience. Worse experience shifts the
  score distribution down, as stated by the declared effects.
- Every record can be traced to its model version, parameters hash and seed.
- Adapters only map persisted experience to signals and choose parameters.
- Mechanistic expectations are computable from configuration and realized
  signals, so observed frequencies can be checked within a tolerance.

### Negative / trade-offs

- The ordered logit is one choice among many. Its parameters are assumptions and
  their realism is not validated.
- MNAR response has no closed-form response probability in v1. Claims about it
  need simulation over seeds, or are not eligible.
- Mechanistic agreement only shows that the implementation follows its own
  mechanism. It shows nothing about real customers or employees.

### Constraints introduced

- No adapter may draw scores from a distribution that ignores experience.
- Every response record carries the synthetic and assumed labels and its
  provenance.
- A change of scale, instrument meaning or record fields is a new contract major.
  A parameter change is a new `model_version`.
- Survey responses are written under a `survey.` namespace and are never used as
  experience signals.

## Alternatives considered

### Fixed score distributions per domain

Simple, and it gives plausible averages. Rejected because it is circular and carries
no process information (#708).

### Draw the response directly from a configured target mean

It is easy to calibrate to a desired headline value. Rejected for the same
circularity: the "ground truth" of the score would be its own configuration.

### One common 0–100 sentiment scale for all instruments

It would make cross-domain dashboards simpler. Rejected because the instruments
measure different constructs, and conversion invents equivalences (#745 guardrail).

### Ignore non-response

It is simpler, and every eligible unit gets a score. Rejected because real surveys
have selective non-response, and hiding it changes the interpretation of means and
rates.

### Per-domain models without a common contract

Each domain could tune freely. Rejected because identity, provenance, claim rules
and leakage checks would be duplicated and would drift.

## Compatibility and migration

Additive. No existing domain, persisted record, export dataset or default changes.
Canonical reference runs are unchanged (#702 byte identity). No v1 scientific
freeze is touched or reclassified (ADR-0007). `sose.survey` is a provisional API
under ADR-0011 until `sose.api` re-exports it.

## Verification

- `tests/unit/sose/survey/test_survey_contract_models.py`: scale per instrument,
  respondent roles, rejection of non-assumed status, leakage guard, mandatory
  experience terms, coefficient signs, thresholds, mechanism consistency and the
  metric definitions.
- `tests/unit/sose/survey/test_survey_response_draws.py`: the v1 example records
  are reproduced byte for byte; draws depend on identity, not order; common random
  numbers across versions; observed frequencies agree with the closed-form
  expectation; MAR and MNAR non-response; no imputation of missing signals;
  rejection of EMPIRICAL and other claim kinds.
- Each adapter (#746–#748) adds a conformance test that its signals come from
  persisted experience and that its runs are reproducible from the seed.

## References

- ADR-0003 (ground-truth taxonomy), ADR-0005 (canonical experiment data product),
  ADR-0007 (versioned scientific freezes), ADR-0011 (deprecation policy),
  ADR-0012 (seeded workload generation), ADR-0013 (canonical export contract).
- `docs/architecture/metric-catalog-derivation.md` (#704).
- `src/sose/core/randomness.py` (`CounterRandomSource`), `src/sose/core/identity.py`.
- `src/sose/examples/itsm/workload_metrics.py` (persisted ITSM experience).

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision
require a new ADR that supersedes this one.
