# ADR-0017 — Versioned chart of accounts and idempotent multi-domain posting contract

- **Status:** Accepted
- **Date:** 2026-12-06
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none. This ADR and the typed models in `src/sose/accounting/`
  are the specification. The issue's PR plan (#739) puts the contract in PR 1 and
  durable materialization and Record to Report integration in PR 2.
- **Related issues:** #739 (this decision), #705 (umbrella), #740 (P&L, margins,
  EBITDA, cash flow), #741 (CAC, LTV, revenue per employee), #704 (metric catalog
  plan), #496 (organization composition), #749 (export bridge)
- **Supersedes:** none
- **Superseded by:** none

## Context

The metric catalog plan (`docs/architecture/metric-catalog-derivation.md`, #704)
places about 15 financial metrics (gross profit, EBITDA, operating cash flow, burn,
runway) in tier 2: they need "record_to_report ledger + cost and cash accounts".
These metrics add up money effects from several domains, so they need one
accounting contract first.

SOSE has no chart of accounts today. The domains record money as plain entity
attributes: a float `amount` (or `principal`) and a `currency` string. The
Record to Report (R2R) domain has `journal_entry`, `accounting_adjustment`,
`reconciliation_item`, `close_task` and `accounting_period` entities. Its journal
carries one amount, one currency and a period. It has no accounts and no
debit/credit lines. The Trading Company composition binds a settled O2C payment
to an R2R journal through boundary messages (ADR-0006).

Inventory of monetary effects that domains record today (verified in the
StateCharts and the attributes the simulations persist):

| Domain | Entity / event | Recorded amount | v1 mapping |
|---|---|---|---|
| `order_to_cash` | `sales_order` / `invoice` | order `amount`, `currency` | Dr accounts receivable, Cr sales revenue |
| `order_to_cash` | `receivable` / `collect` | receivable `amount`, `currency` | Dr cash, Cr accounts receivable |
| `credit_loans` | `loan` / `disburse` | loan `principal`, `currency` | Dr loans receivable, Cr cash |
| `credit_loans` | `loan_payment` / `post` | payment `amount`, `currency` | Dr cash, Cr loans receivable |
| `credit_loans` | `loan_installment` | `amount`, `paid_amount` | not mapped: a schedule and a running total, not a cash movement; mapping it would count `loan_payment` twice |
| `cards_payments` | `card_payment` / `settle`, `refund` | `amount`, `currency` | not mapped: in composition it settles the O2C receivable, so it would count the same cash twice |
| `insurance` | `insurance_payment` | `amount`, running `paid_amount` | not mapped: the domain records no per-event delta for partial payments |
| `record_to_report` | `journal_entry`, `accounting_adjustment` | `amount`, `currency`, period | not mapped: no account or side is recorded, and inventing one is forbidden |
| `p2p`, `manufacturing`, `mro`, warehouses | quantities only | no price or cost | not mapped (catalog phase 2) |
| `subscription_saas` | lifecycle only | no plan price | not mapped (catalog phase 2) |

The issue's guardrails apply: do not infer missing costs, prices, taxes, revenue or
cash; keep revenue recognition apart from cash receipt; never add amounts of
different currencies or periods; every posting points to its source event and
owner; do not build a second ledger that replaces R2R; assumed values are not
observed facts.

## Decision

Adopt the posting contract `sose.accounting-postings` v`1.0`, with typed models
and validation in `src/sose/accounting/`. Its mandatory parts are:

1. **Versioned chart.** A `ChartOfAccounts` has a `chart_id`, a `MAJOR.MINOR`
   `version`, a recognition basis, its currencies with their minor-unit
   exponent, its accounts and its posting rules. An account has a key, a
   four-digit code whose first digit follows its type (1 asset, 2 liability,
   3 equity, 4 revenue, 5 expense), a name, a type and a `cash` flag. Only an
   asset can be cash; the cash accounts are the scope of cash flow (#740).
   The chart's `fingerprint` is the SHA-256 of its canonical JSON.
2. **Evolution.** A minor version only adds accounts, currencies or rules.
   Changing or removing any of them is a new major (`check_compatible`). The
   reference chart v1 is pinned by its fingerprint in the tests.
3. **Source mapping.** A `PostingRule` maps one source event
   (`domain`, `entity_type`, `event`, exactly as the domain's StateChart names it)
   to one debit and one credit account. A chart has at most one rule per source
   event. A rule never reads or estimates an amount. A rule that credits revenue
   may not debit cash: revenue recognition and cash receipt are separate source
   effects. The v1 basis is `accrual` only. The reference chart
   `sose.reference` 1.0 maps exactly the four events in the inventory above. Every
   other event is unmapped, and posting it raises `UnmappedEffect`.
4. **Source effect.** A `SourceEffect` is the owner-qualified input: `owner_id`,
   `component_id`, `domain`, `entity_type`, `entity_id`, `event`,
   `source_event_id` (the deterministic identity of the causing command or event),
   logical `occurred_at` (timezone-aware, stored as UTC), `period` (`YYYY-MM`, the
   R2R period label, never inferred from wall-clock time), `currency` (ISO 4217
   code declared in the chart), `amount_minor` (a positive integer in minor units,
   or `None`) and `value_status` (`observed` or `assumed`). Amounts are integers.
   `to_minor_units` converts a persisted decimal exactly and refuses to round.
   An amount the source did not record is `None`. It is never zero or an estimate,
   and posting it raises `SourceUnavailable`.
5. **Entry, identity and balance.** `post(effect, chart)` gives one
   `PostingEntry`: the rule id, the full source effect as provenance, and numbered
   lines with account, side and amount. An entry has at least one debit and one
   credit, debits equal credits, and the total equals the source amount. The
   identities are `deterministic_id` values:
   - `effect_id` over owner, component, domain, entity type, entity id, event and
     source event id;
   - `entry_id` (the idempotency key) over the contract major, `chart_id`, chart
     major and `effect_id`;
   - each line's `posting_id` over `entry_id` and the line number.

   The amount, period, currency and time are content, not identity. The
   `content_hash` is the SHA-256 of the canonical entry without `chart_version`,
   so the same entry under a later minor is a duplicate.
6. **Idempotent recording.** A ledger is keyed by `entry_id`. Recording an
   identical entry again is a no-op (`DUPLICATE`). The same `entry_id` with a
   different `content_hash` is a `PostingConflict`, never an overwrite or a second
   entry. Every recorded entry must be exactly the chart's projection of its source,
   so a hand-built entry cannot bypass the mapping. Balances and the trial balance
   are kept per owner, component, period, currency and value status, and amounts
   are never added across these. The in-memory `PostingLedger` defines these
   semantics; a durable store must behave the same way.
7. **Reconciliation.** `reconcile(effects, ledger)` gives each source effect one
   status: `reconciled`, `unposted`, `mismatched`, `unavailable` or `unmapped`. It
   also lists entries that have no source effect (orphans). Per unit it reports
   the sum of mapped source amounts and the posted sum. The source sum is `None`
   when any amount in the unit is unavailable. The same effect reported twice with
   different content is an error.
8. **Authority.** Postings are a derived projection of domain facts. They are not
   a second operational state. R2R keeps the authority over its journal
   lifecycle, reconciliation and period close. Each source fact has one
   authoritative domain. In a composition where several domains describe the same
   money (for example O2C collection, card settlement and the R2R settlement
   journal), the composition enables the mapping of one of them only. It never
   maps all of them (ADR-0006: replace, do not mirror).
9. **Claim semantics.** Balance, identity, idempotency and reconciliation are
   INVARIANT claims (ADR-0003). An amount with `value_status: assumed` is not an
   observed fact. It is kept in its own balance unit and is never added to
   observed amounts.

## Decision drivers

- P&L and unit economics (#740, #741) need postings that are idempotent and can be
  traced to their owner and source.
- Replay and retry must not duplicate money (ADR-0006, ADR-0012).
- No invented amounts, classifications or currency conversions.
- Record to Report remains the accounting domain; consolidation is by composition.
- One shared contract, so that #740 and #741 do not each define their own.

## Consequences

### Positive

- Every posted amount traces to one domain event, owner and component.
- Retries and replays are safe: the identity is deterministic, and a content
  change is detected rather than silently applied.
- Gaps are visible: unmapped, unavailable and unposted effects are reported, never
  zeroed.
- Adding a source is a minor chart version with one new rule.

### Negative / trade-offs

- v1 maps only four events. Most catalog finance metrics stay not derivable until
  domains record prices, costs and plan prices (catalog phase 2).
- Integer minor units with a fixed exponent per currency: no FX and no
  sub-minor-unit precision.
- Two-line rules only. A split (principal and interest, tax) needs domain
  attributes and a new rule form.
- Posting a fact in a different period (a prior-period adjustment) is not modeled
  in v1. The source assigns the period.

### Constraints introduced

- No rule may read, infer or default an amount.
- No posting without an explicit period, currency and owner.
- Re-mapping a source event under the same chart major is a conflict. A changed
  classification needs a new major, and its postings get new identities.
- Composition adapters map each monetary fact from one authoritative domain only.

## Alternatives considered

### Add accounts and lines to the R2R `journal_entry`

It would make R2R the single store. It was not chosen because it changes R2R's
persisted entities and its canonical behavior (#702 byte identity). It would also
make R2R write effects owned by other domains. The contract can feed R2R later
(PR 2) without that.

### A general-purpose ledger with free-form entries

Flexible. Rejected because it would become a second authority without mapping
discipline (#739 and #705 guardrails).

### Floats or decimals with rounding

They match the domains' current attributes. Rejected because rounding changes
recorded facts and makes reconciliation inexact. Exact conversion to integer minor
units keeps the fact or fails.

### Identity from the amount and content

It would make every corrected amount a new entry. Rejected because the same fact
would be counted twice. Content changes must be visible as conflicts.

## Compatibility and migration

Additive. No domain, persisted record, export dataset or default changes. Canonical
reference runs are unchanged (#702 byte identity). `sose.accounting` is a
provisional API under ADR-0011 until `sose.api` re-exports it. Follow-up work:
durable materialization in Memory, SQLite and PostgreSQL, and replay after restart
(#739 PR 2). Domain adapters that build `SourceEffect`s from persisted entities and
events come with #740 and #741. Export of postings comes with #749.

## Verification

- `tests/unit/sose/accounting/test_accounting_chart.py`: chart schema, the pinned
  reference fingerprint, one rule per source event, the revenue-against-cash guard,
  every reference rule names an event of its domain's StateChart, and minor/major
  evolution.
- `tests/unit/sose/accounting/test_accounting_postings.py`: pinned deterministic
  identities, which fields are identity and which are content, the identity's use
  of the chart major only, balanced entries, rejection of malformed entries, no
  posting from a missing amount or an unmapped event, the currency and period
  schema, and exact conversion to minor units.
- `tests/unit/sose/accounting/test_accounting_ledger.py`: idempotent duplicates,
  rejected conflicts, replay of stored entries in any order, foreign and bypassing
  entries refused, balances and trial balance per unit, no adding across period,
  currency or value status, reconciliation statuses and totals, orphans, and a
  refund as a separate mapped event.

## References

- #739, #705, #704, #740, #741, #749, #496.
- ADR-0003 (claim kinds), ADR-0006 (boundary messages, replace do not mirror),
  ADR-0011 (provisional API), ADR-0012 (deterministic identity and seeds),
  ADR-0013 (idempotent publication by identity and content hash).

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
