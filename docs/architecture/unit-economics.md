# Unit economics: CAC, LTV, CAC payback, LTV/CAC and revenue per employee (#741)

- **Status:** Implemented (provisional API under ADR-0011)
- **Date:** 2026-12-06
- **Related:** #705 (umbrella), #739 / ADR-0017 (postings), #740
  ([financial-consolidation.md](financial-consolidation.md)), #704 /
  [metric-catalog-derivation.md](metric-catalog-derivation.md), #496 (organization
  composition), source domains #732 (sales pipeline), #733 (marketing funnel),
  #734 (workforce and recruiting)
- **Code:** `src/sose/unit_economics/` (`catalog.py`, `facts.py`, `sources.py`,
  `postings.py`, `acquisition.py`, `productivity.py`, `results.py`; subscription lifecycle (#963):
  `subscriptions.py`, `lifetime.py`; its feed: `src/sose/examples/sales_pipeline/subscriptions.py`;
  one owner (#964): `ownership.py`)

## Decision record impact

No new ADR. This is a read-only projector over records the source domains already
persist. It changes no domain, chart, posting rule, export or canonical run, and
nothing calls it from a simulation, so canonical bytes and frozen evidence are
unchanged.

The lead bridge (#962) adds one opt-in field to `sales_pipeline`:
`SalesCase.marketing_lead` (a `MarketingLeadLink`). When it is unset it is omitted from
the serialized case and the sales lead stores no attribute, so canonical
configurations, runs and bytes are unchanged
(`tests/unit/sose/examples/test_canonical_byte_identity.py`).

The subscription feed (#963) adds one opt-in field to `sales_pipeline`:
`SalesPipelineConfig.subscriptions` (a `SubscriptionLifecycle`). When it is unset it
is omitted from the serialized configuration, the reconciler records no subscription
event and draws nothing, so canonical configurations, runs, bytes and the seed map are
unchanged.

## What it does

`measure_unit_economics(window, costs=..., customers=..., revenue=..., workforce=...,
horizon_end=...)` returns one `UnitEconomicsResult` per metric. Each result carries:

- `status`: `value`, `undefined` (a zero denominator, such as an empty cohort) or
  `not_calculable` (a source is missing, duplicated, in another currency, for another
  period or not observed through the window). Neither of the last two is ever 0;
- `derivability` (`derived` or `proxy` for this result; `not_derivable` when the
  metric is not derivable from main) and `evidence` (`observed`, `inferable` or
  `assumed`: the weakest source decides, and a combination of observed facts is
  `inferable`);
- `window`, `currency`, `population` (the size of the eligible population),
  `sources` (domain, run and how far each was observed), `coverage` counts and a
  `reason` that names every proxy or failure.

The facts are adapted from persisted records by `sources.py`; the projector itself
never reads a store and never writes.

| Adapter | Reads | Evidence |
|---|---|---|
| `marketing_costs(store, window, currency=, job_id=)` | `marketing_funnel` campaigns: `daily_budget_minor` over the time between the `launch` and `end` transitions inside the window, one cost item per campaign | `assumed`: the budget is assumed to be paced exactly; no media invoice exists. The domain does not persist its currency, so the caller states it |
| `sales_customers(store, pipeline_id)` | `sales_pipeline` contracts with their `sign` transition time, kind of the opportunity, amount and `term_months`, grouped by account | `observed` |
| `workforce_employees(store, job_id)` | `workforce_recruiting` employees: hire (`created_at`), exit (`separate` transition) and, when the run records them, the effective-dated `contract_terms` (#960) as `FteTerm`s: FTE = `weekly_hours / standard_weekly_hours`, with the term's `owner` and `provenance` | `observed`; the canonical run records no contract terms, so no FTE |
| `revenue_from_report(report, owner_id=, period=, currency=)` | `finance.revenue` of the owner statement of the #740 report, for one closed `YYYY-MM` period | `observed` (or `assumed` for an assumed-value statement) |
| `bookings_revenue(customers, window, currency=)` | contract value signed in the window (every account and kind) | `observed`, but a proxy for revenue |
| `sales_subscriptions(store, pipeline_id)` (#963) | `sales_pipeline` subscription events, recorded only with the opt-in `subscriptions`: kind, `created_at`, MRR after the event, currency and owner, per account; `None` when the run recorded none | `observed` |
| `cost_of_revenue_by_month(report, span, owner_id=, currency=)` (#963) | cost of goods sold (`finance.revenue - finance.gross_profit`) of the owner statement of the #740 report, one accrual pool per UTC calendar month that the span touches; a month without a published figure keeps its amount missing | `observed` (or `assumed` for an assumed-value statement) |
| `posted_acquisition_costs(ledger, period_states, accounts, owner_id=, period=, currency=)` (`postings.py`, #961) | net debit of each expense account that `AcquisitionAccounts` maps to `sales` or `marketing`, in a replayed #739 posting ledger, for one owner, `YYYY-MM` period, currency and value status: one cost item per account and component | `observed` (or `assumed` for assumed-value postings); observed through the period end only when Record to Report closed the period |

Each source records `observed_until`, the committed logical time of the job that wrote
it. A metric is `not_calculable` when a source it reads was not observed through the
window end (the LTV horizon end for LTV): records not yet written are unknown, not 0.

## The acquisition cohort

CAC, LTV, payback and LTV/CAC all read one cohort: the accounts whose **first signed
contract is a new-business contract signed in the window** `[start, end)` (the
sales-pipeline specification section 12 names the `sign` transition as the moment an
account becomes a customer). Therefore:

- an opportunity, won or open, is never a customer; a won-looking opportunity whose
  contract was never signed is not acquired;
- an expansion contract never acquires, and an account that was a customer before the
  window (or whose first signed contract is an expansion) is not in the cohort;
- a contract signed exactly at the window end belongs to the next window.

## Metrics

| Metric | Unit | Formula | On main | Why not exact |
|---|---|---|---|---|
| `finance.cac` | minor units per acquired customer | acquisition cost of the window / cohort size | proxy (`assumed`) | No SOSE domain records sales cost (no rep compensation or sales expense; the reference chart maps no expense account). `derived` once sales and marketing cost items of the window are both supplied, for example sales expense posted under a chart that maps it (`posted_acquisition_costs`, #961); with either missing, a proxy whose `reason` names the missing category |
| `finance.ltv` | minor units per acquired customer | contract value of the cohort's own contracts signed in `[window start, horizon end)` / cohort size | proxy (`inferable`) | Booked value realized to the horizon, not a projected lifetime value: no recurring revenue, no cost of revenue, no churn or renewal of sales accounts |
| `finance.cac_payback_months` | months | CAC / (sum of acquiring contract amount / `term_months` over the cohort / cohort size) | proxy (`assumed`) | Straight-line contract value instead of monthly gross margin; marketing-only CAC |
| `finance.ltv_cac_ratio` | ratio | LTV / CAC of the same cohort and currency | proxy (`assumed`) | Inherits both proxies |
| `hr.revenue_per_employee` | minor units per employee | revenue of the window / time-weighted mean headcount | proxy with bookings or without a shared owner; `derived` with recognized revenue whose `order_to_cash` job shares the admitted organization of the workforce job (#964); `not_calculable` when ownership is supplied and not shared | No canonical run composes `order_to_cash` with `workforce_recruiting`, so main ships the check but no run that passes it |
| `hr.revenue_per_fte` (SOSE variant, not a catalog metric) | minor units per FTE | revenue / time-weighted mean FTE | as revenue per employee, and `not_calculable` unless every employee of the window has FTE terms for all its employed time | FTE terms exist only when the workforce run configures `contract_terms` (#960, opt-in); the shared owner, as for revenue per employee |

Every definition in `catalog.py` states its unit, period, eligible population, cohort,
attribution, formula and assumptions; the tests check that none is empty.

### Attribution and windows

CAC is **blended and period-matched**: the window's whole acquisition cost is spread
over the window's cohort. There is no lead-level attribution, because a
`sales_pipeline` lead carries no `marketing_funnel` lead id (the funnel's `BRIDGES`).
The lag between a campaign and the deal it sourced is therefore not modelled; a
cohort-matched CAC needs that bridge. Cost items must be for exactly the metric window;
an item for another period, an item supplied twice (same `cost_id`), costs in more
than one currency, or one category from two source domains (for example funnel spend
and posted marketing expense, which may be the same spend) make CAC `not_calculable`.
The CAC `coverage` counts `marketing_cost_items` and `sales_cost_items`.

### Posted acquisition cost (#961)

Sales cost is durable once it is posted: entries recorded by a `DurablePostingLedger`
are replayed after a restart, and `posted_acquisition_costs` reads the replayed
ledger. `AcquisitionAccounts(chart_id, chart_major, accounts)` maps expense accounts
of one chart major to `sales` or `marketing`; a mapped account that is missing from
the chart or is not an expense account is refused. For the owner's period, each mapped
account with postings gives one cost item per component (`cost_id`
`accounting:<owner>:<component>:<period>:<account>`); its source is `accounting`,
`<owner>:<period>`, with the chart and accounts in its note. An account without
postings gives no item: a posted amount is always positive, so no posting means the
cost is missing, never 0. A period that Record to Report has not closed (pass the
states from `read_books` or `read_period_states`) may still receive postings, so its
costs are not observed through the period end and CAC is `not_calculable`. The metric
window is the calendar month of the period (`Window.month`). Postings on a mapped account of the owner's period
in another currency or value status, or a net credit after reversals, are returned as
unusable items (`amount_minor=None` with a reason), and CAC is `not_calculable`
naming them, never an under-reported value; a net zero after a reversal gives no item.

Owners are not compared across sources: the accounting owner of posted costs, the
`marketing_funnel` run and the `sales_pipeline` run are different identifiers, and
CAC does not bind them to one owner, so the caller asserts that the cost and customer
sources describe one business. Revenue per employee is different: it can bind its two
sources to one admitted organization (#964, see below). A source that records campaigns but none
live in the window yields a genuine 0 spend; a missing source yields no value.

LTV uses an observation horizon that starts at the window start and ends at or after
the window end (`horizon_end`, default the window end). Every cohort account stays in
the denominator, including accounts that signed nothing after their acquisition: no
survivorship. Payback and LTV/CAC are formed only from a CAC and an LTV of the same
cohort and currency; a CAC of 0 makes LTV/CAC `undefined`.

### Cohort-matched attribution through the lead bridge (#962)

A `sales_pipeline` case may name the `marketing_funnel` lead its sales lead was
created from: `SalesCase.marketing_lead = MarketingLeadLink(marketing_lead_id=, owner=,
provenance=)`. The sales lead then stores `marketing_lead = {lead_id, owner,
provenance}`: `owner` is the `marketing_funnel` run (job id) that holds the lead,
`provenance` how the link was made (for example the SQL handoff). An expansion case
has no lead and refuses a link. A lead without a link stores nothing, and no link is
ever inferred from an account, a time or a campaign.

`bridge.py` adapts the records: `lead_bridge(store, pipeline_id)` gives, per contract,
the sales lead of its opportunity and every recorded `LeadBridge` with its owner and
provenance; `marketing_leads(store, job_id)` gives the first-touch and converting
campaign of each marketing lead (either may be absent). Both sources are `observed`.
They read stored entities by type name only, so `unit_economics` gains no import of
`sose.examples` (ADR-0021 baseline); a test pins the names to the domains' vocabulary.

`attribution.attribute_cohorts(AttributionInputs(customers, bridge, marketing, costs,
touch="converting"), window)` splits the window's acquisition cohort by campaign:
acquiring contract -> opportunity -> sales lead -> bridge -> marketing lead ->
campaign of the chosen touch. Each campaign cohort reports:

- `finance.cac` = that campaign's cost items (`marketing_funnel:<campaign>`, from
  `marketing_costs`) / the cohort's bridged acquisitions;
- `finance.cac_payback_months` = that CAC / the cohort's mean straight-line monthly
  acquiring contract value;
- the cohort's accounts, and the owner and provenance of each link.

Two buckets are always reported, and get no CAC or payback (`not_calculable`), because
their cost is not attributable:

- `unbridged`: acquired accounts whose sales lead stores no marketing lead id;
- `unresolved`: acquired accounts whose link names a lead the marketing source does
  not hold, another owner than the marketing source, or a lead with no campaign for
  the chosen touch; and every account whose marketing lead id is linked from more
  than one sales lead (in any window). One marketing lead cannot source several
  customers, and none of the accounts is chosen as the real one; `coverage` counts
  them as `shared_marketing_lead`.

A campaign with acquisitions but no cost item has a `not_calculable` CAC, never a 0; a
campaign that spent but acquired nobody has an `undefined` CAC; a cost item supplied
twice, for another period or in another currency than the contracts makes the
campaign's CAC or payback `not_calculable`. Sales cost items are counted as
`unattributable_cost_items`: no sales cost is attributable to a campaign. A missing
customer, bridge or marketing source, or one not observed through the window end,
gives no cohorts at all (`status` `not_calculable`); a window in which no account was
acquired is `undefined`, as for the blended metrics, never a `derived` attribution of
nobody.

**The cohort is defined by acquisition, not by lead origin.** Leads carry no creation
time that the bridge reads, so a campaign cohort is the accounts acquired in the window
whose lead came from that campaign, and its CAC sets them against that campaign's
spend in the same window. A January win from a December lead is set against January
spend; the lag between spend and the deal it sourced is not matched. This is one
reason the per-campaign CAC stays a proxy.

**Derivability.** The report's `attribution` is `derived` when every account of the
cohort is bridged and resolved, `proxy` when some are unattributed (`reason` names how
many), and `not_derivable` without the sources or with an empty cohort. It describes
bridge coverage only: it can be `derived` while a cohort's CAC or payback is
`not_calculable` (for example when the campaign's cost item is missing) or
`undefined`; read each cohort's own results for its values. The CAC and payback of each campaign
cohort stay `proxy` metrics, as on main: the cost is marketing spend only (assumed
pacing), it is matched by acquisition window rather than by lead origin, and payback
uses contract value rather than margin. The bridge replaces the
blended, period-matched attribution, not the missing sales cost (#961) or margin
(#963). `measure_unit_economics` is unchanged and still reports the blended values.

### Revenue per employee

The denominator is the time-weighted mean headcount: each `workforce_employee`
counts for the share of the window between its hire and its exit. A leaver counts for
the time it was employed (no survivorship), a mid-window hire only from its hire, and
an absence does not end employment. Headcount and FTE are never mixed: the headcount
metric counts every employee as 1, and the FTE variant needs an FTE for every employee
employed in the window, covering all its employed time in the window (a missing FTE is
never taken as 1, and an uncovered day is never an FTE of 0). FTE terms are
effective-dated: each term holds from its `effective_from` until the next term or the
exit, and weighs the share of the window it was in force. The result's `coverage` adds
`fte_terms_in_window`; a `not_calculable` result names the employees without an FTE.

`workforce_recruiting` records contract terms only when its configuration sets
`contract_terms` (`weekly_hours`, `standard_weekly_hours` (default 40), `owner`,
`provenance` and optionally `weekly_hours_after_role_change`). The employee then
carries a `contract_terms` list: one term from the hire and, if set, one from the role
change. The option is off by default, so the canonical run's records are unchanged.
The revenue period must be
the window: with recognized revenue from the #740 report, the window is the calendar
month of the accounting period.

### One owner for revenue and workforce (#964)

A ratio of revenue to employees means something only when both belong to one
business. The owner SOSE can prove is the organization a composition admitted
(#496): every component job of an admitted `OrganizationDefinition` keeps an
immutable `OrganizationJobAttestation` (organization, definition fingerprint, config
epoch, component, owner, domain) in its checkpoint. `ownership.py` reads it:

- `organization_binding(store, job_id)` gives the job's `OrganizationBinding`, with the
  organization as owner and the attestation as provenance, or `None` for a job outside
  any composition. It reads `job_state`, a method of the persistence core, so no
  capability check is needed and no entity is read;
- `ownership(store, revenue_job_id=, workforce_job_id=)` gives the `OwnershipFacts` of
  both jobs. The revenue job is the owner of the revenue source: the posting owner of
  recognized revenue (`revenue_from_report`, source id `<owner>:<period>`; in a
  composition the `order_to_cash` job writes, and so posts, as its component owner),
  or the pipeline of bookings.

`measure_unit_economics(..., ownership=OwnershipFacts(...))` then requires, before any
value is formed:

- the sources read are the bound jobs (the revenue source owner is `revenue_job_id`,
  the workforce source is `workforce_job_id`);
- each job is bound, in the domain of its side: `order_to_cash` for recognized revenue,
  `sales_pipeline` for bookings, `workforce_recruiting` for the workforce;
- both are bound to the same organization, definition fingerprint and config epoch.

Any failure makes both metrics `not_calculable`, with the reason; a missing owner is
never assumed. When the owner is shared, the result's `reason` names it, its
`coverage` adds `owner_bound_sources` (2), and recognized revenue makes the metric
`derived` (bookings keep it a proxy). Without `ownership` no owner is established: the
value is still computed, labelled `proxy`, and the `reason` says that no composition
binds the two sides. `OwnershipFacts` count only when `ownership()` read them from a store: facts built by
hand, or copied with `dataclasses.replace`, are `not_calculable`. The revenue and
workforce facts are matched to the bound jobs by their `SourceRef` labels, which are not
authenticated; read them with the `sources.py` adapters from the same store.

The test fixture `tests/support/unit_economics_organization.py` admits `order_to_cash`
and `workforce_recruiting` in one organization through `build_attested_component_jobs`,
from shipped inputs only: `order_to_cash` declares its registered charts (#964), and
`workforce_recruiting` comes from `metric_domain_catalog` with its audited PC5 process
manifest (`workforce_recruiting/process_audit.py`). Both stay out of the #702-pinned
`builtin_catalog` and `builtin_process_manifests`, so an admission catalog adds them.

## Subscription lifecycle source (#963)

`measure_unit_economics(..., subscriptions=SubscriptionFacts(...), cost_of_revenue=(...))`
replaces the bookings proxies of LTV, payback and LTV/CAC with figures from observed
recurring margin. The source contract is fed by `sales_pipeline` when its opt-in
subscription lifecycle is configured (see *The sales_pipeline feed* below); a test or
an external adapter may also build the facts. `on_main` stays `proxy` for LTV, payback
and LTV/CAC, because no SOSE domain attributes cost of revenue to an account, and is
`proxy` for `finance.ltv_projected`, which is a projection by construction.

| Fact | Fields | Rules |
|---|---|---|
| `SubscriptionEvent` | `event_id`, `account_id`, `kind` (`start`, `renewal`, `expansion`, `contraction`, `churn`), `at`, `mrr_minor` (MRR after the event), `currency`, `owner_id`, `source` (`SourceRef`), `reason` | Owner, currency and provenance are required on every event. A churn leaves MRR 0 and only a churn does; an unknown price is `None` with a reason, never 0. `SubscriptionFacts` checks each account's timeline: a start only without an active subscription, every other kind only with one, an expansion raises and a contraction lowers MRR, one owner per source |
| `CostOfRevenue` | `cost_id`, `account_id` (`None`: a pool of the owner for the period), `window`, `basis` (`accrual` or `cash`), `currency`, `amount_minor`, `owner_id`, `source`, `reason` | A missing amount is `None` with a reason, never 0. `cost_of_revenue_from_report(report, owner_id=, period=, currency=)` reads cost of goods sold of the #740 report (`finance.revenue - finance.gross_profit`) as an accrual pool |

Revenue is **accrued** ratably: `mrr_minor` x time at that rate, in months of
`AVERAGE_MONTH` (365.2425 / 12 days). It is never cash, and cash-basis cost of revenue
is refused rather than netted against it.

| Metric | With a subscription source | Derivability |
|---|---|---|
| `finance.ltv` (observed) | (accrued recurring revenue - attributed cost of revenue) of the cohort in `[window start, horizon end)` / cohort size | `derived`; `proxy` when a period pool had to be allocated |
| `finance.ltv_projected` (SOSE variant, not a catalog metric) | observed LTV + sum(MRR at the horizon end x observed gross margin / observed monthly churn rate) / cohort size | always `proxy`, evidence `assumed`, also on main |
| `finance.cac_payback_months` | CAC / (mean acquiring MRR x observed gross margin of the horizon) | `derived` only with a `derived` CAC (marketing and sales cost) and unallocated cost |
| `finance.ltv_cac_ratio` | observed LTV / CAC of the same cohort and currency | `derived` only when both are |

Projected LTV is a separate metric and is never reported as `finance.ltv`; without
an observed churn it is `undefined`. The cohort is the CAC cohort, and every cohort
account must have a subscription (else the sources do not describe the same accounts:
`not_calculable`); churned accounts stay in the denominator. Cost of revenue is
attributed per account or per period: the distinct cost periods that touch the
horizon must tile it exactly (a period without a cost record is missing, not 0; a
recorded 0 is a genuine 0), a period may not be both per account and pooled, and a
pool is allocated by the cohort's share of the period's accrued recurring revenue of
all the source's accounts (assumed: all pooled cost serves subscriptions). Missing
MRR in the horizon, other owners, mixed currencies, duplicated cost ids and sources
not observed far enough are `not_calculable`: the customer and subscription sources
through the horizon end, each cost item through the end of its own period (a closed
accounting period is observed until its own end, #740). The `coverage` of each
result counts the cohort, subscription events, churns, accounts subscribed at the
horizon end, cost items and pooled cost items.

### The sales_pipeline feed

**Why `sales_pipeline`.** LTV and payback read the CAC cohort, so the subscriptions must
describe *the same accounts* that `sales_customers` acquires. `sales_pipeline` is where
a closed-won deal makes an account a customer, and its signed contracts already carry
an amount, a currency and a `term_months`, which price a subscription and set its term
without a new assumption. `subscription_saas` has subscriptions with plan changes and
cancellations, but no price, no renewal decision and no link to a sales account, so
its subscribers can never be the cohort; `product_usage` has retention but no revenue.

**What it records.** With `SalesPipelineConfig.subscriptions` set
(`SubscriptionLifecycle(owner=, provenance=, churn_probability=0.2,
contraction_probability=0.2, contraction_bp=2000)`), each tick records, after the
cases, the `sales_subscription_event` records that are due (sales-pipeline
specification section 4.8):

| Event | When | MRR after |
|---|---|---|
| `start` | a contract is signed while the account has no active subscription | contract amount / `term_months`, exact (persisted as an integer numerator and denominator; a full term accrues exactly the contract amount) |
| `expansion` | a contract is signed while it is active (co-termed) | + that contract's MRR |
| `renewal`, `contraction`, `churn` | the first tick at or after each term end; one counter-RNG draw (stream `sales_pipeline.subscription`, mechanism `term_decision`, keyed by account and decision ordinal) | unchanged; x (1 - `contraction_bp` / 10 000), exact; 0 |

Every event is immutable, names its account, owner (`SubscriptionLifecycle.owner`),
provenance and the contracts it comes from, and takes effect at its `created_at`. The
lifecycle is a pure function of the signed contracts, the logical time and the draws,
so a replayed or restarted tick records the same events, and a recorded event that
the lifecycle would now give differently is refused rather than rewritten. Workload
mode records no subscription. The probabilities are assumed model parameters.

**Exported (#1034).** The events leave SOSE as the generic canonical-export dataset
`entity.sales_subscription_event` (one row per event; the event's instant is
`created_at`; attribute columns declared `emit="when_observed"`, so a run without
`subscriptions` exports as before). The MRR after each event is the two integer
columns `mrr_minor_numerator` and `mrr_minor_denominator` (lowest terms, never a
float). A consumer reproduces `accrued_minor` exactly from the files alone: for each
account, order the rows by `sequence`; each row's MRR holds from its `created_at`
until the next row's (or the window end); accrued revenue in a window is the sum of
MRR x overlap in seconds, divided by 2 629 746 s (`AVERAGE_MONTH`), in rational
arithmetic. SOSE exports only these facts; LTV and payback stay downstream (ADR-0023).
`tests/unit/sose/sinks/test_canonical_export_subscription_events.py` checks it.

**Cost of revenue.** `sales_pipeline` records no cost of revenue and has no financial
report, so the feed never supplies one: without a cost source the margin metrics are
`not_calculable`, never zero-filled. `cost_of_revenue_by_month` reads cost of goods
sold of the subscription owner's #740 statements, one accrual pool per month: the
months must tile the horizon (so a horizon on month boundaries), and the pool is
allocated, which keeps LTV and payback `proxy`. Cost of revenue per account and period
(`CostOfRevenue(account_id=...)` from any source of the same owner) makes them
`derived`.

| Metric | Feed off (canonical) | Feed on, no cost | Feed on, report pool | Feed on, cost per account |
|---|---|---|---|---|
| `finance.ltv` | bookings proxy | `not_calculable` | `proxy` (allocated) | `derived` |
| `finance.cac_payback_months` | straight-line proxy | `not_calculable` | `proxy` | `derived` with a derived CAC |
| `finance.ltv_cac_ratio` | proxy | `not_calculable` | `proxy` | `derived` with a derived CAC |
| `finance.ltv_projected` | `not_calculable` | `not_calculable` | `proxy`, `assumed` | `proxy`, `assumed` |

Revenue is accrued from MRR; neither the feed nor the projector models billing or
cash, and cash-basis cost of revenue is refused.

## What remains blocked, and on what

- **Full CAC on main:** the adapter for posted sales cost exists (#961), but no SOSE
  domain records rep compensation or sales expense and the reference chart
  `sose.reference` 1.0 maps no expense account, so CAC stays a proxy on main until a
  domain posts sales cost under a chart that maps it.
- **Cohort-matched attribution on main:** the bridge and the projector exist (#962),
  but canonical `sales_pipeline` runs set no `marketing_lead`, so no canonical run is
  attributed; a composed run must create sales leads from `marketing_funnel` SQLs.
- **LTV and payback as `derived` on main:** the opt-in `sales_pipeline` subscription
  lifecycle (#963) records recurring revenue and churn of the acquisition cohort, but no
  SOSE domain attributes cost of revenue to an account. With the #740 report the cost
  is a period pool, allocated by revenue share, so LTV and payback stay `proxy` on main;
  payback also needs full CAC (#961).
- **Revenue per employee as `derived` on main:** the owner check exists (#964), but no
  canonical run composes `order_to_cash` with `workforce_recruiting`; a composition
  can admit both from shipped inputs, as the test fixture does.
- **Revenue per FTE:** the FTE source exists (#960, opt-in `contract_terms`); the
  metric is `derived` only with recognized revenue of a shared owner, as above.

## Verification

- `tests/unit/sose/unit_economics/`: hand-built facts where each plausible wrong
  formula (whole customer base, won opportunities as customers, a closed window,
  expansion as acquisition, leavers dropped, point headcount, FTE as headcount) gives a
  different value from the pinned correct one; missing, duplicated, misdated and
  mixed-currency costs; empty cohorts and zero denominators; real runs of the three
  domains in one store, checked against each domain's own metrics.
- `tests/unit/sose/unit_economics/test_unit_economics_lifetime.py`: synthetic
  subscription and cost-of-revenue sources where survivorship, a non-cohort account,
  ignored cost of revenue or projection into the observed value each give a different
  number; every missing, misattributed or mis-based source is `not_calculable`.
- `tests/unit/sose/unit_economics/test_unit_economics_ownership.py`: a composed
  organization whose `order_to_cash` and `workforce_recruiting` jobs share the owner
  (derived), a workforce of another organization, a job outside any composition, and
  every mismatch of organization, definition, epoch, domain or source
  (`not_calculable`); without ownership the same value is a proxy.
- `tests/unit/sose/unit_economics/test_unit_economics_subscription_feed.py`: a real
  `sales_pipeline` run with the feed on (every event kind in three months), against
  values computed from the pinned event table: `not_calculable` without cost,
  `derived` with cost per account, `proxy` with a report pool, cash basis refused,
  projected never observed, cost periods observed through their own end;
  `tests/unit/sose/examples/sales_pipeline/test_sales_subscriptions.py`: each lifecycle
  rule, the omitted default, replay, and the counter draws.
- `tests/integration/sose/unit_economics/test_unit_economics_durable.py`: the same
  results after restarts on SQLite and PostgreSQL, and reading writes nothing.
  Cohort attribution of a bridged run is the same after restarts on SQLite, and the
  canonical (unbridged) run records no bridge.
- `tests/unit/sose/unit_economics/test_unit_economics_attribution.py`: a bridged win,
  an unbridged win, a mixed cohort, an unresolved link, one marketing lead linked from
  several sales leads, an empty cohort, first-touch against converting touch, and a
  missing campaign cost that stays `not_calculable`;
  `tests/unit/sose/examples/sales_pipeline/test_sales_marketing_lead.py`: the link is
  omitted when unset and stored only on the linked lead.
