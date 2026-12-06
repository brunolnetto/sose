# Sales metric derivations from the Sales Pipeline domain

- **Issue:** #732 (plan: [metric-catalog-derivation.md](../../architecture/metric-catalog-derivation.md))
- **Code:** `src/sose/examples/sales_pipeline/metric_catalog.py` (declarations) and
  `metrics.py` (computation)
- **Checked by:** `tests/unit/sose/examples/sales_pipeline/test_sales_metrics.py` and
  `test_sales_specification.py`, which compares this table with the code.

Each metric is computed over a half-open window `[start, end)` of logical time. The
timestamp column says which recorded time places a fact in the window. Ratios and
means are exact fractions. A zero denominator is `undefined`, a missing input is
`input_missing`, and a metric with no supporting record is `not_derivable`; none of them
is reported as zero. Amounts in more than one currency are not summed.

**Derivability.** `derivable`: computed from recorded transitions and configured
attributes. `proxy`: a nearby quantity, named in the note. `input_dependent`: needs an
input the simulation does not produce. `not_derivable`: no SOSE record supports it.

**Evidence class.** `observed`: reads recorded facts only. `inferable`: combines other
metrics. `assumed`: rests on an assumed or supplied input. The weakest part decides.
All values of the canonical run rest on assumed, synthetic configuration: they test
the derivation, they are not empirical evidence.

The formulas are SOSE's derivation. The catalog's own definitions are bound to these
datasets by the export bridge (#753); a difference between them is resolved there.

| Metric | Derivability | Evidence | Unit | Formula | Timestamp |
|---|---|---|---|---|---|
| `sales.average_days_to_close_won` | derivable | observed | days | mean(won_at - opportunity.created_at) over opportunities won | win or lose transition |
| `sales.average_deal_size` | derivable | observed | minor_units | sum(contract_amount) / count(contracts) over contracts signed | sign transition |
| `sales.average_revenue_per_sales_rep` | proxy | observed | minor_units | bookings / count(sales_rep) | sign transition |
| `sales.bookings` | derivable | observed | minor_units | sum(contract_amount) over contracts signed | sign transition |
| `sales.discount_rate` | derivable | observed | ratio | 1 - sum(contract_amount) / sum(list_amount) over contracts signed | sign transition |
| `sales.expansion_revenue` | proxy | observed | minor_units | sum(contract_amount) over signed contracts of expansion opportunities | sign transition |
| `sales.forecast_accuracy` | not_derivable | none | ratio | needs a pipeline forecast recorded before the period closes | none |
| `sales.lead_to_opportunity_rate` | derivable | observed | ratio | converted / (converted + disqualified) over leads decided | convert or disqualify transition |
| `sales.lost_rate` | derivable | observed | ratio | lost / (won + lost) over opportunities closed | win or lose transition |
| `sales.new_logo_revenue` | proxy | observed | minor_units | sum(contract_amount) over signed contracts of new-business opportunities | sign transition |
| `sales.opportunities_created` | derivable | observed | count | count(opportunities) | opportunity created_at |
| `sales.opportunity_to_customer_rate` | derivable | observed | ratio | won / (won + lost) over new-business opportunities closed | win or lose transition |
| `sales.pipeline_coverage` | input_dependent | assumed | ratio | pipeline_value at the window start / sales_target | quota period equals the window |
| `sales.pipeline_value` | derivable | observed | minor_units | sum(amount as of t) over opportunities open at t | t = window end, records at or before t |
| `sales.quota_attainment` | input_dependent | assumed | ratio | bookings / sales_target | quota period equals the window |
| `sales.sales_cycle_length` | derivable | observed | days | mean(won_at - lead.created_at) over won new-business opportunities | win or lose transition |
| `sales.sales_target` | input_dependent | assumed | minor_units | sum(quota.amount) over quotas whose period equals the window | quota period equals the window |
| `sales.sales_velocity` | derivable | inferable | minor_units_per_day | open opportunities at the window start * average_deal_size * win_rate / average_days_to_close_won | win or lose transition |
| `sales.weighted_pipeline` | input_dependent | assumed | minor_units | sum(amount as of t * p(stage as of t)) over opportunities open at t | t = window end, records at or before t |
| `sales.win_rate` | derivable | observed | ratio | won / (won + lost) over opportunities closed | win or lose transition |

## Notes

- **Bookings, not revenue.** `new_logo_revenue`, `expansion_revenue` and
  `average_revenue_per_sales_rep` are proxies: they sum signed contract values at
  signing. Revenue recognition over the contract term is not modeled here (Record to
  Report, Subscription SaaS).
- **Quotas are input.** `sales_target`, `quota_attainment` and `pipeline_coverage` read
  the exogenous quotas whose period equals the window exactly (#710). Without one the
  result is `input_missing`. A quota is never an actual.
- **Stage probabilities are assumed.** `weighted_pipeline` needs a probability per open
  stage, supplied by the caller. No probability is part of the process, and a weighted
  pipeline is not a forecast of closed business.
- **Forecast accuracy** needs a forecast recorded before the period closes and compared
  with actuals in the same period and unit. That is #757, built on
  `history.open_pipeline`; until then the metric is not derivable.
- **Censoring.** `lead_to_opportunity_rate` counts leads decided in the window; leads
  still open are not in the denominator. Rates over the canonical run are properties of
  its configured cases, not population rates. Workload mode (specification, section 17)
  gives population rates of its sampled decisions, whose weights are assumed model
  parameters; these derivations are not computed over workload deals.
- **Cycle lengths.** `average_days_to_close_won` starts at the opportunity;
  `sales_cycle_length` starts at the lead.
