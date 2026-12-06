# Financial consolidation: P&L, margins, EBITDA, cash flow, burn and runway (#740)

- **Status:** Implemented (provisional API under ADR-0011, like the rest of `sose.accounting`)
- **Date:** 2026-12-06
- **Related:** ADR-0017 (chart of accounts and posting contract), #739 (postings),
  #705 (umbrella), #704 / [metric-catalog-derivation.md](metric-catalog-derivation.md),
  #496 (organization composition), #741 (unit economics)
- **Code:** `src/sose/accounting/statements.py`, `consolidate.py`,
  `financial_metrics.py`, `financial_report.py`

## Decision record impact

No new ADR. This is the consumer that ADR-0017 names for #740: it reads the posting
contract and changes none of it. The chart, the reference chart `sose.reference` 1.0
and its pinned fingerprint are unchanged; no chart entry is added (see
[Gaps](#gaps-and-why-no-chart-entry-was-added)). Canonical runs and frozen evidence are
unchanged: nothing here is called by a domain or a composition.

## What it does

`financial_report(ledger, effects, mapping, period_states, opening_cash)` is a
read-only projection:

1. **Classify** the chart with a `StatementMapping` (below).
2. **Consolidate** the ledger's entries into one statement per component unit
   (owner, component, period, currency, value status) and one per owner unit
   (owner, period, currency, value status).
3. **Validate** every unit (period, balance, reconciliation, cash, duplicates).
4. **Classify each metric** as computable, input-dependent or not derivable.
5. **Evaluate** every metric on every statement, and publish a value only when all
   of the above allow it.

For a durable store, pass `DurablePostingLedger.replay()` as the ledger and
`read_period_states(persistence, periods)` as the period states. Both only read.

### Units: never adding across currencies, periods or value status

A statement is one `StatementKey`. Amounts are only added within a key, as ADR-0017
section 6 requires for balances. An `assumed` amount is never added to an `observed`
one. Burn and runway use one monthly period as their window: a trailing window would
add across periods, so it is not offered.

### Owner consolidation and provenance

The owner statement is the sum of its component statements, each counted once. It
keeps the list of components and every `entry_id` it read, and each `MetricValue`
carries them. The ledger is keyed by `entry_id`, so one entry cannot be read twice.
One source fact (owner, domain, entity type, entity id, event, source event id)
posted by two components of the same owner is a `duplicate_source` issue on the
owner statement, which then publishes nothing (ADR-0017 section 8: one authoritative
domain per monetary fact). The component statements stay as they are.

## Statement mapping

The chart has account types and a `cash` flag, but no statement lines and no cash-flow
activities. A `StatementMapping` adds that classification for one chart major. It does
not add an account, a rule or an amount, and `check(chart)` refuses it unless:

- every revenue and expense account of the chart feeds exactly one line, of an
  allowed type: `revenue` (revenue accounts), `cost_of_goods_sold`,
  `operating_expense` (other than D&A), `depreciation_amortization`, `income_tax`
  (expense accounts), and `interest` (revenue or expense accounts, kept net);
- every rule that moves cash (exactly one side is a cash account) has an activity
  (`operating`, `capital_expenditure`, `investing_other`, `financing`) or is listed
  as unclassified with the reason;
- it names no rule that moves no cash and no account outside the chart.

A chart minor that adds an account or a cash rule therefore needs a new mapping
version. A rule between two cash accounts moves no cash in total and is not listed.

`REFERENCE_STATEMENT_MAPPING` (`sose.reference-statements` 1.0) classifies
`sose.reference` 1.x:

| Chart item | Classification | Justification |
|---|---|---|
| `sales_revenue` | `revenue` | The only revenue account; credited by `o2c.sales_order.invoice`. |
| `o2c.receivable.collect` | `operating`, inflow | Cash collected from customers for invoiced sales (IAS 7.14(a)). |
| `credit_loans.loan.disburse` | unclassified | Loan principal is operating for a lender and investing otherwise. The chart and the domain record neither. |
| `credit_loans.loan_payment.post` | unclassified | Same reason. |

### Coverage

Coverage depends on the chart and mapping, never on the data. A line, or an
(activity, direction) cash bucket, is **covered** when at least one rule posts to it.
On a covered line, a validated period without postings is a real zero. An uncovered
line is unknown: it is absent from the statement, and every metric that reads it is
not derivable. All figures cover only the sources the chart maps.

## Metrics

All amounts are integer minor units of the unit's currency. Ratios are exact
fractions. P&L lines are kept as income effects (credit - debit), so costs are
negative and the formulas below are sums of effects. **Period:** one monthly
accounting period `YYYY-MM`, as the source assigns it and Record to Report labels it.

| Metric | Formula | Basis | Reads | Input |
|---|---|---|---|---|
| `finance.revenue` | sum of revenue-line income effects | accrual | revenue | — |
| `finance.cash_received` | sum of debits to cash accounts | cash | cash | — |
| `finance.net_cash_movement` | cash received - cash paid, over the chart's cash accounts | cash | cash | — |
| `finance.gross_profit` | revenue - COGS | accrual | revenue, COGS | — |
| `finance.gross_margin` | gross profit / revenue | accrual | revenue, COGS | — |
| `finance.ebitda` | revenue - COGS - operating expenses excluding D&A | accrual | + opex | — |
| `finance.ebitda_margin` | EBITDA / revenue | accrual | as EBITDA | — |
| `finance.operating_income` | EBITDA - D&A | accrual | + D&A | — |
| `finance.operating_margin` | operating income / revenue | accrual | as operating income | — |
| `finance.net_income` | operating income + interest income - interest expense - income tax | accrual | + interest, tax | — |
| `finance.net_margin` | net income / revenue | accrual | as net income | — |
| `finance.operating_cash_flow` | operating inflows - operating outflows (direct method) | cash | operating in and out; every cash rule classified | — |
| `finance.free_cash_flow` | operating cash flow - capital expenditure outflows | cash | + capex out | — |
| `finance.burn_rate` | cash paid - cash received in the month (negative: cash generated) | cash | operating in and out covered | — |
| `finance.cash_balance` | opening cash + net cash movement of the month | cash | operating in and out covered | opening cash |
| `finance.runway` | closing cash / net burn of the same month, in months | cash | as cash balance | opening cash |

Revenue (accrual) and cash received (cash) are separate figures. Cash flow is read
from the cash accounts and the cash rules, never inferred from the P&L.

Burn, cash balance and runway need operating inflows **and outflows** to be covered:
without the outflows, cash would look better than it is, just as a margin without
costs would. Operating and free cash flow also need every cash rule classified,
because an unclassified cash rule could be operating.

### Derivability under `sose.reference` 1.0

| Derivability | Metrics | Missing |
|---|---|---|
| computable | revenue, cash received, net cash movement | — |
| not derivable | gross profit, gross margin | COGS |
| not derivable | EBITDA, EBITDA margin | COGS, operating expenses |
| not derivable | operating income, operating margin | + D&A |
| not derivable | net income, net margin | + interest, income tax |
| not derivable | operating cash flow, free cash flow | operating outflows (+ capex outflows); loan rules unclassified |
| not derivable | burn, cash balance, runway | operating outflows (cash balance and runway would also need the opening cash input) |

With a chart that covers every line and bucket, every metric is computable except
cash balance and runway, which are **input-dependent**. The unit tests check this
with a test-only chart (`tests/support/financial_books.py`).

## Validation before publication

Each issue names the figures it affects: one or more P&L lines, cash, or the whole
unit. A metric is withheld when an issue affects anything it reads.

| Check | Failure | Affects |
|---|---|---|
| Period | R2R has no state for the period (`period_unbound`), or it is not `closed` (`period_not_closed`; `open`, `close_ready` and `reopened` all wait) | whole unit |
| Balance | debits != credits in the unit (`unbalanced`) | whole unit |
| Reconciliation | an effect of the unit is `unposted`, `mismatched` or `unavailable`, or an entry has no source effect (`unreconciled`) | the lines and cash of that rule's accounts, in the effect's unit and in the unit of a mismatched posted entry (for example another period) |
| Cash | the cash buckets do not add up to the movement of the cash accounts (`cash_unreconciled`) | cash |
| Duplicates | one source fact posted by two components (`duplicate_source`) | whole owner unit |
| Cash continuity | the opening cash of the next month is given and differs from this month's closing cash (`cash_discontinuity`) | cash balance and runway of both months |

An `unmapped` effect does not block: it is counted on the statement
(`unmapped_effects`). The chart deliberately leaves some monetary facts unmapped
(ADR-0017 section 8), and uncovered lines are already not derivable.

### Value statuses

| Status | Meaning |
|---|---|
| `published` | the value, with the formula, components, entry ids and input source |
| `not_derivable` | the chart does not cover a line or bucket the formula reads |
| `withheld` | a validation issue affects a figure it reads |
| `missing_input` | the opening cash of the unit was not given (it is an owner-level input, so a component statement always reports this) |
| `undefined` | a margin on revenue <= 0, runway without positive burn, or runway on negative closing cash |

Every status other than `published` has a `None` value. A missing part is never
reported as zero.

The opening cash balance is an `OpeningCash` input per owner, period, currency and
value status, with its source. It is only combined with the statement of the same
unit, so an `assumed` opening is never added to observed cash movements.

## Gaps and why no chart entry was added

ADR-0017 allows a minor chart version to add accounts and rules, but each rule needs a
domain event whose amount the domain persists. The ADR's inventory still holds on this
branch: P2P, manufacturing, MRO and warehouses record quantities only; subscription
SaaS has no plan price; cards would double count the O2C collection; insurance has
no per-event delta; R2R journals carry no account or side. None of them gives a cost,
expense, D&A, interest, tax, capex or operating payment amount, so no entry was added,
and the metrics that need them stay not derivable. They become derivable as soon as a
chart minor maps such a source, together with a new mapping version.

| Missing coverage | Data a domain would have to persist |
|---|---|
| COGS | unit cost per shipped or invoiced order line (O2C, warehouse, manufacturing) |
| Operating expenses and operating payments | supplier invoice and payment amounts (P2P), payroll |
| D&A, capex | fixed-asset purchase amounts and a depreciation schedule |
| Interest | an interest/principal split of `loan_payment` (credit_loans) |
| Income tax | a tax amount on an accounting event |
| Loan cash activity | whether the lending component is the organization's operating business |

## Not in this change

The follow-up items from #739 PR 2 are not delivered here:

- **Source adapters** that build `SourceEffect`s from persisted O2C entities. O2C
  persists `amount` and `currency` but no accounting period, and it has no refund or
  adjustment event. A period must come from the composition's R2R binding, so the
  adapter belongs with the composition wiring.
- **Composition wiring**: `DurablePostingLedger.record_in` and `R2RPeriodGate` in the
  same unit of work as the domain transition (Trading Company).
- **PostgreSQL period race**: the R2R gate reads the period at READ COMMITTED and is
  not serialized against a concurrent close. Publication here only reads, and it
  requires the period to be `closed`, so a posting racing the close can still land in
  a period already reported. The fix (a shared advisory lock in the close path)
  belongs with the wiring.

## Verification

- `tests/unit/sose/accounting/test_accounting_statements.py`: mapping checks, coverage,
  the pinned derivability table for the reference chart, input-dependent cash balance
  and runway, and the mapping version a chart minor requires.
- `tests/unit/sose/accounting/test_accounting_financial_report.py`: every formula on a
  known case, owner = sum of components with provenance, revenue apart from cash,
  zero vs not derivable, units never added, period gating, unposted, unavailable,
  mismatched, orphan and unmapped effects, duplicates, opening cash and continuity,
  read-only and deterministic consolidation.
- `tests/unit/sose/accounting/test_accounting_financial_validation.py`: balance, cash
  bucket and rule checks on unvalidated entries, and R2R period states read from a
  closed R2R run.
- `tests/integration/sose/accounting/test_accounting_financial_durable.py`: the report
  after a restart equals the in-memory report on SQLite incremental and PostgreSQL,
  and an R2R period that is reopened is withheld.
