# Subscription / SaaS — Executable Specification

## 1. Purpose

Exercise future-effective commercial intent while keeping Subscription,
Entitlement, ChangeRequest, ScheduledWork, and immutable occurrence evidence
separate.

## 2. Durable entities

Subscription lifecycle:
active -> cancellation_pending -> ended, with cancellation_pending -> active for
withdrawal.

Entitlement lifecycle:
active -> superseded or active -> revoked.

ChangeRequest lifecycle:
scheduled -> applied or scheduled -> cancelled.

SubscriptionOccurrence lifecycle:
captured -> committed.

## 3. Plan-change semantics

Only an active Subscription may request a plan change. The effective timestamp
must be in the future and strictly inside the current term. Only one scheduled
ChangeRequest may own a future amendment boundary at a time.

At the effective boundary, ChangeRequest becomes applied. Reconciliation then
supersedes the prior Entitlement, creates/reuses the deterministic replacement
Entitlement, updates Subscription projection, and commits immutable plan-change
evidence.

If restart occurs after the ChangeRequest is applied but before reconciliation,
the same deterministic Entitlement and occurrence are reused.

## 4. Cancellation-at-period-end

Requesting cancellation:

1. cancels any still-scheduled plan amendments;
2. moves Subscription to cancellation_pending;
3. schedules Subscription end at term end;
4. schedules active Entitlement revocation at the same boundary.

Withdrawal removes both boundaries and returns the commercial Subscription to
active.

## 5. Invariants

SUB-01 — Subscription and Entitlement are different durable truths.

SUB-02 — Future-effective intent is a durable ChangeRequest, not an anonymous
timer.

SUB-03 — At most one scheduled plan change owns an amendment boundary.

SUB-04 — An applied ChangeRequest reconciles idempotently after restart.

SUB-05 — Entitlement replacement preserves the superseded historical entity.

SUB-06 — Plan-change occurrence identity prevents duplicate historical evidence.

SUB-07 — Cancellation-at-period-end removes pending amendment ownership before
the end boundary becomes authoritative.

SUB-08 — Cancellation withdrawal removes end/revoke ScheduledWork.

SUB-09 — No billing/proration arithmetic is inferred by the lifecycle model.

## 6. Happy path

Schedule Basic -> Pro inside the current term, execute the boundary, reconcile,
and verify one superseded Basic entitlement, one active Pro entitlement, and one
committed immutable occurrence.

## 7. Representative sad paths

- second concurrent future plan change;
- effective date outside the active term;
- new amendment after cancellation request;
- cancellation while amendment is pending;
- cancellation withdrawal.

## 8. Restart equivalence

- restart after ChangeRequest applied but before entitlement reconciliation;
- restart while cancellation-at-period-end boundaries are pending.

## 8.1 Sales intake and subscription handoff (#1079)

Opt-in through `sales_intake` (`source_job_id`, required: the producing job whose
messages it reads, named by each message's owner-qualified identity and its
`source_owner_id`; `plan_code` `pro`, `provisioning_time` 2 h,
`churn_probability` 0.3, `tenure_min` 7 days, `tenure_max` 30 days; assumed model
parameters; requires `auto_progress_plan_change`; omitted from the serialized
configuration when unset). The digital service provider
(`sose.examples.digital_service`) composes it. The job then has no configured
customer. At each tick it consumes every `sales_pipeline.contract_won` v1 boundary
message (ADR-0006) produced by then, in one transaction with what it creates: one
`saas_inbound_subscription` (opportunity and marketing lead ids, boundary message
id, plan, `contract_amount_minor`, currency and term), `pending -> provisioning`
(`receive`) at the receipt instant, `provisioning -> active` (`activate`)
`provisioning_time` later and, with probability `churn_probability`, `active ->
churned` (`churn`) a tenure drawn in `[tenure_min, tenure_max]` after the
activation. Draws are counter draws of stream `subscription_saas/sales_intake`, keyed
by the opportunity (mechanisms `churn`, `tenure`).

Every activation and churn becomes one boundary message to `product_usage`
(`subscription_handoff.publish_activations` and `publish_churns`, one declared
boundary each in `organizations/contracts/`):
`subscription_saas.subscription_activated` v1 (subscription, opportunity and
marketing lead ids, `activated_at`, `plan_code`) and
`subscription_saas.subscription_churned` v1 (subscription id, `churned_at`). Each
identity is the subscription qualified by the publishing job (`<job>/<id>`) and its
occurrence; causation and `produced_at` are the durable transition event's, so a
re-publication after a restart is the same message. A churn is the compensation path of the chain: Product usage
revokes the entitlement it granted. Each publisher takes a `destination`, the seam
for billing (`cards_payments`). Code: `sales_intake.py`, `subscription_handoff.py`.

## 9. Executable evidence

| Requirement | Evidence |
| --- | --- |
| statecharts | test_subscription_saas_statecharts.py |
| happy path | test_subscription_saas_happy_path.py |
| sad paths | test_subscription_saas_sad_paths.py |
| restart equivalence | test_subscription_saas_restart_equivalence.py |
| scheduled work | sad/restart suites |
| immutable occurrence | happy/restart suites |

## 10. Promotion decision

Current status: **Reference implementation**.

This closes the previously deferred Subscription frontier without reopening
Money. Pricing/proration remain outside scope until independent evidence demands
a shared arithmetic contract.
