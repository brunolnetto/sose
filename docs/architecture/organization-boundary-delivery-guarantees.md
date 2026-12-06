# Organization boundary delivery guarantees and failure matrix (#716)

**Status:** conformance evidence for the existing protocol. It adds no new
protocol, record family or transaction. Governance: no PRD/TRD/ADR impact. It
documents and tests what `OrganizationBoundaryService` over `BoundaryService` already
provides, plus one fix: a replay could return another message's receipt (see
"Fix found").

Parent: #496. Contract: #495 and
[organization-composition-contract-v1.md](organization-composition-contract-v1.md).
Runtime: [organization-component-boundary-runtime-p496.md](organization-component-boundary-runtime-p496.md).

## The guarantee, stated without overclaiming

| Property | What SOSE provides | What it does **not** provide |
|---|---|---|
| Delivery | **At least once.** A published delivery is offered to a handler until one consume transaction commits. The handler can run more than once: after a rolled-back attempt, or after a lease takeover. | Exactly-once delivery. |
| Logical effect | **Exactly once per delivery**, if the handler writes its effect only through the unit of work it receives. The consume transaction commits four things together, or none of them: the effect, the consumption record, the delivery's `CONSUMED` status and the predecessor recheck. | Any effect outside that unit of work: network calls, other databases, process memory. Those are at least once, and must be idempotent by `message_id` or `consumer_effect_id`. |
| ACK replay | A replay after the commit returns the stored receipt and runs nothing. This holds for the same lease, for a lease superseded by a takeover, after a restart, and for a duplicate publish (it returns the `CONSUMED` delivery). | A new effect, or a receipt for another message: a lease that names another message is refused. |
| Causal order | A descendant is claimable only after its predecessor's delivery is `CONSUMED`. That consumption must also be **certified**: its effect is not a pending Command. If the predecessor's contract is a certified terminal, it also needs a `BusinessEffectApplied` certificate whose durable entity is in the terminal state. Claim checks this, and the consume transaction checks it again. | A global clock. Timestamps are only a consistency check; the cause must be a durable event or message named by its identity. |
| Cross-component atomicity | None. The producer's transaction and the consumer's transaction are separate and eventually consistent (#495). | A global COMMIT, a global lock or a distributed transaction. |

## Protocol states and transactions

A message is immutable. Its delivery moves through these states:

- `PENDING`;
- `CLAIMED`, with `(owner, epoch n, [claimed_at, lease_expires_at))`;
- `CONSUMED`, with a `BoundaryConsumption` receipt.

On PostgreSQL every protocol transaction runs inside the namespace's causal-boundary
advisory lock. Both SQLite adapters use `BEGIN IMMEDIATE`.

| Transaction | Writes, atomically | Checks inside the transaction |
|---|---|---|
| T1 publish | message, `PENDING` delivery (plus the recovery-trigger charge, when there is one) | admitted route, organization/definition/epoch, component owners and domains, typed cause (below), causal ancestry, identity conflict |
| T2 claim (exact `message_id`) | delivery `CLAIMED`, `epoch + 1`, `attempts + 1` | not consumed, no live lease, organization claim scope, predecessor certified |
| T3 consume | handler effect, consumption record, delivery `CONSUMED` | lease names this message, owner, epoch, lease not expired, no clock regression, predecessor certified, route and handler |

## Failure matrix publish → claim → consume → effect → ACK

"Crash" means that the process dies or the transaction raises. "Restart" means a
fresh handle on the same store. The tests are in
`tests/integration/sose/composition/test_organization_boundary_recovery.py`.

| # | Failure point | Durable after the failure | Recovery | Effect count |
|---|---|---|---|---|
| F1 | inside T1, before the delivery write | nothing (message and delivery roll back together) | publish again | 1 |
| F2 | after T1 commits, reply lost | message + `PENDING` delivery | publish again (idempotent, same delivery), then claim | 1 |
| F3 | inside T2, before the `CLAIMED` write | `PENDING`, attempts 0 | claim again: epoch 1 | 1 |
| F4 | after T2 commits, the holder dies | `CLAIMED` epoch 1 | before expiry nobody else can claim it. At expiry the facade reclaims it at epoch 2, and the dead holder's lease is refused as stale. | 1 |
| F5 | inside T3, after the handler wrote the effect, before the consumption record | `CLAIMED` epoch 1, no receipt, **no effect** | the holder retries with the same lease, or a takeover follows expiry | 1 (the handler ran twice) |
| F6 | inside T3, after the consumption record, before `CONSUMED` | same as F5 | same as F5 | 1 (the handler ran twice) |
| F7 | after T3 commits, reply lost | `CONSUMED` + receipt + effect | a replay with the lease returns the receipt; claim returns `None`; publish returns `CONSUMED` | 1 (the handler is not rerun) |
| F8 | the handler raises (a business failure) | as F5 | as F5 | 1 (same rollback path as F5; the handler-raise case itself is tested on the domain-level path in `tests/unit/sose/composition/test_boundary.py`, memory) |

On SQLite, SQLite incremental and PostgreSQL, F1, F3, F5 and F6 are tested twice:

- with an injected exception;
- with a **spawned worker process that `os._exit`s inside the open transaction**.

Memory runs the exception variant. F2, F4 and F7 run on all four adapters. Racing
workers (4 threads, 4 connections) on the three durable adapters get exactly one
lease. Racing consumes with that lease return one receipt and apply one effect.

## Adversarial conformance (criteria 1–5 of #716)

`tests/integration/sose/composition/test_organization_boundary_conformance.py` runs
on all four adapters. Every refusal also asserts that no boundary record and no
entity changed.

- **Source event.** These are refused:
  - a cause that names no durable event, even when a decoy event matches on owner,
    type, correlation and time;
  - an event of another entity type;
  - an event whose `owner_id` is the flow's `correlation_id`; correlation is never
    treated as an owner;
  - an event with another correlation;
  - an event later than the publication;
  - an untyped cause, or no cause at all.
- **Predecessor.** These are refused:
  - a missing predecessor;
  - an unscoped v1 predecessor;
  - a predecessor of another organization;
  - a predecessor with another correlation;
  - a predecessor produced after its child.

  A child stays blocked in three cases:
  - while its predecessor is only claimed, including after that lease expires;
  - while the predecessor's effect is a pending Command;
  - for a certified terminal contract (`warehouse.dispatch_ready`), until a
    `BusinessEffectApplied` certificate exists. The ACK alone, or a Command that
    vanished without a certificate, is not enough.
- **Duplicates.** A duplicate publish, claim or consume, including after a restart,
  applies the effect once. A conflicting duplicate (same identity, another payload or
  `produced_at`) is refused, and the original is untouched.
- **Leases.** These are refused, and nothing is applied:
  - a lease at exactly `lease_expires_at`; the lease interval is half-open;
  - a lease superseded at that instant;
  - the right epoch with the wrong holder;
  - an epoch nobody was granted;
  - a forged holder;
  - a clock earlier than `claimed_at`.
- **Routes and the generic path.** These are refused at publish:
  - a contract on another edge;
  - an unknown component;
  - an older `config_epoch`;
  - an admitted edge with no handler;
  - a v1 message sent to the facade.

  In the other direction, the facade neither claims nor consumes a domain-level (v1)
  message. Once an organization lease expires, the domain-wide scan still never
  leases that delivery; only the facade reclaims it. Generic publish, claim and
  dispatch refusal of v2 messages was already covered by
  `test_organization_boundary_backends`.

## Fix found

`BoundaryService.consume` returned the stored receipt of a `CONSUMED` delivery
before it compared the lease with the delivery. A lease built with message A's
delivery and message B's `message_id` passed the facade's check, because B is a
valid message. It then received **A's** receipt, and the caller could ACK B
although B had never been consumed. That is a lost effect. The replay path now
refuses a lease whose `message_id` differs from the delivery's, with
`StaleBoundaryClaimError`. Legitimate replays always match, so their behaviour is
unchanged.

## Limitations (not claimed)

- **Trusted hooks.** Handlers, `scoped_validator` and `organization_scope` are
  trusted in-process code, not an authority boundary (#545).
- **Superseded holders.** A holder whose lease was superseded, and who replays after
  the new holder committed, receives the committed receipt. It never applies an
  effect, but it is not told that it lost the lease.
- **Clocks.** Lease time comes from the caller's `now`. There is no clock authority;
  only regression behind `claimed_at` is refused.
- **Definition changes.** A predecessor published under an older definition
  fingerprint or `config_epoch` cannot cause a descendant under the new one, so an
  in-flight chain stops at a definition change.
- **Process kills.** The kills land inside an open transaction. A PostgreSQL commit
  whose reply is lost on the network is emulated at the protocol level (F2, F7): the
  commit succeeds and the caller drops the result. No network fault is injected.
- **Equivalence.** Multi-organization rebuild equivalence is #718.
