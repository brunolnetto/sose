# Sales Pipeline Domain Specification

## Status

**Executable reference domain (v1.4), admitted by `metric_domain_catalog`, not by
`builtin_catalog`.**

- **Issues:** #732 (child of #711; derivation plan #704), #757 (pipeline forecast),
  #963 (opt-in subscription lifecycle), #1079 (opt-in marketing lead intake)
- **Version:** 1.4. Version 1.1 adds workload mode (section 17); version 1.2 adds the
  pipeline forecast of workload mode (section 18); version 1.3 adds the opt-in
  subscription lifecycle (section 4.8); version 1.4 adds the opt-in marketing lead
  intake and the won-contract handoff (section 19). Renaming a state,
  event or entity, changing a cardinality or removing an invariant is a new major
  version. Adding a term, an invariant or an ambiguity is a minor version.
- **Code:** `src/sose/examples/sales_pipeline/`
- **Related:** [metric catalog derivation plan](../../architecture/metric-catalog-derivation.md),
  [forecast contract](../../architecture/forecast-contract.md) (ADR-0016, #754),
  [ADR-0012](../../architecture/decisions/adr-0012-seeded-domain-workload-generation.md)
  (workload mode), [Order to Cash](../order-to-cash/specification.md),
  [Subscription SaaS](../subscription-saas/specification.md),
  [metric derivations](metrics.md).

The builtin catalog is pinned domain-for-domain by the canonical byte-identity
baseline of #702 (`tests/fixtures/canonical_byte_identity/baseline.json`), which only a
reviewed decision may regenerate. This domain is therefore admitted by its own
explicit registry, `sose.examples.catalog.metric_domain_catalog()`, and runs through the
same `DomainDefinition` and `SimulationJob` APIs as the builtin domains. No builtin
domain, fixture or baseline changes.

## 1. Purpose and scope

The domain models how a B2B sales organization turns prospects into customers: a lead
is worked and qualified, becomes an opportunity owned by a sales rep, moves through the
pipeline stages, and is closed won when its contract is signed, or closed lost. It is
the causal source of the `sales.*` metrics of the derivation plan: every count, amount
and timestamp a metric reads is a recorded transition or a configured attribute.

Inside the domain: accounts, sales reps and their portfolio capacity, leads,
opportunities (new business and expansion), contracts, and quotas as exogenous input.

Outside the domain:

- marketing campaigns, lead sources and attribution (Marketing Funnel, #733);
- order fulfillment, invoicing and cash collection (Order to Cash);
- subscription lifecycle, billing, renewal and churn (Subscription SaaS);
- revenue recognition and the ledger (Record to Report);
- headcount, hiring and compensation of reps (Workforce, #734);
- market totals, competitors and price lists (exogenous, #710).

## 2. Operational story

A lead arrives for an account and a rep. The rep works it, then qualifies or
disqualifies it. A qualified lead becomes an opportunity only when its rep has room in
the portfolio: a rep works at most `rep_capacity` open opportunities at once, and a
qualified lead waits until one of them closes. An expansion opportunity is opened for
an account that is already a customer; it has no lead.

The opportunity moves from qualification to proposal (where its amount or expected
close date may be revised) and to negotiation, where a contract is drafted at the
current amount, less the negotiated discount, and issued. When the customer signs, the
opportunity is closed won and the account is a customer. The opportunity can instead be
lost at any open stage, for a recorded reason; an open contract is then withdrawn.
Closing an opportunity frees one unit of its rep's capacity.

Management sets each rep a quota per period. A quota is a target supplied from outside
the simulation; nothing in the process produces or changes it.

## 3. Glossary

| Term | Definition |
|---|---|
| Account | An organization the pipeline sells to. It is a customer once one of its contracts is signed (derived, never stored). |
| Sales rep | The person who owns leads and opportunities. Its portfolio capacity is a durable resource. |
| Quota | An exogenous sales target of one rep over a half-open period. |
| Lead | A prospect of one account, assigned to one rep, before qualification. |
| Opportunity | A potential deal with one account, owned by one rep, moving through the pipeline stages. |
| Contract | The agreement that closes an opportunity won when signed. |
| Pipeline stage | One of the open opportunity states: qualification, proposal, negotiation. |
| Revision | One recorded change of an opportunity's amount or expected close date. |
| Booking | The value of a signed contract, at its signing time. It is not recognized revenue. |
| Pipeline | The opportunities open at an instant. |

## 4. Entities and data model

Every entity carries `pipeline_id`, the job that owns the run. Identities are
`deterministic_id` recipes over the pipeline and a natural key or case ordinal
(`identity.py`). Amounts are integers in minor units of one currency.

### 4.1 Account

- **Type:** `sales_account`; no lifecycle (empty state).
- **Configured:** `key`.
- **Derived, not stored:** whether it is a customer.

### 4.2 Sales rep

- **Type:** `sales_rep`; no lifecycle.
- **Configured:** `key`, `capacity` (maximum open opportunities).
- **Resource:** `sales_rep:<key>`, a durable resource of the same capacity.

### 4.3 Quota

- **Type:** `sales_quota`; no lifecycle.
- **Exogenous input:** `rep_id`, `period_start`, `period_end`, `amount_minor`,
  `currency`, `source = "exogenous"`.

### 4.4 Lead

- **Type:** `sales_lead`; `LeadChart`.
- **Configured:** `ordinal`, `account_id`, `rep_id`.
- **Recorded by a transition:** `opportunity_id` (`convert`), `disqualification_reason`
  (`disqualify`).

### 4.5 Opportunity

- **Type:** `sales_opportunity`; `OpportunityChart`.
- **Configured:** `ordinal`, `kind` (`new_business` or `expansion`), `account_id`,
  `rep_id`, `lead_id` (null for expansion), `currency`.
- **Current values:** `amount_minor`, `expected_close_at`.
- **Append-only history:** `revisions`, a list of `[revised_at, amount_minor,
  expected_close_at]`, starting with the values at creation.
- **Recorded by a transition:** `contract_id` (`win`), `loss_reason` (`lose`).

### 4.6 Contract

- **Type:** `sales_contract`; `ContractChart`. At most one per opportunity in v1.
- **Configured at drafting:** `opportunity_id`, `account_id`, `currency`,
  `list_amount_minor` (the opportunity's amount when drafted), `contract_amount_minor`
  (after the discount), `term_months`.
- **Derived, not stored:** the discount, `1 - contract_amount / list_amount`.

### 4.7 Entity relationship diagram

```mermaid
erDiagram
    SALES_ACCOUNT ||--o{ SALES_LEAD : "prospect of"
    SALES_ACCOUNT ||--o{ SALES_OPPORTUNITY : "deal with"
    SALES_ACCOUNT ||--o{ SALES_CONTRACT : "signs"
    SALES_REP ||--o{ SALES_LEAD : "works"
    SALES_REP ||--o{ SALES_OPPORTUNITY : "owns"
    SALES_REP ||--o{ SALES_QUOTA : "is set"
    SALES_LEAD |o--o| SALES_OPPORTUNITY : "converts into"
    SALES_OPPORTUNITY ||--o| SALES_CONTRACT : "closed by"
    SALES_ACCOUNT ||--o{ SALES_SUBSCRIPTION_EVENT : "subscribes (opt-in)"
```

| Relation | Cardinality | Held by |
|---|---|---|
| Lead to opportunity | 0..1 to 0..1; a new-business opportunity has exactly one lead | `Lead.opportunity_id`, `Opportunity.lead_id` |
| Opportunity to contract | 1 to 0..1 | `Contract.opportunity_id`, `Opportunity.contract_id` once won |
| Rep to open opportunity | 1 to 0..`capacity` at any instant | rep resource reservations |
| Rep to quota | 1 to 0..N | `Quota.rep_id` |
| Account to subscription event | 1 to 0..N (opt-in) | `SubscriptionEvent.account_id`, `contract_ids` |

Durable operational records: the transition log (`entity.state_transition` events),
consumed-command markers, rep resource demands and reservations, and the job's
simulation position. Entity timestamps are never copied into attributes.

### 4.8 Subscription event (opt-in, #963)

- **Type:** `sales_subscription_event`; chart `SubscriptionEventChart` (section 5.4):
  saved `pending`, then `record`ed by the run; its attributes are immutable once saved.
  Recorded only when the configuration sets `subscriptions`; canonical runs record
  none, and register no subscription chart.
- **Recorded:** `account_id`, `sequence` (0-based per account), `kind` (`start`,
  `renewal`, `expansion`, `contraction`, `churn`), `mrr_minor_numerator` and
  `mrr_minor_denominator` (the monthly recurring revenue after the event, in minor
  units, as an exact fraction in lowest terms; 0 only after a churn), `currency`, `contract_ids` (the
  signed contracts that started or expanded the subscription; empty for a term
  decision), `owner` and `provenance` (from the configuration). The time the event
  takes effect is its `created_at`.
- **Rule (`subscriptions.py`):** each account has one co-termed subscription. A
  contract signed while the account has no active subscription starts one, with MRR =
  contract amount / `term_months`, exact (never rounded, so a full term accrues exactly
  the contract amount); a contract signed
  while it is active expands it by its own MRR. At the first tick at or after the end
  of each term (`term_months` x 365.2425 / 12 days from the start, then every term,
  counted from the exact term end) one seeded draw of stream
  `sales_pipeline.subscription`, mechanism `term_decision`, keyed by the account and the
  decision ordinal, decides churn (`churn_probability`), exact contraction by
  `contraction_bp` (`contraction_probability`) or renewal. A contract signed at the
  tick of a term decision renews the subscription with that contract added (one
  expansion, no draw); contracts signed at one instant are one event.
- **Derived, not stored:** accrued recurring revenue. The lifecycle is not billing
  or cash, and no cost of revenue is recorded.
- **Exported (#1034):** as the generic canonical-export dataset
  `entity.sales_subscription_event`. The `record` transition, written by the run's
  owner, is the evidence that attributes the event to the run (canonical export
  contract, section 6); an entity without a run-owned transition is never exported.
  Every attribute above is a declared column, `emit="when_observed"`, so a run without
  `subscriptions` exports byte for byte as before; `contract_ids` is a `json` column and
  the MRR stays two integer columns. `sose.unit_economics` accrued revenue is
  reproducible from the exported rows alone (`docs/architecture/unit-economics.md`).

## 5. StateCharts

All the charts refuse an event their state or guard does not allow
(`allow_event_without_transition = False`); a refused event writes nothing. Guards read
event keywords, never another aggregate.

### 5.1 Lead

```mermaid
stateDiagram-v2
    [*] --> new
    new --> working: work
    working --> qualified: qualify
    new --> disqualified: disqualify [reason]
    working --> disqualified: disqualify [reason]
    qualified --> disqualified: disqualify [reason]
    qualified --> converted: convert [opportunity_id]
    converted --> [*]
    disqualified --> [*]
```

### 5.2 Opportunity

```mermaid
stateDiagram-v2
    [*] --> qualification
    qualification --> proposal: propose
    proposal --> negotiation: negotiate
    negotiation --> proposal: revise_proposal
    qualification --> qualification: revise [amount or close date]
    proposal --> proposal: revise [amount or close date]
    negotiation --> negotiation: revise [amount or close date]
    negotiation --> closed_won: win [contract signed]
    qualification --> closed_lost: lose [reason]
    proposal --> closed_lost: lose [reason]
    negotiation --> closed_lost: lose [reason, contract not signed]
    closed_won --> [*]
    closed_lost --> [*]
```

`revise` is a self-transition: it keeps the stage and appends a revision, so the value
known at any instant stays readable. Loss reasons: `competitor`, `price`,
`no_decision`, `timing`. Disqualification reasons: `not_a_fit`, `no_budget`,
`unreachable`.

### 5.3 Contract

```mermaid
stateDiagram-v2
    [*] --> drafted
    drafted --> sent: issue
    sent --> signed: sign
    drafted --> withdrawn: withdraw
    sent --> withdrawn: withdraw
    signed --> [*]
    withdrawn --> [*]
```

### 5.4 Subscription event (opt-in, #1034)

Registered only when `subscriptions` is set. The event is saved `pending` with its
attributes, then the same reconciliation runs `record`. A crash between the two leaves
it `pending`; the rerun of the tick (`run_tick(recover=True)`) records it, so the run,
and its export, equal an uncrashed one.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> recorded: record
    recorded --> [*]
```

## 6. Process

### 6.1 Process diagram

```mermaid
flowchart LR
    A[lead arrives] --> W[work]
    W --> Q{qualify?}
    Q -- no --> D[disqualified]
    Q -- yes --> C{rep has capacity?}
    C -- no, wait --> C
    C -- yes --> O[opportunity: qualification]
    X[customer account: expansion] --> C
    O --> P[proposal]
    P --> N[negotiation: contract drafted and issued]
    N -- signed --> WON[closed won]
    O -- lost --> LOST[closed lost]
    P -- lost --> LOST
    N -- lost, contract withdrawn --> LOST
    WON --> R[rep capacity released]
    LOST --> R
```

### 6.2 Happy path

`work` after `delays.work`, `qualify` after `delays.qualify`, then the rep's capacity
is reserved, the opportunity is saved and the lead converted. `propose` after
`delays.propose`, an optional `revise`, `negotiate` after `delays.negotiate`, the
contract is drafted and issued, `sign` after `delays.sign`, then `win`, then the rep's
capacity is released. A step is due when the entity's last transition is at least its
delay before the job's logical `now` (`reconcile.py`).

### 6.3 Sad paths

| Path | Behaviour |
|---|---|
| Lead disqualified | `disqualify` with a reason; no opportunity, no capacity used. |
| Lost at qualification or proposal | `lose` with a reason; capacity released; no contract. |
| Lost in negotiation | `lose`, then the issued contract is `withdraw`n; capacity released. |
| Rep at capacity | the qualified lead keeps a durable resource demand and waits; it converts in the tick the capacity is released. |
| Expansion before the account is a customer | no opportunity is opened until a contract of the account is signed. |
| Win without a signed contract | refused by the chart guard; nothing is written. |
| Loss after the contract is signed | refused by the chart guard: that opportunity is won. |
| Stage regression | `revise_proposal` returns negotiation to proposal, as a recorded transition. |
| Interrupted two-aggregate step | the next (recovered) tick completes it (section 9). |

### 6.4 Commands and events

Every state change is a command dispatched once (`Engine.dispatch(once=True)`) and keyed
by the entity, the version it was read at and the event. It is recorded as an
`entity.state_transition` event with `trigger`, `from_state`, `to_state` and the logical
`occurred_at`. Creation of a lead, an opportunity or a contract saves the record in the
chart's initial state at the logical `now`.

## 7. Invariants

Hard invariants hold for every completed tick. `invariants.check_invariants` reads a
pipeline back from the store and reports each violation under its identifier.

- **SALES-S1:** Every entity has a known type and state, and attributes of the right
  type; an attribute that a transition records is present exactly in the states that
  transition reaches.
- **SALES-R1:** Every reference points to an entity of the same pipeline and of the
  expected type.
- **SALES-R2:** A new-business opportunity has one converted lead of the same account
  and rep, and that lead names it.
- **SALES-R3:** An expansion opportunity has no lead, and its account had a signed
  contract at or before the opportunity was created.
- **SALES-T1:** An opportunity is created at or after its lead.
- **SALES-T2:** A won opportunity names its contract, and the contract was signed at or
  before the win.
- **SALES-T3:** Nothing happens to an opportunity after it closes.
- **SALES-X1:** An opportunity is closed won exactly when its contract is signed.
- **SALES-X2:** At every instant a rep holds at most `capacity` open opportunities.
- **SALES-C1:** A contract amount is positive and at most its list amount.

## 8. Evidence taxonomy

| Class | Examples | Changed by |
|---|---|---|
| Configured | account and rep keys, case path, amounts, discount, delays, capacity | the configuration; an explicit command (`revise`) for amount and close date |
| Recorded transition | every state change, its logical time, the recorded reason or reference | a StateChart transition |
| Derived | customer status, discount, stage durations, pipeline at an instant | a declared rule over records; never stored |
| Exogenous input | quotas; stage probabilities for a weighted pipeline | supplied from outside; never a simulation output |

The amounts, delays and outcomes of the canonical run are assumed, synthetic
parameters. They make the process executable; they are not empirical frequencies,
and no metric value of the run is empirical evidence.

## 9. Durable truth, restart and replay

The store is the only truth: the reconciler reads every entity and the rep resource
records back each tick, and keeps no state between ticks. Steps that change two
aggregates are ordered so that a retry completes them:

- conversion: reserve capacity, save the opportunity (idempotent by identity), then
  `convert` the lead;
- win: `sign` the contract, then `win` the opportunity, then release capacity;
- loss: `lose` the opportunity, then `withdraw` its open contract and release capacity.

A job that fails between two of these transactions keeps its tick unresolved; the next
`run_tick(recover=True)` of the same trigger reruns the reconciliation, which completes
the step. A restarted job on the same store ends with the same entities and events as
an uninterrupted one, and a replayed reconciliation writes nothing.

## 10. Configuration

`SalesPipelineConfig` (`config.py`), validated and frozen:

| Field | Default | Meaning |
|---|---|---|
| `start_at` | 2026-01-05 09:00 UTC | logical start |
| `tick_step` | 1 day | job tick |
| `currency` | `USD` | currency of every amount |
| `reps` | `rep-1`, `rep-2` | rep keys |
| `rep_capacity` | 2 | open opportunities per rep |
| `delays` | work 1 d, qualify 2 d, propose 3 d, negotiate 4 d, sign 3 d, expected cycle 30 d | assumed step delays |
| `cases` | six cases | account, rep, kind, arrival offset, amount, outcome, loss stage and reason, revised amount, discount (basis points), term |
| `quotas` | one per rep, Q1 2026 | exogenous targets |
| `forecast` | unset | opt-in pipeline forecast of workload mode (section 18); omitted from the serialized configuration when unset |
| `marketing_intake` | unset | opt-in marketing lead intake (section 19, #1079): `source_job_id` (required, the producing job), `win_probability` (0.6), `decision_delay_min` (3 days), `decision_delay_max` (10 days), `amount_min_minor` (1 200 000), `amount_max_minor` (6 000 000), `term_months` (12); assumed model parameters. Replaces the configured cases; refused with `forecast` or `subscriptions`. Omitted from the serialized configuration when unset |
| `subscriptions` | unset | opt-in subscription lifecycle (section 4.8, #963): `owner`, `provenance`, `churn_probability` (0.2), `contraction_probability` (0.2), `contraction_bp` (2000); assumed model parameters. Omitted from the serialized configuration when unset, so canonical runs and bytes are unchanged. Canonical cases only: workload mode records no subscription |

Configuration validation refuses unknown or duplicate reps, a disqualified expansion,
an expansion with no earlier won new-business case of its account, and an empty or
naive quota period. The default cases cover a win with a revision and a discount, a
loss in negotiation, a win delayed by rep capacity, a disqualified lead, a loss at
proposal and an expansion.

## 11. Metrics

The derivation of the twenty `sales.*` metrics of the plan (formula, timestamp,
evidence class, derivability and inputs) is in [metrics.md](metrics.md), declared in
`metric_catalog.py` and computed by `metrics.py`.

## 12. Interfaces for later work

- **Pipeline forecast (#757).** `history.open_pipeline(facts, t)` returns the
  opportunities open at `t` with their stage, amount and expected close date as known
  at `t`, from records at or before `t` only. Stage changes after `t`, revisions after
  `t` and the final outcome are never read. The pipeline forecast of workload mode
  (section 18) builds its snapshots with it; no stage probability is part of the
  process.
- **Unit economics (#741).** A won new-business opportunity identifies the account
  acquired and the time it became a customer (the contract's `sign` transition). An
  opportunity is never a customer. Acquisition cost is not modeled here. With the
  opt-in subscription lifecycle (section 4.8, #963), `sose.unit_economics` reads the
  subscription events as the recurring revenue and churn of the same accounts
  (`sales_subscriptions`).

## 13. Domain boundaries

### 13.1 Order to Cash

Order to Cash starts from a sales order. A signed contract is not an order, an invoice
or cash. Linking a contract to orders is a future composition.

### 13.2 Subscription SaaS

Subscription SaaS owns product subscriptions, plan changes, renewals and churn of its
own subscribers, which carry no price and no link to a sales account. By default a
signed contract here does not start a subscription and expansion bookings are not
expansion MRR. The opt-in subscription lifecycle (section 4.8, #963) is the commercial
subscription of the sales accounts themselves: it starts from a signed contract and is
priced from it, so unit economics can read recurring revenue and churn of the
acquisition cohort.

### 13.3 Marketing Funnel

Lead generation, sources and campaign attribution belong to Marketing Funnel (#733).
Here a lead simply arrives. Opt-in (#962), a case may name the marketing lead it came
from (`SalesCase.marketing_lead`: lead id, owner, provenance); the sales lead then
stores it as `marketing_lead`. Canonical cases set none, and the attribute is absent.
With the opt-in marketing intake (section 19, #1079) the lead arrives instead as a
`marketing_funnel.lead_accepted` boundary message.

## 14. Ambiguities the domain does not resolve

1. **Several contracts per opportunity.** v1 has at most one; a re-issued contract
   would need an ordinal.
2. **Reassignment.** A lead or opportunity keeps its rep for life.
3. **Partial wins and multi-year bookings.** A contract's value is booked once, at
   signing, whatever its term.
4. **Reopened opportunities.** A closed opportunity never reopens; a new attempt is a
   new opportunity.
5. **Currency.** One currency per pipeline; no exchange rate.

## 15. Non-goals

- The canonical run is one configured set of cases, so a rate over it is a property of
  the configuration. Population rates come from workload mode (section 17), whose
  branch weights are assumed model parameters, not empirical frequencies.
- No demand forecast, no revenue recognition, no acquisition cost. The pipeline
  forecast (section 18) is a planning step's estimate, not a process fact.
- No table is shaped for a metric.

## 16. Executable evidence

`process_audit.process_manifest()` lists, per process claim, the source and test files
that support it. The tests are under `tests/unit/sose/examples/sales_pipeline/` and
`tests/integration/sose/examples/sales_pipeline/`; the integration tests run on memory,
SQLite and PostgreSQL.

## 17. Workload mode

Workload mode (ADR-0012, PRD-0007, TRD-0007) is opt-in: a job initialized with a
`[domain.workload]` block (or `SimulationJob.initialize(config, workload=...)`) runs a
seeded population of deals instead of the configured cases. A job without it runs the
canonical reference above, byte for byte as before: the canonical charts, entities,
seed and reconciler are unchanged, and the workload case type is registered only for
workload jobs (`test_the_canonical_job_is_byte_identical_with_or_without_workload_support`).
Code: `workload_chart.py`, `workload.py`, `workload_invariants.py`.

### 17.1 The deal

A workload case is one `sales_workload_deal`: a prospect that arrives as a lead and,
once qualified, is the opportunity of the same case. Its chart is the lead chart up to
qualification followed by the opportunity stages, with a `pending` pre-arrival state:

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> new: arrive
    new --> working: work
    working --> qualified: qualify
    working --> disqualified: disqualify
    qualified --> qualification: convert
    qualification --> proposal: propose
    proposal --> negotiation: negotiate
    negotiation --> closed_won: win
    qualification --> closed_lost: lose
    proposal --> closed_lost: lose
    negotiation --> closed_lost: lose
    disqualified --> [*]
    closed_won --> [*]
    closed_lost --> [*]
```

`work` records the rep (round robin over `reps` by arrival index), `disqualify` and
`lose` their reason, `convert` the expected close date (`delays.expected_cycle` after
conversion) and `win` the contract; `win` keeps its guard, so a deal is won only with a
signed contract. The contract is a canonical `sales_contract` (canonical
`ContractChart`) whose `opportunity_id` is the deal, drafted with a `sales_account` for
the prospect (`prospect-<index>`) when the deal enters negotiation. The workload seed
records the reps, their exogenous quotas and each rep's capacity resource, as the
canonical seed does, and no configured case. Expansions, `revise` and
`revise_proposal` are not part of workload mode.

### 17.2 Process

Delays are the canonical `delays`: `work` after `delays.work`; the `qualification`
decision after `delays.qualify`; a qualified deal waits for one unit of its rep's
capacity and is then converted; the `proposal` decision `delays.propose` after
conversion and the `negotiation` decision `delays.negotiate` after `propose`; in
negotiation the contract is drafted and issued, and `delays.sign` after issue the
`close` decision is taken: the buyer signs (`sign`, then `win`) or does not (`lose`,
then `withdraw`). A closed deal gives its rep's capacity back in the same tick. Steps
happen at tick boundaries, so durations are quantized by `tick_step` (TRD-0007 §3.4).
Capacity waits are deterministic: rep capacity is a durable resource, granted in
request order.

### 17.3 Sampled decisions

| Point | Reached in | Candidates (default weight) | Default share |
|---|---|---|---|
| `qualification` | `working` | `qualify` (0.6), `disqualify` (0.4) | 0.6 / 0.4 |
| `proposal` | `qualification` | `propose` (3), `lose` (1) | 0.75 / 0.25 |
| `negotiation` | `proposal` | `negotiate` (2), `lose` (1) | 0.667 / 0.333 |
| `close` | `negotiation`, contract issued | `win` (1), `lose` (1) | 0.5 / 0.5 |

The weights are assumed model parameters. `lose` has one declared weight and each
point normalizes it against its own advance event; `[domain.workload.decisions]`
overrides a weight per point, and a weight of 0 forces a path. The reconciler reaches
every point with the reason the deal carries, and `close` is drawn with the signature
it decides, so every candidate is enabled at every point (`always_enabled`). The draw
is keyed by the workload seed, the deal's index, the point and the deal's version at
the decision; a retried tick, a restart or a crash between `sign` and `win` replays
the same choice.

### 17.4 Attributes

| Attribute | Distributions | Default | Meaning |
|---|---|---|---|
| `amount_minor` | uniform, constant, categorical | 2 000 000 | opportunity amount, rounded to an int |
| `discount_bp` | uniform, constant, categorical | 0 | contract discount, in `[0, 10000)` |
| `term_months` | constant, categorical | 12 | contract term |
| `loss_reason` | constant, categorical | `no_decision` | reason recorded if the deal is lost |
| `disqualification_reason` | constant, categorical | `not_a_fit` | reason recorded if it is disqualified |

No attribute encodes an outcome: each is a property of the prospect, and the reasons
are recorded only when the sampled decision takes that path.

```toml
[domain.workload.arrival]
kind = "poisson"
rate = 6
per = "P1D"

[domain.workload.horizon]
until = "P20D"

[domain.workload.attributes.amount_minor]
kind = "uniform"
low = 500000
high = 5000000
```

### 17.5 Ground truth and invariants

`sose.workload.ground_truth.assess_job` applies the #699 rules unchanged:

- **Invariant claims** (always eligible): index continuity, arrival conservation,
  arrival replay, transition precedence along the deal chart, horizon.
- **Mechanistic claims:** the arrival count, and the share of each candidate at each
  of the four points. They are eligible when the expected count per outcome reaches the
  `StatisticalRule` minimum (10 by default); a point reached by few deals is reported
  ineligible with that reason, never passed or failed.
- **Offered load is ineligible:** the domain declares no service model. The time a
  deal holds rep capacity depends on sampled decisions, so it is not derivable from
  the configuration alone.

`workload_invariants.check_job` adds the domain's own checks: rep capacity is never
exceeded and every open deal holds its rep's capacity (after every tick); one terminal
state per deal; a deal is won exactly when its contract is signed, signed at or before
the win, at the deal's amount less its discount; a lost deal's contract is withdrawn;
a terminal deal holds and requests no capacity; no step happens before its delay.

The canonical `metrics.py` derivations read leads and opportunities and are not
computed over workload deals.

## 18. Pipeline forecast

Workload mode may issue a pipeline forecast of the won amount per period (#757,
umbrella #706). It is opt-in through the `forecast` block of the configuration and is
specified in [forecast.md](forecast.md): a domain-local pipeline forecast contract
next to the demand contract of ADR-0016, issued at each bucket's cutoff from the deals
known strictly before it, stored durably before its period starts, and compared after
the period with the deals won in it and with a declared naive baseline. It makes
`sales.forecast_accuracy` derivable in workload mode ([metrics.md](metrics.md)).
Canonical runs never read the block. Code: `forecast_contract.py`, `forecast_config.py`,
`forecast.py`.

## 19. Marketing lead intake and the won contract (#1079)

Opt-in through `marketing_intake`; the digital service provider
(`sose.examples.digital_service`) composes it. The job then works no configured
case, account, rep or quota. At each tick it consumes, in acceptance order, every
`marketing_funnel.lead_accepted` v1 boundary message (ADR-0006) produced by then:
claim, consume and acknowledge commit in one transaction with everything the
consumption creates, so a retried or restarted tick never opens an opportunity twice.

The intake reads only the messages of `source_job_id`: each message's identity is
qualified by its publishing job and its payload names it (`source_owner_id`), so
two organizations on one store never read each other's messages; the first
message it cannot claim stops the pass. Each accepted lead opens one `sales_inbound_opportunity` (its own chart, registered
only with the intake): `pending -> open` (`receive`, at the receipt instant), then
`closed_won` (`win`) or `closed_lost` (`lose`, which records `loss_reason`) at a
decision time drawn in `[decision_delay_min, decision_delay_max]`. It carries the
marketing lead id, its visitor, the boundary message id, the amount drawn in
`[amount_min_minor, amount_max_minor]` (integer minor units of `currency`) and
`term_months`. Draws are counter draws of stream `sales_pipeline/marketing_intake`,
keyed by the marketing lead (mechanisms `outcome`, `amount`, `decision_delay`,
`loss_reason`). A lost opportunity is the chain's failure path: nothing is handed on.

Every win becomes one `sales_pipeline.contract_won` v1 boundary message to
`subscription_saas` (`contract_handoff.publish_contracts_won`): identity the
opportunity and the `win` occurrence, causation the durable `win` transition event,
payload the opportunity id, the marketing lead id, `won_at`, `amount_minor`,
`currency` and `term_months`. The amount and term are the seam for billing
(`cards_payments`) and posting (`record_to_report`); a second destination reads the
same wins under its own identities. Code: `intake_config.py`, `marketing_intake.py`,
`contract_handoff.py`.
