# Digital service provider (#1079)

An opt-in composition of four ordinary jobs on one persistence and one tick grid,
linked only by ADR-0006 boundary messages (part of epic #1075). Code:
`src/sose/examples/digital_service/` (`DigitalServiceProvider`,
`check_digital_references`, `trace_leads`).

## The chain

| Link | Contract (v1) | Producer transition | Consumer (opt-in block) |
|---|---|---|---|
| lead qualified -> opportunity | `marketing_funnel.lead_accepted` | `marketing_lead` `accept` (MQL to SQL) | `sales_pipeline` `marketing_intake`: one `sales_inbound_opportunity`, won or lost |
| contract won -> subscription | `sales_pipeline.contract_won` | `sales_inbound_opportunity` `win` | `subscription_saas` `sales_intake`: one `saas_inbound_subscription`, activated, possibly churned |
| subscription active -> entitlement | `subscription_saas.subscription_activated` | `saas_inbound_subscription` `activate` | `product_usage` `subscription_intake`: one `product_entitlement` and its daily `product_entitled_use` |
| churn -> revocation | `subscription_saas.subscription_churned` | `saas_inbound_subscription` `churn` | `product_usage` `subscription_intake`: the entitlement is revoked and its later use withdrawn |

Every contract has a version, a deterministic message identity (the producer's
entity qualified by the publishing job, `source_identity` `<job>/<entity id>` as in
#1077's shared contracts and ADR-0017's owner-qualified identities, and the
transition's occurrence), a payload that names that job (`source_owner_id`),
causation and `produced_at` from the durable transition event (so a re-publication
after a restart is the same message, and another fact under the same identity raises
`BoundaryIdentityConflict`),
idempotent publication (`boundary_handoff.publish_transitions`) and consumption that
claims, consumes and acknowledges in one transaction with everything it writes
(`boundary_handoff.consume_due`, a loop over `consume_delivery`), scoped to the organization's producing job
(`source_job_id`, set by the organization), so two providers on one store never read
each other's messages. The first message that cannot be claimed stops the pass.
Product usage reads its two contracts merged in
production order, so a revocation never overtakes its grant. Every draw is a counter
draw of a scoped stream (`sales_pipeline/marketing_intake`,
`subscription_saas/sales_intake`, `product_usage/subscription_intake`; see the seed
map). A crash or restart continues where the durable state stands: the tests compare a
SQLite run reopened every three triggers, and runs crashed inside and after the churn
consumption, with an uninterrupted run.

## Failure and compensation

- **Failure:** a lost opportunity (`closed_lost`, with its `loss_reason`) hands
  nothing on.
- **Compensation:** a churned subscription revokes its entitlement
  as of the churn's `churned_at` (`revoked_at`; `revocation_message_id` names the
  churn message) and withdraws, in the same transaction, every daily use after
  `churned_at`. A use is booked one tick after its `used_at`, so a use between the
  churn and the tick that reads it has not been booked yet and is withdrawn too.

## Workload and simulation mode

The Marketing funnel usually runs in workload mode (a population of visitors). The
three consumers run in simulation mode with their intake: a job in workload mode never
runs its domain's reconciler, so it would receive nothing. The consumers take the
funnel's `start_at` and `tick_step`; `DigitalServiceProvider.initialize` refuses a
consumer configuration that sets them.

## Reading the export

Export each job at the common cut (`sose.sinks.canonical_export.export_job`) and read
the entity rows (`commerce_run.references.load_entities`).
`check_digital_references(rows, last_tick=...)` checks the references
(`DIGITAL_REFERENCES`), their agreement, the reach of each producer's facts (a fact of
the cut's last tick may wait for its consumer), that a lost opportunity is never
subscribed, that a churned subscription's entitlement is revoked and that no
recorded use has a `used_at` after its entitlement's `revoked_at`. `trace_leads(rows)` follows each accepted lead to its
opportunity, subscription, entitlement and recorded uses.

## Declared organization

`src/sose/examples/organizations/static/digital_service_provider.toml` declares the
four jobs, the four boundaries and one trigger's steps in the #1078 format;
`contracts/<name>.toml` declares each contract (producer, consumer, publisher,
`[intake]` block, `[consume]` key and the references of `DIGITAL_REFERENCES`), and a
`[wire]` function (`organizations/checks/digital_service.py`) sets each intake's
`source_job_id` to its producer job. It admits statically; it does not run through
`sose organization-export` yet (no bundled profile). The organization matrix lists the
chain as the integrated organization `digital_service_chain` (coverage `complete`,
executable `end_to_end` in the inventory); the matrix's `digital_service_provider`
template (telecom, itsm, cards_payments, record_to_report) has none of its boundaries
yet. The format does not express the
reach, agreement and compensation rules of `check_digital_references` (they need the
cut's last tick), nor that Product usage merges its two contracts in production
order: both are code.

## Later links

Left for later, with seams in place:

- **billing** (`cards_payments`) and **posting** (`record_to_report`), from #1077:
  `contract_won` carries the amount in integer minor units, currency and term, and
  each publisher takes a `destination`, so a billing consumer reads the same wins,
  activations and churns under its own identities;
- **incidents** of product usage, software delivery and security operations into
  `itsm`;
- running through the generic `sose organization-export` command (a bundled profile
  and the rules above as `organizations/checks/` modules).

The SOSE export carries facts only (ADR-0023): no revenue or usage metric is computed
here.
