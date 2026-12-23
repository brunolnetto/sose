# ADR-0022 — Persistence port: a frozen core and optional capability protocols

- **Status:** Accepted
- **Date:** 2026-12-23
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none
- **Related issues:** #978 (decision), #968 (public API snapshot), #907 (capability matrix)
- **Related ADRs:** [ADR-0011](adr-0011-deprecation-policy.md) (deprecation policy), [ADR-0021](adr-0021-package-import-rules.md) (import rules)
- **Supersedes:** none
- **Superseded by:** none

## Context

`Persistence` and `UnitOfWork` in `sose/persistence/base.py` are listed in
`sose.api.__all__`. Between v0.13.0 and this ADR, `Persistence` gained 4 methods and
`UnitOfWork` gained 9:

| Protocol | Methods added since v0.13.0 |
|---|---|
| `Persistence` | `posting_entry`, `posting_entries`, `resource_occupancies`, `preemptive_occupancies` |
| `UnitOfWork` | `get_posting_entry`, `posting_entries`, `save_posting_entry`, `get_entity_for_share`, `max_scheduled_sequence`, `get_resource_occupancy`, `save_resource_occupancy`, `get_preemptive_occupancy`, `save_preemptive_occupancy` |

Every in-repo adapter implements them, so nothing broke in the repository. An adapter
written outside it, however, implements a Protocol: each added method is a breaking
change for that adapter. Under the 1.0 promise (`version-1-readiness.md` §1), a
breaking change needs a major version. The registry (`registry.py`) already describes
adapters with capability flags, and the capability matrix (#907) holds those flags to
tests.

## Decision

Option (c) of #978, a capability split. The following is mandatory.

1. **Frozen core.** `PersistenceCore` and `UnitOfWorkCore` hold exactly the methods
   that `Persistence` and `UnitOfWork` had in v0.13.0 (36 and 89). They are public
   (`sose.api`) and frozen: a method is never added to, removed from or retyped in them
   without a major version. A third-party adapter implements the core.
2. **Capability protocols.** The 13 newer methods move to `runtime_checkable`
   capability protocols. Each is promised by one registry flag on
   `PersistenceCapabilities`; `CAPABILITY_PROTOCOLS` in `registry.py` is the mapping.

   | Registry flag | `Persistence` side | `UnitOfWork` side |
   |---|---|---|
   | `posting_ledger` | `PostingLedgerReads` (`posting_entry`, `posting_entries`) | `PostingLedgerUnitOfWork` (`get_posting_entry`, `posting_entries`, `save_posting_entry`) |
   | `occupancy_history` | `OccupancyHistoryReads` (`resource_occupancies`, `preemptive_occupancies`) | `OccupancyHistoryUnitOfWork` (`get_resource_occupancy`, `save_resource_occupancy`, `get_preemptive_occupancy`, `save_preemptive_occupancy`) |
   | `shared_entity_reads` | — | `SharedEntityReads` (`get_entity_for_share`) |
   | `scheduled_sequence_query` | — | `ScheduledSequenceQuery` (`max_scheduled_sequence`) |

   Each flag defaults to `False`, so a third-party `PersistenceCapabilities(...)` that
   never heard of it stays valid and honest. Every built-in adapter sets all four.
3. **Composites stay.** `Persistence` is `PersistenceCore` plus the two read
   capabilities, and its `transaction()` yields a `UnitOfWork`, which is
   `UnitOfWorkCore` plus the four unit-of-work capabilities. They describe the
   built-in adapters and keep every existing annotation valid. They are frozen with
   the core: a capability added later is its own protocol and is **not** composed into
   them.
4. **Callers check the capability.** Code that calls a capability method checks the
   protocol (`isinstance`) or the registry flag first, and either degrades or refuses
   with an error that names the flag:
   - `DurableScheduler._max_sequence` (`core/durable.py`) uses `max_scheduled_sequence`
     only on a `ScheduledSequenceQuery`, else scans the backlog (unchanged fallback).
   - `core/resource_history.py` and `core/preemption_history.py` record grant history
     only in a unit of work with `occupancy_history`; without it they write nothing,
     like an unstamped queue.
   - The canonical export (`occupancy_datasets.py`, `preemption_datasets.py`) has no
     occupancy rows for a persistence without `occupancy_history`.
   - `DurablePostingLedger` refuses a store or unit of work without `posting_ledger`
     (`TypeError`): postings are its whole purpose.
   - `R2RPeriodGate.check` refuses a unit of work without `shared_entity_reads`: a
     plain read could miss a concurrent period close (#869).
5. **Structural twins below `persistence`.** `core` and `accounting` sit below
   `persistence` and may not gain imports of it (ADR-0021). They check through
   module-local structural twins (`OccupancyHistoryWriter`, `PostingStore`,
   `PostingUnitOfWork`, `SharedEntityReader`). A test keeps each twin's method set
   equal to the canonical protocol.

`BatchCommandExistence`, `OwnerEventCount` and `ReadSnapshot` predate this ADR. They
are optimizations whose callers always keep a fallback, so no registry flag promises
them; the test that maps protocols to flags lists them explicitly.

## Extension contract: adding a method without a major

A new persistence method is added in one of these ways, and only these:

1. **A new capability protocol** (the default). Declare a `runtime_checkable`
   protocol in `persistence/base.py`, add a `PersistenceCapabilities` flag that
   defaults to `False` (append it, and to `names()`), map the flag in
   `CAPABILITY_PROTOCOLS`, set it on the built-in adapters that implement it, and make
   every caller check the protocol or the flag. The protocol is not composed into
   `Persistence`, `UnitOfWork` or the core. The public API snapshot records it as an
   addition and the flag as a compatible extension.
2. **An existing capability protocol** may gain a method only in a major version, or
   in the minor that introduces the protocol, before any release ships it.
3. **A default implementation**: a caller-side helper that uses the method when
   present and falls back otherwise (as `_max_sequence` does) needs no flag, provided
   the fallback gives the same result; it is listed with the unflagged optimizations.

The core and the composites never change outside a major. A breaking change to them
follows ADR-0011 (deprecation in one minor, removal in the next major).

## Decision drivers

- Out-of-tree adapters need a contract that minors do not break.
- The registry flags and the capability matrix already describe what an adapter
  offers; protocols should line up with them instead of inventing a second vocabulary.
- No existing adapter, caller or annotation may break, and the public snapshot must
  change only by compatible additions.

## Consequences

### Positive

- A third-party adapter targets a surface that cannot grow under it.
- Newer features are discoverable at runtime (`isinstance`) and in configuration
  (`persistence.require = ["posting_ledger"]`).
- Built-in behaviour is unchanged.

### Negative / trade-offs

- Eight more public names, and four structural twins that must track their canonical
  protocols (a test enforces it).
- `Persistence`/`UnitOfWork` are now composites; an adapter that implements only the
  core does not satisfy them for a static type checker, and should be typed as
  `PersistenceCore`.

### Constraints introduced

- `tests/unit/sose/persistence/test_persistence_capability_protocols.py` freezes the
  core and composite method sets and the flag mapping.

## Alternatives considered

### Alternative A — protocols are public as a whole

Freeze `Persistence`/`UnitOfWork` entirely. Viable, but every new method then needs a
default or a major, with no place to say which adapters offer it.

### Alternative B — protocols are internal

Third-party adapters unsupported. Simple, but it gives up a real extension point and
contradicts the registry, which already accepts external adapters.

### Alternative C' — shrink `Persistence` itself to the core

Literally make `Persistence` the small core. Rejected: removing members from a public
protocol is labelled breaking by the snapshot, and it would break every annotation that
calls a newer method through `Persistence`.

## Compatibility and migration

No persisted data changes. `sose.api` gains `PersistenceCore`, `UnitOfWorkCore` and the
six capability protocols; `PersistenceCapabilities` gains four defaulted fields.
`Persistence` and `UnitOfWork` keep their exact member sets. `PersistenceCapabilities.names()`
of built-in adapters now lists the four new flags (visible in `sose` CLI adapter
listings). An adapter written against v0.13.0 that implements only the core keeps
working: the callers above degrade or refuse with a clear error instead of an
`AttributeError`.

## Verification

- `tests/unit/sose/persistence/test_persistence_capability_protocols.py`: core frozen
  at the v0.13.0 method sets; composites are core plus exactly the mapped capabilities;
  each capability maps to its flag; built-in adapters satisfy what their flags promise;
  twins match; callers check the capability.
- `tests/unit/sose/architecture/test_public_api_surface.py` and
  `docs/architecture/public-api.v1.json`: only additions and a compatible extension.
- `tests/unit/sose/architecture/test_package_import_rules.py`: no new package edge.

## References

- #978, #968, #907, #869, #842, #838, #909; `docs/architecture/persistence-capability-matrix.md`.

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
