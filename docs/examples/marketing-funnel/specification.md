# Marketing funnel — Reference specification

**Status: executable reference domain, admitted by `metric_domain_catalog()` (see [README](README.md)).**

Issue #733, a child of #711. The metric plan is #704 and
[`metric-catalog-derivation.md`](../../architecture/metric-catalog-derivation.md).
Workload mode follows ADR-0012 and #697–#699. The code is in
`src/sose/examples/marketing_funnel/`.

## 1. Purpose and scope

The domain models the top of a B2B/self-serve funnel: from the moment a
campaign brings a visitor to the website until the visitor either signs up for
the product, or, as a lead, is accepted or rejected by sales. It is the causal
source of the catalog's Marketing metrics: every count, rate and cost a metric
reads is a recorded transition or a configured attribute.

**Inside the slice**

- campaigns with a channel, a daily budget and a live period (launch, end, early stop);
- visitors and their website sessions, each attributed to the campaign that
  brought it or to direct traffic (provenance);
- conversions inside a session: a lead-form submission or a product signup;
- the lead: first-touch and converting campaign, nurture emails, an engagement
  score and a configured MQL definition;
- nurture emails: delivery or bounce, open, click and unsubscribe;
- the sales review of an MQL: accepted (SQL) or rejected.

**Outside the slice**

- Revenue, bookings and customers. They belong to `sales_pipeline` (#732) and
  finance; the SQL is the handoff. Revenue-based metrics are not derivable here
  (section 14).
- Storefront orders. A `storefront` workload run with the opt-in
  `campaign_contacts` (#1024) records the campaign contacts that led to each
  visit and links an order to the contacts that precede it. A contact names a
  campaign by the identity this domain exports for `marketing_campaign`
  (`campaign_key`, `channel`); nothing here changes, and the attribution weights
  are computed downstream (ADR-0023).
- What a product signup does next. It belongs to `product_usage` (#731); the
  signup conversion is the handoff (section 15).
- Ad auctions, impressions and the search market. Exposure is represented by
  the session a campaign brings, not by impressions; brand search share is
  exogenous (tier 5, #710).
- Finite resources. A website serves every session and an email platform sends
  every email; a budget is money paced over time, not a capacity any transition
  waits for. No resource is invented: the domain audits at PC2 (section 16).

## 2. Operational story

Campaigns are planned with a launch day and, optionally, an end day. At the
first planning boundary at or after its launch time a campaign goes **live**,
and from then on it spends its daily budget until it **ends**.

A visitor arrives. At the next planning boundary its first session starts,
brought by its source: a live campaign, or direct traffic. That session's
calendar day is the visitor's **first-session day**, its day 0. On later days
an anonymous visitor may come back for one session a day (direct traffic).

In a session the visitor may **convert**, in the middle of the session: by
submitting a lead form or by signing up for the product. A converted visitor
is **identified** at the next planning boundary and stops visiting. A signup
ends the funnel here. A lead-form conversion opens a **lead**, with the
campaign of the visitor's first session (first touch) and of the converting
session.

The lead is **nurturing**. On each configured nurture day it is sent one email
of the nurture campaign while the campaign is live and the lead has not
unsubscribed. The email is **delivered** or **bounces**; a delivered email may
be **opened**, then **clicked**, or the lead may **unsubscribe**. The lead's
score starts at `form_score` and grows by `open_score` for an opened email or
`click_score` for a clicked one. When it reaches `mql_threshold` within
`nurture_days`, the lead is **qualified** (MQL); otherwise it is **recycled**.
`sales_review_days` after the day it was qualified, sales reviews the MQL and
**accepts** it (SQL) or **rejects** it.

## 3. Domain entities

| Entity (type) | Responsibility | Does not own |
|---|---|---|
| Campaign (`marketing_campaign`) | key, channel, `daily_budget_minor`, `launch_at`, `end_at`; live period by transitions | impressions, bids |
| Visitor (`marketing_visitor`, canonical) and the workload visitor | identity and arrival time (`arrived_at`); anonymous until identified | sessions, leads |
| Session (`marketing_session`) | visitor, `day` after day 0, `calendar_day`, planned start and end, `campaign_id` and `source` (provenance), its conversion | page views |
| Conversion (`marketing_conversion`) | `kind` (`lead` or `signup`), session, campaign, planned time; its `record` transition is the conversion time | what the signup does in the product |
| Lead (`marketing_lead`) | `captured_at`, `capture_day`, first-touch and converting campaign, `score`, `threshold`, `threshold_at`, `unsubscribed_at`, `deadline_at`, `next_fold_day` | the opportunity |
| Email (`marketing_email`) | lead, nurture campaign, ordinal, `nurture_day`, `send_at`, `open_at`, `click_at`, `responses_close_at`, the planned `response` | content |

The planned `response` of an email is a simulation input; no metric reads it.

## 4. Persistent data model / ERD

### 4.1 Business entities ERD

```mermaid
erDiagram
    CAMPAIGN ||--o{ SESSION : "brings (attribution)"
    VISITOR ||--o{ SESSION : "holds (at most one a day)"
    SESSION ||--o| CONVERSION : "carries"
    CONVERSION ||--o| LEAD : "opens (kind = lead)"
    CAMPAIGN ||--o{ LEAD : "first touch / converting"
    LEAD ||--o{ EMAIL : "is nurtured by"
    CAMPAIGN ||--o{ EMAIL : "sends (nurture campaign)"
```

Relationships are deterministic identities, not foreign keys: a session is
keyed by `(visitor, day)`, a conversion by its session, a lead by its visitor
(a visitor converts at most once), an email by `(lead, ordinal)` and a campaign
by its key.

### 4.2 Durable operational ERD

```mermaid
erDiagram
    SESSION ||--o{ SCHEDULED_WORK : "start / end"
    CONVERSION ||--o| SCHEDULED_WORK : "record at planned_at"
    EMAIL ||--o{ SCHEDULED_WORK : "deliver or bounce / open / click / unsubscribe"
    SCHEDULED_WORK ||--|| COMMAND : "executes"
    COMMAND ||--o| EVENT : "entity.state_transition"
    WORKLOAD_CURSOR ||--o{ WORKLOAD_VISITOR : "creates (workload mode)"
```

Every future effect is durable scheduled work; the backend is rebuilt from it
after a restart. Campaign launch and end, identification, qualification,
recycling and the sales review are taken directly at planning boundaries.

## 5. StateCharts

### 5.1 Canonical charts (no transition is sampled)

```mermaid
stateDiagram-v2
    state Campaign {
        [*] --> planned
        planned --> live: launch
        live --> ended: end
        planned --> cancelled: cancel
    }
    state Lead {
        [*] --> nurturing
        nurturing --> mql: qualify
        nurturing --> recycled: recycle
        mql --> sql: accept
        mql --> rejected: reject
    }
    state Email {
        [*] --> queued
        queued --> delivered: deliver
        queued --> bounced: bounce
        queued --> void: discard
        delivered --> opened: open
        opened --> clicked: click
        delivered --> unsubscribed: unsubscribe
    }
```

- Visitor: `anonymous --identify--> identified` (final).
- Session: `scheduled --start--> open --end--> ended`; `scheduled --cancel--> cancelled`.
- Conversion: `planned --record--> recorded`; `planned --discard--> void`.

### 5.2 Workload visitor chart (`marketing_funnel_workload_visitor`)

`pending --arrive--> anonymous --identify--> identified --complete--> completed`,
and `anonymous --abandon--> abandoned`. Self-transitions carry the sampled
decisions: on `anonymous`, `return_visit`, `stay_away`, `convert_lead`,
`convert_signup` and `leave`; on `identified`, `ignore_email`, `open_email`,
`click_email`, `unsubscribe_email`, `bounce_email`, `accept_lead` and
`reject_lead`. `arrive`, `identify` and `complete` are never sampled. A visitor
is `completed` when it owes no further decision: it signed up, or its lead is
`sql`, `rejected` or `recycled`. `abandoned` is latent: no metric reads it.

## 6. Process specifications

### 6.1 Happy path (canonical default configuration, hourly ticks)

| Time | What happens |
|---|---|
| day 0, 10:00 | both campaigns launch (first planning boundary) |
| day 0, 11:00–11:06 | first session, attributed to `paid_search_spring` |
| day 2, 10:00–10:06 | second session (direct); the lead form is recorded at 10:03 |
| day 2, 11:00 | the visitor is identified; the lead opens with score 10 |
| day 3 | email 0: delivered 10:00, opened 12:00, clicked 13:00 (score 25) |
| day 5 | email 1: delivered 10:00, opened 12:00 (score 30 = threshold, `threshold_at` 12:00) |
| day 6, 09:00 | the folded day reaches the threshold: `qualify` (MQL) |
| day 7, 09:00 | sales review: `accept` (SQL); no further email is sent |

Times are relative to `start_at` (09:00 UTC). The test
`test_marketing_funnel_happy_path.py` asserts this timeline.

### 6.2 Sad paths

| Sad path | Trigger | Outcome |
|---|---|---|
| Email bounced | response `bounce` | email `bounced`, no points |
| Unsubscribed | response `unsubscribe` | email `unsubscribed`; `unsubscribed_at` set; no further email |
| Lead recycled | score below threshold at `deadline_at` | lead `recycled` |
| Sales rejection | sales decision `reject` | lead `rejected` |
| Campaign ended | `end_day` reached | later traffic from it is direct; spend stops |
| Campaign stopped early | `stop_campaign` | live: `ended`; planned: `cancelled`; its scheduled sessions `cancelled` with their conversion `void`; its queued emails `void` |
| Crash recovery | a process dies mid-tick | the recovered tick yields the same records (section 10) |

## 7. Commands and domain events

Every transition is a command dispatched through the engine and recorded as an
`entity.state_transition` event with `trigger`, `from_state`, `to_state` and the
logical `occurred_at`. Scheduled commands are keyed by
`(namespace, entity, event)`: each event happens at most once per entity.
Workload decisions are commands keyed by `(case, decision point, visit)` and are
consumed at most once.

## 8. Invariants

1. A visitor holds at most one session a day and converts at most once; it holds
   no session after its conversion.
2. A session is attributed to a campaign only if the campaign is live when the
   session is planned and has not ended by the session start.
3. A conversion is recorded inside its session (at its midpoint); a cancelled
   session's conversion is `void`.
4. A lead exists only for a recorded `lead` conversion; its first-touch campaign
   is the campaign of the visitor's day-0 session.
5. An email is sent only while its lead is nurturing, has not unsubscribed and
   the nurture campaign is live at the send time.
6. A click follows an open; an unsubscribe and a bounce end the email.
7. A lead's score counts each email at most once (fold and update share one
   transaction); `threshold_at` is the time of the engagement that reached the
   threshold.
8. Sales reviews only an MQL, once.

## 9. Durable truth and ownership

Durable truth is the entities, the event log, the scheduled work and the
workload cursor. The lead's score and `next_fold_day` are durable derived state
written in one transaction. No in-memory state survives a tick.

## 10. Restart semantics

Every step is idempotent: identities are deterministic, a command is issued
only while its target has not taken that event, and a crashed tick is rerun at
the same logical time with `recover=True`. A job restarted at every trigger, a
job that crashes after a session or an email was saved, and a workload job that
crashes after a decision all produce byte-identical entities and events to a
continuous run, on memory, SQLite and PostgreSQL (section 17).

## 11. Scenario specification

Canonical: one visitor (`visitor_key`), `visit_days` with one source per day
(`visit_sources`), an optional `conversion_day` (the last visit day) of
`conversion_kind`, one `email_responses` entry per nurture email, and one
`sales_decision`. Workload: an ADR-0012 spec with arrivals, horizon, the
attributes `source` (categorical or constant: a campaign key or `direct`) and
`session_minutes` (uniform or constant), and optional decision-weight overrides.

## 12. Time semantics

- `tick_step` divides one day, so day boundaries are planning boundaries.
- A campaign launches and ends at the first planning boundary at or after its
  configured time.
- A first session starts at the planning boundary after arrival (workload) or
  `session_start_offset` after it (canonical); a return session starts at a
  seeded offset inside its day and ends within it.
- An email's responses fall within its send day (validated), so a finished day
  can be folded once.
- `qualify` and `recycle` are taken at the boundary that folds the day, so their
  times are quantized by day; `threshold_at` keeps the exact time.
- Identification happens at the planning boundary after the conversion; metrics
  read the conversion's own `record` time.

## 13. Configuration (`MarketingFunnelConfig`)

Every behavioural number is an assumed model parameter (EvidenceClass `assumed`).

| Parameter | Default | Meaning |
|---|---|---|
| `campaigns` | `paid_search_spring` (paid search, 40 000/day), `lifecycle_nurture` (email, 1 500/day) | campaigns, budgets in minor units of `currency` |
| `nurture_campaign` | `lifecycle_nurture` | the email campaign that sends nurture emails |
| `session_minutes` | 6 | canonical session length (workload: attribute) |
| `form_score`, `open_score`, `click_score` | 10, 5, 15 | lead scoring points |
| `mql_threshold`, `nurture_days` | 30, 14 | the MQL definition |
| `nurture_email_days` | 1, 3, 5, 8 | days after capture with a nurture email |
| `email_send_offset`, `email_open_after`, `email_click_after` | 1 h, 2 h, 3 h | email timing |
| `sales_review_days` | 1 | review delay after the qualification day |
| workload decision weights | see `workload.py` | engagement 0.3/0.5/0.2; conversion 0.1/0.05/0.85; email 0.55/0.22/0.12/0.03/0.08; review 0.6/0.4 |

## 14. Metrics: derivability, formula, timestamps and evidence

The window is `[start_at, observed_until)`. Values are read from persisted
transitions and configured attributes only (EvidenceClass `observed` for the
records; the parameters that generated them are `assumed`). An empty population
is `not_computable`; a metric the domain cannot derive is `not_derivable`;
neither is reported as 0.

| Metric | Status | Formula | Timestamps | Ground truth |
|---|---|---|---|---|
| `marketing.website_sessions` | derived | sessions started | session `start` | — |
| `marketing.website_conversion_rate` | derived | sessions ended with a recorded conversion / sessions ended | session `end`, conversion `record` | c.lead + c.signup |
| `marketing.leads_generated` | derived | lead-form conversions recorded | conversion `record` | — |
| `marketing.mql_volume` | derived | `qualify` transitions | lead `qualify` | — |
| `marketing.sql_volume` | derived | `accept` transitions | lead `accept` | — |
| `marketing.mql_to_sql_rate` | derived | accepted / (accepted + rejected) | lead `accept`, `reject` | s.accept |
| `marketing.email_open_rate` | derived | opened / delivered, over delivered emails whose response window closed | email `deliver`, `open` | (e.open + e.click) / (1 − e.bounce) |
| `marketing.email_click_rate` | derived | clicked / delivered (same population) | email `deliver`, `click` | e.click / (1 − e.bounce) |
| `marketing.unsubscribe_rate` | derived | unsubscribed / delivered (same population) | email `deliver`, `unsubscribe` | e.unsubscribe / (1 − e.bounce) |
| `marketing.cost_per_lead` | derived | spend / leads generated | campaign `launch`, `end`; conversion `record` | — |
| `marketing.cost_per_mql` | derived | spend / MQLs | campaign `launch`, `end`; lead `qualify` | — |
| `marketing.cost_per_sql` | derived | spend / SQLs | campaign `launch`, `end`; lead `accept` | — |
| `marketing.campaign_roi` | not derivable | (revenue − spend) / spend | — | — |
| `marketing.paid_media_roas` | not derivable | revenue / paid spend | — | — |
| `marketing.marketing_sourced_revenue` | not derivable | revenue first-touched by a campaign | — | — |
| `marketing.marketing_influenced_revenue` | not derivable | revenue with any marketing touch | — | — |
| `marketing.customer_acquisition_growth` | not derivable | growth of new customers | — | — |
| `marketing.brand_search_share` | not derivable | brand / category searches | — | — |

Assumptions the derived metrics rest on:

- **Spend** = Σ over campaigns of `daily_budget_minor` × live days inside the
  window. The budget is assumed to be paced exactly; no media invoice is
  modelled. Spend includes the nurture campaign.
- **MQL** and **SQL** follow the configured scoring definition and the assumed
  sales decision. An email's points are credited at its last engagement.
- **Opens** are recorded open events; real open tracking is itself an estimate.
- **Email rates** censor emails whose response window is still open at the window end.

The five not derivable revenue and customer metrics need revenue that this
domain does not model; they become derivable through the sales bridge in
section 15. Brand search share needs exogenous market data.

## 15. Bridges to other domains

### 15.1 `product.signup_conversion_rate` (#731)

`product_usage` reports this metric as not derivable because its signups are
exogenous arrivals with no visitor before them. This domain owns both sides:

- **visitors**: distinct `marketing_session.visitor_id` with a session start;
- **signups**: `marketing_conversion` records with `kind = signup`, with their
  `record` time, session and campaign.

`metrics.signup_bridge_counts()` returns both counts. The missing piece is
identity: a `product_usage` user carries no visitor or conversion id. The
bridge is to create each `product_usage` user from a `marketing_funnel` signup
and store that signup's `conversion_id` on the user (one id space in one
export); then `signup_conversion_rate` = product users joined to a signup in the
window / visitors with a session start in the window. Until then the metric
stays not derivable; this domain does not report it as a product value.

### 15.2 Sales pipeline (#732)

`sales_pipeline` leads simply arrive. If each were created from an accepted
SQL here, carrying the marketing `lead_id`, the bookings of its opportunity
would give `campaign_roi`, `paid_media_roas`, sourced revenue (first-touch
campaign) and influenced revenue (any touch), and won customers would give
`customer_acquisition_growth`.

### 15.3 Accepted leads, by boundary message (#1079)

Opt-in, outside the funnel's own tick:
`lead_handoff.publish_accepted_leads` turns every `accept` transition of a
`marketing_lead` (MQL to SQL) into one `marketing_funnel.lead_accepted` v1
boundary message (ADR-0006) to `sales_pipeline`. Identity: the lead and the
`accept` occurrence; causation: the durable `accept` transition event;
`produced_at`: the acceptance time; payload: `marketing_lead_id`, `visitor_id`,
`accepted_at`, `first_touch_campaign_id` and `converting_campaign_id` (null for
direct traffic). The Sales Pipeline's opt-in `marketing_intake` consumes it
(sales specification, section 19); the digital service provider
(`sose.examples.digital_service`) composes both. A rejected or recycled lead
publishes nothing. Funnel runs that never call the publisher keep their bytes.

The funnel's export declares the attributes such a run leaves null
(`marketing_session.campaign_id` and `conversion_id`, the lead's campaign ids and
`unsubscribed_at`, and `marketing_campaign.end_at`, as ISO 8601 text), so a run with
direct traffic or open-ended campaigns exports (#1079). Before, such a run failed the
export; these declarations are a subset of #1081's.

## 16. Process audit

`process_audit.process_manifest()` declares the evidence with its sources. The
domain owns no finite resource, so the PC3 resource and contention evidence is
absent and the derived maturity is **PC2**, though durable (restart, replay,
fault recovery) and observability (KPIs, ERD, charts, projection contract)
evidence is also declared.

## 17. Executable evidence

| Evidence | Tests |
|---|---|
| Charts and admission | `tests/integration/sose/examples/marketing_funnel/test_marketing_funnel_statecharts.py` |
| Happy path | `tests/integration/sose/examples/marketing_funnel/test_marketing_funnel_happy_path.py` |
| Sad paths | `tests/integration/sose/examples/marketing_funnel/test_marketing_funnel_sad_paths.py` |
| Restart and crash equivalence (memory, SQLite, PostgreSQL) | `tests/e2e/sose/examples/marketing_funnel/test_marketing_funnel_restart_equivalence.py` |
| Workload population, determinism, crash recovery, ground truth, durable stores | `tests/integration/sose/workload/test_marketing_funnel_workload.py` |
| Metrics, catalog and bridges | `tests/unit/sose/examples/marketing_funnel/test_marketing_funnel_metrics.py` |
| Configuration, foundation, process audit | `tests/unit/sose/examples/marketing_funnel/` |

## 18. Ambiguities the domain does not resolve

1. **Multi-touch attribution.** Only first-touch and converting campaigns are
   recorded; weighted attribution models are left to a later analysis.
2. **Repeat conversions.** A visitor converts at most once; a returning lead
   filling a second form is not modelled.
3. **Lead score decay.** Scores never decay; a lead is recycled only at its deadline.
4. **Spend realism.** Budget pacing is assumed exact; under-delivery is not modelled.
