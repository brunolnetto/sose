# Audit, CAPA and Complaints metric derivations

The three `quality.*` metrics the
[derivation plan](../../architecture/metric-catalog-derivation.md) assigns to this
domain, as declared in `src/sose/examples/audit_capa_complaints/metric_catalog.py` and
computed by `metrics.py` over a half-open window `[start, end)`. An empty population is
`undefined`, never 0; a missing input is `input_missing`, never 0.

| Metric | Derivability | Evidence | Unit | Formula |
|---|---|---|---|---|
| `quality.audit_nonconformity_rate` | derivable | observed | ratio | nonconformities confirmed in audits reported, less those withdrawn before t / requirements audited by those audits |
| `quality.corrective_action_on_time_rate` | derivable | observed | ratio | CAPAs closed effective at or before due_at / CAPAs due, less those cancelled at or before their due date |
| `quality.customer_complaint_rate` | input_dependent | assumed | complaints_per_delivered_unit | complaints received, less those merged as duplicates before t / (delivered_units_per_day * window days) |

Timestamps (`t` is the window end):

- nonconformity rate: audits whose `report` transition is in the window; each of their
  findings counts if it was `confirm`-ed (graded `major` or `minor`) and not withdrawn
  before `t`. Observations are findings but not nonconformities;
- on-time rate: CAPAs whose `due_at` is in the window. A CAPA is closed by its
  `confirm_effective` transition; a submission or a failed check (`reopen`) is not
  closure, so a CAPA submitted before its due date but closed after it is late. A CAPA
  still open at its due date counts as missed; one cancelled at or before its due date
  (its finding withdrawn) leaves the population;
- complaint rate: complaints received in the window (a workload complaint at its
  `arrive` transition), less those merged as duplicates before `t`.

Evidence: the nonconformity and on-time rates read recorded, simulated facts
(`observed`). The complaint rate's numerator is observed, but its denominator is the
exogenous delivery volume `delivered_units_per_day`, an assumed input the domain does
not simulate, so the metric is `input_dependent` with evidence `assumed`. No metric is
a proxy. The delays, allowance, grades, verdicts and outcomes behind the values are
assumed parameters or seeded decisions; no value is empirical truth.

Workload mode ground truth: see the specification, section 12.
