# Deriving a business metric catalog from SOSE data (meta_metrics)

- **Status:** Plan
- **Date:** 2026-11-26
- **Related:** ADR-0005 (canonical experiment data product), ADR-0012 (workload
  generation, PR #696), issues #697–#703

## Goal

`meta_metrics` is a business metric catalog with 210 metrics in 15 departments. It
holds entities, semantic attributes and dataset bindings, and it generates dbt
Semantic Layer (MetricFlow) definitions. This plan describes how SOSE can supply
the data to derive **every** metric in it. It states which metrics SOSE can produce,
what each one is missing, and in what order to close the gaps.

The analysis behind it ran all 28 SOSE catalog domains, inventoried their entity
types, states, attributes, events and resources, and compared them with each
metric's entity and formula.

## Two blockers that apply to every metric

1. **No volume and no variation.** Every domain reference runs one configured case,
   with paths chosen by configuration, so a rate over a population is 0 or 1. This
   is deliberate for exact ground truth and frozen evidence. ADR-0012 (accepted) specifies an
   opt-in, seeded workload mode to fix it.
2. **No monetary or cost model.** Only order-to-cash, cards, insurance,
   record-to-report and credit carry `amount`. No domain has prices, costs, COGS or
   stock value.

## Tiers

Each metric is placed in the first tier that makes it derivable.

1. **Workload.** An existing SOSE domain already has the entities, states and
   timestamps. It needs ADR-0012 workload mode (#697–#702), and its chart needs
   declared transition weights. Some charts exclude every event from sampling
   today, the ITSM `IncidentChart` for example. A metric marked as a proxy measures
   a nearby quantity. First-contact resolution was first planned as the proxy
   "resolved with no escalation and no reopen"; ITSM workload mode now records
   customer contacts (#709, TRD-0007 §14.3), so it is derived exactly instead.
2. **Workload + attributes.** As tier 1, plus modeled attributes on an existing
   domain: prices, costs, customer identity, survey scores, due dates, plan prices.
   These are per-case attribute distributions in the ADR-0012 `WorkloadSpec`.
3. **New domain.** No SOSE domain models the process. It needs a new domain
   (StateCharts, resources, workload) under the usual domain blueprint.
4. **Run metadata.** Derived from SOSE's own execution records (jobs, triggers,
   sinks), not from a business domain.
5. **Exogenous.** Requires data outside an operational simulation: forecasts,
   market totals, external targets. It can only be a configured input, and it is
   never presented as a simulation output.

## Coverage

| Department | Metrics | Workload | Workload+attributes | New domain | Run metadata | Exogenous |
|---|---|---|---|---|---|---|
| Customer | 16 |  | 16 |  |  |  |
| Data | 10 |  |  |  | 10 |  |
| Ecommerce | 15 | 3 | 8 | 4 |  |  |
| Engineering | 12 | 3 |  | 9 |  |  |
| Finance | 27 | 4 | 19 | 4 |  |  |
| Hr | 12 |  |  | 12 |  |  |
| Marketing | 18 |  |  | 17 |  | 1 |
| Operations | 12 | 8 | 3 |  |  | 1 |
| Product | 20 |  |  | 20 |  |  |
| Quality | 8 | 2 | 3 | 3 |  |  |
| Sales | 20 |  |  | 19 |  | 1 |
| Security | 8 |  |  | 8 |  |  |
| Strategy | 8 |  | 5 |  |  | 3 |
| Supply_Chain | 12 | 5 | 5 |  |  | 2 |
| Support | 12 | 9 | 3 |  |  |  |
| **Total** | **210** | **34** | **62** | **96** | **10** | **8** |

Today, the entities, states and timestamps needed already exist for tiers 1 and 4
only: 34 + 10 = 44 metrics, about 21%. Tier 2 (62) has the right domain but lacks
attributes. Even those 44 yield almost no statistically meaningful values until
workload mode exists. Once phases 0–2 are done, 96 metrics (46%) are derivable from
existing domains; with phase 4's run metadata, 106 (50%).

## Path to full derivation

### Phase 0 — Volume (ADR-0012): tier 1, 34 metrics

Deliver #697 (WorkloadSpec and arrivals), #698 (sampled transitions) and #699
(ground truth with tolerance). Then deliver #700 (ITSM, for Support and incident
metrics) and #701 (manufacturing, MRO and warehouse, for Operations, Quality and
Supply chain). #702 guards canonical runs.

### Phase 1 — Export bridge to the catalog's semantic model

A sink that materializes the canonical data product (ADR-0005) for one workload run
as relational datasets, one per SOSE entity type:

- the current entity attributes;
- per-state timestamps pivoted from the transition log, such as `opened_at`,
  `resolved_at`, `po_created_at`, `received_at`;
- resource reservations and release intents, giving occupancy intervals and
  utilization;
- job runs, for tier 4.

Each dataset is registered in the catalog's `dataset` table and bound through
`attribute_binding` to the catalog's semantic attributes. Examples:

| Catalog entity | SOSE source |
|---|---|
| Ticket | `itsm_incident` (`created_at` = opened, `first_response_at` = assigned, `resolved_at` = resolved) |
| Incident | `itsm_incident` |
| Operation | `manufacturing_operation`, MRO work order (`job_shop` is a canonical concurrency case, also registered in the catalog) |
| Production Unit | `production_order` |
| Purchase Order | `p2p.purchase_order` (`po_created_at`, `received_at` from receipt) |
| Order | `order_to_cash.sales_order`, `warehouse_fulfillment_order` |
| Invoice | `sales_order` at `invoiced`, `receivable` |
| Inventory Position | `warehouse_inventory_lot` |
| Subscription | `saas_subscription` |
| Pipeline Run | SOSE job runs |

The export's identities, provenance and column roles are defined in
[canonical-export-contract.md](canonical-export-contract.md) (#750). The meaning of
each column, its fidelity (exact, assumed, proxy, missing) and the assumptions about
registering `dataset` and `attribute_binding` are in
[dataset-bindings-manifest.md](dataset-bindings-manifest.md) (#753).

The catalog's existing dbt generator then produces the metrics unchanged. Output
semantics stay owned by SOSE (ADR-0005), and the catalog only binds to them.

### Phase 2 — Attributes: tier 2, 62 metrics

These are per-domain workload attribute distributions:
- unit prices and costs (O2C, P2P, warehouse, manufacturing);
- customer identity (ITSM, O2C);
- survey scores (ITSM, subscription);
- due dates or SLAs: supplier due dates (P2P) and per-operation due dates
  (manufacturing, MRO). Today their `due_at` is only the time the scheduler fires
  a command;
- defect counts and measured characteristics with spec limits (manufacturing);
- discounts and returns (O2C). Two domains need extending:

- `subscription_saas` needs plan prices and sampled cancellations and plan changes.
  This covers MRR, ARR, churn and retention.
- `record_to_report` needs cost and cash accounts. This covers margins, cash flow,
  burn and runway. The consolidation itself exists
  ([financial-consolidation.md](financial-consolidation.md), #740); it reports these
  metrics as not derivable until the chart maps cost, expense and payment sources.

### Phase 3 — New domains: tier 3, 96 metrics

Eight new domains, each with StateCharts, resources and workload. In descending
order of metric count:

1. product usage (20);
2. sales pipeline (19);
3. marketing funnel (17);
4. workforce and recruiting (12);
5. software delivery (9);
6. security operations (8);
7. storefront (4; `storefront`, #737);
8. audit/CAPA and complaints (3).

The four metrics that combine spend with a lifetime model (CAC, CAC payback, LTV,
LTV/CAC) are derived across the sales and marketing domains by the #741 projector
([unit-economics.md](unit-economics.md)). All four are proxies on main: sales cost,
recurring revenue, margin and a retention model of sales accounts are not modelled. Each new domain is a
separate design, and the roadmap's rule still applies: new semantics, not
duplicated generic entities.

### Phase 4 — Run metadata: tier 4, 10 metrics

Pipeline duration and success or failure come from SOSE job runs. Dataset quality
metrics (completeness, freshness, duplicates, nulls, validity, contracts,
incidents) can be computed on SOSE's persisted records and sinks. However, these
records are validated on write, so the values are close to constant by
construction. They prove the plumbing works; they say little about data quality.
ADR-0015 (accepted, #707) addresses this with seeded faults injected into a copy
of the canonical export and a fault ledger that gives each of these metrics an exact
expected value ([TRD-0009](../technical/requirements/trd-0009-export-fault-injection.md)).
`sose inject-faults` publishes that copy, its ledger and its measured counts beside a
fault-free control copy, under `sose_faults/`, never inside the canonical export.

### Exogenous: tier 5, 8 metrics

Forecast accuracy and bias, market share, share of wallet, brand search share and
KPI attainment compare against data SOSE does not simulate. They become derivable
only when that data is supplied as configured exogenous input. The catalog must
mark them as input-dependent.

The exogenous input contract
([`exogenous-input-contract.md`](exogenous-input-contract.md), ADR-0018, #710)
defines that input: typed, versioned series with unit, currency, calendar
period, dimensions and provenance, results labelled `input_dependent` with the
series version they read, and the `sose.exogenous_inputs` document that
accompanies the canonical export. It carries the input; it does not make SOSE
simulate a market, competitor, wallet or target.

Forecast accuracy and bias have a second route (#706): forecasts issued by a
simulated planning step under the forecast contract
([`forecast-contract.md`](forecast-contract.md), ADR-0016). They stay tier 5 until
an adapter (#755–#757) supplies a demand series, and they are simulated output,
never empirical evidence. `supply_chain.forecast_accuracy` and
`supply_chain.forecast_bias` have such an adapter: the opt-in demand forecast of
Warehouse Fulfillment workload mode
([`supply-chain-demand-forecast.md`](supply-chain-demand-forecast.md), #755). `sales.forecast_accuracy`
has a pipeline forecast instead (expected won amount of the open deals, not a demand
series): the opt-in forecast of Sales Pipeline workload mode
([`forecast.md`](../examples/sales-pipeline/forecast.md), #757), compared with a declared
naive baseline.

## Validation

- Every derived metric is tagged with its ADR-0012 ground-truth eligibility. Where
  a mechanistic expectation exists (offered load, branch frequency, arrival count),
  the dbt value is compared with it within tolerance.
- Invariants (conservation, precedence) are checked on the exported datasets.
- The export is reproducible: the same seed produces the same datasets and the same
  metric values.

## Metric-by-metric mapping

The Tier column uses the numbers defined above.

#### Customer

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `customer.churn_rate` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.churned_mrr` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.contraction_mrr` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.csat` | 2 | modeled survey/health attributes |
| `customer.customer_concentration` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.customer_effort_score` | 2 | modeled survey/health attributes |
| `customer.customer_expansion_rate` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.customer_health_score` | 2 | modeled survey/health attributes |
| `customer.expansion_mrr` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.gross_revenue_retention` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.logo_retention_rate` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.nps` | 2 | modeled survey/health attributes |
| `customer.reactivation_mrr` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.renewal_rate` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.revenue_churn_rate` | 2 | subscription_saas + prices, cancellations, plan changes |
| `customer.time_to_value` | 2 | subscription_saas + prices, cancellations, plan changes |

#### Data

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `data.completeness` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.data_contract_compliance` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.data_incident_rate` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.duplicate_rate` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.freshness` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.null_rate` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |
| `data.pipeline_duration` | 4 | SOSE job runs (SimulationJobState, completed triggers) |
| `data.pipeline_failure_rate` | 4 | SOSE job runs (SimulationJobState, completed triggers) |
| `data.pipeline_success_rate` | 4 | SOSE job runs (SimulationJobState, completed triggers) |
| `data.validity_rate` | 4 | SOSE persisted records and sinks (near-constant by construction: validated records) |

#### Ecommerce

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `ecommerce.average_order_value` | 1 | order_to_cash sales orders; `storefront` (#737): GMV / orders placed |
| `ecommerce.cart_abandonment_rate` | 3 | `storefront` (#737): carts abandoned / carts resolved |
| `ecommerce.cart_add_rate` | 3 | `storefront` (#737): sessions with an add / sessions ended; mechanistic ground truth in workload mode |
| `ecommerce.checkout_completion_rate` | 3 | `storefront` (#737): completed / ended checkout attempts |
| `ecommerce.conversion_rate` | 3 | `storefront` (#737): sessions that placed an order / sessions ended |
| `ecommerce.customer_lifetime_orders` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; `storefront` (#1021): derivable downstream from the export with the opt-in customer accounts (order `account_id`), computed outside SOSE (ADR-0023) |
| `ecommerce.discount_rate` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; not derivable in `storefront` (#737): no promotion model |
| `ecommerce.gross_merchandise_value` | 1 | order_to_cash sales orders; `storefront` (#737): value of orders placed |
| `ecommerce.items_per_order` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; `storefront` (#737): units / orders placed |
| `ecommerce.net_merchandise_value` | 2 | order_to_cash + discounts and returns; `storefront` (#737): proxy, GMV net of cancellations and returns (no discounts) |
| `ecommerce.orders` | 1 | order_to_cash sales orders; `storefront` (#737): orders placed |
| `ecommerce.purchasers` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; `storefront` (#1021): derivable downstream from the export with the opt-in customer accounts (order `account_id`), computed outside SOSE (ADR-0023) |
| `ecommerce.refund_rate` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; not derivable in `storefront` (#737): refunds belong to cards_payments |
| `ecommerce.repeat_purchase_rate` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; `storefront` (#1021): derivable downstream from the export with the opt-in customer accounts (order `account_id`), computed outside SOSE (ADR-0023) |
| `ecommerce.return_rate` | 2 | order_to_cash + customer id, items, discounts, refunds, returns; `storefront` (#737): return requests / delivered orders with a closed return window |

#### Engineering

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `engineering.change_fail_rate` | 3 | `software_delivery` (#735), derived from persisted events; mechanistic ground truth in workload mode |
| `engineering.change_lead_time` | 3 | `software_delivery` (#735), derived from persisted events |
| `engineering.change_volume` | 3 | `software_delivery` (#735), derived from persisted events |
| `engineering.deployment_frequency` | 3 | `software_delivery` (#735), derived from persisted events |
| `engineering.deployment_rework_rate` | 3 | `software_delivery` (#735), derived from persisted events |
| `engineering.error_rate` | 3 | not derivable in `software_delivery` (#735): no request traffic is simulated |
| `engineering.failed_deployment_recovery_time` | 3 | `software_delivery` (#735), derived from persisted events |
| `engineering.incident_count` | 1 | itsm incidents |
| `engineering.incident_rate` | 1 | itsm incidents |
| `engineering.mean_time_to_recover` | 1 | itsm incidents |
| `engineering.release_success_rate` | 3 | `software_delivery` (#735), derived from persisted events; mechanistic ground truth in workload mode |
| `engineering.service_availability` | 3 | `software_delivery` (#735), proxy: only deployment-caused outages, impact from detection |

The software-delivery domain exists (#735, [specification](../examples/software-delivery/specification.md)).
Seven metrics are derived with a formula, timestamps and an evidence class; service
availability is a labelled proxy; error rate stays not derivable because no request
traffic is simulated. Change failure rate and release success rate have mechanistic
ground truth in workload mode. Incident count, incident rate and mean time to recover
stay with `itsm`.

#### Finance

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `finance.active_paying_accounts` | 2 | subscription_saas + plan prices (MRR) |
| `finance.active_paying_customers` | 2 | subscription_saas + plan prices (MRR) |
| `finance.arpa` | 2 | subscription_saas + plan prices (MRR) |
| `finance.arpu` | 2 | subscription_saas + plan prices (MRR) |
| `finance.arr` | 2 | subscription_saas + plan prices (MRR) |
| `finance.burn_rate` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.cac` | 3 | proxy (#741, [unit-economics.md](unit-economics.md)): marketing_funnel spend / accounts acquired in sales_pipeline; no domain records sales cost (derived with posted sales cost, #961) |
| `finance.cac_payback_months` | 3 | proxy (#741): CAC / straight-line contract value per acquired customer; no gross margin |
| `finance.cash_balance` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.ebitda` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.ebitda_margin` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.free_cash_flow` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.gross_margin` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.gross_profit` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.gross_revenue` | 1 | order_to_cash invoiced amounts |
| `finance.ltv` | 3 | proxy (#741): booked value per acquired customer to a horizon; no retention model or margin |
| `finance.ltv_cac_ratio` | 3 | proxy (#741): LTV proxy / CAC proxy of the same cohort |
| `finance.mrr` | 2 | subscription_saas + plan prices (MRR) |
| `finance.mrr_growth_rate` | 2 | subscription_saas + plan prices (MRR) |
| `finance.net_margin` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.net_revenue` | 1 | order_to_cash invoiced amounts |
| `finance.net_revenue_retention` | 2 | subscription_saas + plan prices (MRR) |
| `finance.operating_cash_flow` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.operating_margin` | 2 | record_to_report ledger + cost and cash accounts |
| `finance.revenue` | 1 | order_to_cash invoiced amounts |
| `finance.revenue_growth_rate` | 1 | order_to_cash invoiced amounts |
| `finance.runway` | 2 | record_to_report ledger + cost and cash accounts |

#### Hr

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `hr.absenteeism_rate` | 3 | `workforce_recruiting` (#734): proxy, unplanned absence time / employed time (no work schedule) |
| `hr.cost_per_hire` | 3 | `workforce_recruiting` (#734): not derivable, no recruiting cost model |
| `hr.employee_engagement_score` | 3 | `workforce_recruiting` (#734) experience events: synthetic, assumed engagement survey (#748, `workforce_recruiting.engagement`); not an observed metric |
| `hr.headcount` | 3 | `workforce_recruiting` (#734): employee hire `created_at` to `separate` |
| `hr.headcount_growth_rate` | 3 | `workforce_recruiting` (#734): headcount at window start and end |
| `hr.involuntary_turnover_rate` | 3 | `workforce_recruiting` (#734): involuntary `workforce_separation` exits / mean headcount |
| `hr.offer_acceptance_rate` | 3 | `workforce_recruiting` (#734): `workforce_offer` accept / resolved; workload `offer_response` decision |
| `hr.retention_rate` | 3 | `workforce_recruiting` (#734): employed at window start and end |
| `hr.revenue_per_employee` | 3 | `workforce_recruiting` (#734) time-weighted headcount with #741 revenue: derived from #740 recognized revenue when a composition binds it and the workforce to one owner (#964), proxy with bookings or without that owner; headcount basis (revenue per FTE from opt-in contract terms, #960) |
| `hr.time_to_fill` | 3 | `workforce_recruiting` (#734): requisition `created_at` to `fill` |
| `hr.time_to_hire` | 3 | `workforce_recruiting` (#734): application `created_at` to `hire` |
| `hr.voluntary_turnover_rate` | 3 | `workforce_recruiting` (#734): voluntary `workforce_separation` exits / mean headcount |

#### Marketing

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `marketing.brand_search_share` | 5 | exogenous search-market data |
| `marketing.campaign_roi` | 3 | not derivable in `marketing_funnel` (#733): no revenue or customer; needs the SQL-to-sales_pipeline bridge (#732) |
| `marketing.cost_per_lead` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.cost_per_mql` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.cost_per_sql` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.customer_acquisition_growth` | 3 | not derivable in `marketing_funnel` (#733): no revenue or customer; needs the SQL-to-sales_pipeline bridge (#732) |
| `marketing.email_click_rate` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.email_open_rate` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.leads_generated` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.marketing_influenced_revenue` | 3 | not derivable in `marketing_funnel` (#733): no revenue or customer; needs the SQL-to-sales_pipeline bridge (#732) |
| `marketing.marketing_sourced_revenue` | 3 | not derivable in `marketing_funnel` (#733): no revenue or customer; needs the SQL-to-sales_pipeline bridge (#732) |
| `marketing.mql_to_sql_rate` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.mql_volume` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.paid_media_roas` | 3 | not derivable in `marketing_funnel` (#733): no revenue or customer; needs the SQL-to-sales_pipeline bridge (#732) |
| `marketing.sql_volume` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.unsubscribe_rate` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.website_conversion_rate` | 3 | `marketing_funnel` (#733), derived from persisted events |
| `marketing.website_sessions` | 3 | `marketing_funnel` (#733), derived from persisted events |

The marketing-funnel domain exists (#733, [specification](../examples/marketing-funnel/specification.md)).
Twelve metrics are derived, with a formula, timestamps, an evidence class and, for five
rates, mechanistic ground truth in workload mode; the cost metrics rest on an assumed exact
budget pacing. The five revenue and customer metrics stay not derivable until an SQL is bridged
to sales_pipeline bookings, and brand search share is exogenous. The domain also records the
visitors and signups behind `product.signup_conversion_rate`; its specification (section 15)
states the bridge that would make that product metric derivable.

#### Operations

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `operations.capacity_utilization` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.cost_per_unit` | 2 | manufacturing + operating cost |
| `operations.cycle_time` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.defect_rate` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.downtime_rate` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.first_pass_yield` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.forecast_accuracy` | 5 | exogenous forecast input |
| `operations.on_time_rate` | 2 | manufacturing/mro + per-operation due date or SLA |
| `operations.productivity` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.rework_rate` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |
| `operations.sla_attainment` | 2 | manufacturing/mro + per-operation due date or SLA |
| `operations.throughput` | 1 | manufacturing/mro operations and resources (job_shop canonical case) |

#### Product

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `product.activation_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.avg_session_duration` | 3 | `product_usage` (#731), derived from persisted events |
| `product.dau` | 3 | `product_usage` (#731), derived from persisted events |
| `product.dau_mau_ratio` | 3 | `product_usage` (#731), derived from persisted events |
| `product.feature_adoption_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.feature_usage_frequency` | 3 | `product_usage` (#731), derived from persisted events |
| `product.free_to_paid_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.mau` | 3 | `product_usage` (#731), derived from persisted events |
| `product.north_star_value` | 3 | `product_usage` (#731): proxy, key-feature uses in the last 7 days; the true north star is business-specific |
| `product.onboarding_completion_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.product_revenue_per_user` | 3 | not derivable in `product_usage` (#731): no price or invoice; needs subscription_saas (#739) |
| `product.retention_d1` | 3 | `product_usage` (#731), derived from persisted events |
| `product.retention_d30` | 3 | `product_usage` (#731), derived from persisted events |
| `product.retention_d7` | 3 | `product_usage` (#731), derived from persisted events |
| `product.session_frequency` | 3 | `product_usage` (#731), derived from persisted events |
| `product.signup_conversion_rate` | 3 | not derivable in `product_usage` (#731): no visitor or landing event; needs #733 |
| `product.time_to_activation` | 3 | `product_usage` (#731), derived from persisted events |
| `product.trial_to_paid_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.user_growth_rate` | 3 | `product_usage` (#731), derived from persisted events |
| `product.wau` | 3 | `product_usage` (#731), derived from persisted events |

#### Quality

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `quality.audit_nonconformity_rate` | 3 | `audit_capa_complaints` (#738), derived from persisted events |
| `quality.corrective_action_on_time_rate` | 3 | `audit_capa_complaints` (#738), derived from persisted events |
| `quality.cost_of_poor_quality` | 2 | manufacturing + failure/rework costs |
| `quality.customer_complaint_rate` | 3 | `audit_capa_complaints` (#738), complaints from persisted events over an exogenous delivery volume (input-dependent) |
| `quality.defect_density` | 2 | manufacturing + defect counts per unit |
| `quality.first_time_quality_rate` | 1 | manufacturing inspection/quality_hold/rework, yield |
| `quality.process_capability_index` | 2 | manufacturing + measured characteristic with spec limits |
| `quality.scrap_rate` | 1 | manufacturing inspection/quality_hold/rework, yield |

The audit/CAPA and complaints domain exists (#738,
[specification](../examples/audit-capa-complaints/specification.md),
[derivations](../examples/audit-capa-complaints/metrics.md)). The nonconformity rate and
the CAPA on-time rate are derived with a formula, a timestamp and an evidence class. The
complaint rate counts complaints received from recorded events, but its denominator is a
delivery volume the domain does not simulate: it is input-dependent and reports
`input_missing` without that input. In workload mode the on-time rate and the complaint
rate have exact mechanistic expectations, and the verdict, action and effectiveness
decision shares are eligible ground truth; audits are not workload cases, so the
nonconformity rate has no workload population.

#### Sales

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `sales.average_days_to_close_won` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.average_deal_size` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.average_revenue_per_sales_rep` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.bookings` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.discount_rate` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.expansion_revenue` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.forecast_accuracy` | 5 | exogenous forecast input |
| `sales.lead_to_opportunity_rate` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.lost_rate` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.new_logo_revenue` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.opportunities_created` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.opportunity_to_customer_rate` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.pipeline_coverage` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.pipeline_value` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.quota_attainment` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.sales_cycle_length` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.sales_target` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.sales_velocity` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.weighted_pipeline` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |
| `sales.win_rate` | 3 | new sales-pipeline domain (lead, opportunity, contract, quota) |

The sales-pipeline domain exists (#732, [specification](../examples/sales-pipeline/specification.md)).
[Its derivation table](../examples/sales-pipeline/metrics.md) gives each metric above a
formula, a timestamp, an evidence class and a derivability. Thirteen are derivable, three
are proxies (bookings, not revenue), and four need an input the simulation does not produce
(quotas or stage probabilities). Forecast accuracy is one of the thirteen only in workload
mode, from the pipeline forecast of #757
([forecast.md](../examples/sales-pipeline/forecast.md)); elsewhere it is undefined.

#### Security

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `security.critical_vulnerability_count` | 3 | `security_operations` (#736), derived from persisted events |
| `security.mean_time_to_contain` | 3 | `security_operations` (#736), derived from persisted events |
| `security.mean_time_to_detect` | 3 | `security_operations` (#736), derived from persisted events; onset is the simulated true onset (ground truth) |
| `security.mean_time_to_remediate` | 3 | `security_operations` (#736), derived from persisted events (vulnerabilities) |
| `security.phishing_failure_rate` | 3 | not derivable in `security_operations` (#736): no workforce or phishing simulation; needs #734 |
| `security.security_control_compliance` | 3 | `security_operations` (#736), derived from persisted events |
| `security.security_incident_count` | 3 | `security_operations` (#736), derived from persisted events |
| `security.vulnerability_remediation_sla_rate` | 3 | `security_operations` (#736), derived from persisted events |

The security-operations domain exists (#736, [specification](../examples/security-operations/specification.md)).
Seven metrics are derived with a formula, a timestamp and an evidence class; the time to
detect reads the simulated true onset, kept apart from the detection that observes it. In
workload mode the mean time to contain has a mechanistic lower bound, and the alerting,
hunt and triage decision shares are eligible ground truth. The phishing failure rate stays
not derivable until a workforce population with phishing simulations exists (#734).

#### Strategy

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `strategy.customer_count` | 2 | order_to_cash/subscription_saas customers |
| `strategy.customer_growth_rate` | 2 | order_to_cash/subscription_saas customers |
| `strategy.market_share` | 5 | exogenous market data |
| `strategy.new_customer_count` | 2 | order_to_cash/subscription_saas customers |
| `strategy.profitability_per_customer` | 2 | order_to_cash/subscription_saas customers |
| `strategy.revenue_per_customer` | 2 | order_to_cash/subscription_saas customers |
| `strategy.share_of_wallet` | 5 | exogenous market data |
| `strategy.strategic_kpi_attainment` | 5 | exogenous KPI targets |

#### Supply_Chain

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `supply_chain.days_inventory_outstanding` | 2 | warehouse + unit cost / COGS |
| `supply_chain.fill_rate` | 1 | warehouse_fulfillment/order_to_cash orders |
| `supply_chain.forecast_accuracy` | 5 | exogenous forecast input |
| `supply_chain.forecast_bias` | 5 | exogenous forecast input |
| `supply_chain.inventory_turnover` | 2 | warehouse + unit cost / COGS |
| `supply_chain.inventory_units` | 1 | warehouse inventory lots |
| `supply_chain.inventory_value` | 2 | warehouse + unit cost / COGS |
| `supply_chain.order_fulfillment_cycle_time` | 1 | warehouse_fulfillment/order_to_cash orders |
| `supply_chain.procurement_savings` | 2 | p2p + baseline and actual prices |
| `supply_chain.purchase_order_cycle_time` | 1 | p2p purchase orders and receipts |
| `supply_chain.stockout_rate` | 1 | p2p material demand backordered state |
| `supply_chain.supplier_on_time_rate` | 2 | p2p + supplier due dates |

#### Support

| Metric | Tier | SOSE source or gap |
|---|---|---|
| `support.agent_utilization` | 1 | itsm incidents, transitions, agent resources |
| `support.backlog` | 1 | itsm incidents, transitions, agent resources |
| `support.cost_per_ticket` | 2 | itsm + support cost per agent-hour |
| `support.csat` | 2 | itsm + modeled survey score |
| `support.escalation_rate` | 1 | itsm incidents, transitions, agent resources |
| `support.first_contact_resolution_rate` | 1 | itsm workload contacts, opted in by the `customer` attribute: exact from recorded contacts (TRD-0007 §14.3, #709); no proxy |
| `support.first_response_time` | 1 | itsm incidents, transitions, agent resources |
| `support.resolution_time` | 1 | itsm incidents, transitions, agent resources |
| `support.sla_breach_rate` | 1 | itsm incidents, transitions, agent resources |
| `support.ticket_reopen_rate` | 1 | itsm incidents, transitions, agent resources |
| `support.ticket_volume` | 1 | itsm incidents, transitions, agent resources |
| `support.tickets_per_customer` | 2 | itsm + per-case customer id |
