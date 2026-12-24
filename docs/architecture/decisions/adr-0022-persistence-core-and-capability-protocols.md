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
   `PersistenceCapabilities`; `sose/persistence/capabilities.py` holds the flags and
   the mapping (`PERSISTENCE_PROTOCOLS`, `UNIT_OF_WORK_PROTOCOLS`, their union
   `CAPABILITY_PROTOCOLS`), re-exported by `registry.py`. `entity` and `entities`
   were offered by every adapter and called across the code base (the domain
   projector, the examples), but the v0.13.0 protocol never declared them. They are
   not core, which stays exactly v0.13.0, but the `entity_reads` capability. It is a
   standalone protocol, never composed into `Persistence` (rule 3).
   `sose.core.entity_reads.entity_reads_of()` returns the persistence when it has the
   capability, else a view that answers `entity`/`entities` through one core unit of
   work per read. `SimulationJob` applies it to the persistence it hands to domain
   code (`job.persistence`, `job.domain_persistence`). Every function in `src` that
   reads `entity`/`entities` on a `persistence` or `store` parameter also applies it
   on entry (330 functions across the examples, composition, organizational,
   workload and accounting readers, inserted mechanically), so public readers such as
   the example history and metrics modules work on a core-only store outside a job
   too. `unit_economics` uses a local copy (`stored_entities`; ADR-0021 forbids it
   `core`). The check costs a few `getattr` calls (a few µs) per call on a capable store.

   | Registry flag | `Persistence` side | `UnitOfWork` side |
   |---|---|---|
   | `posting_ledger` | `PostingLedgerReads` (`posting_entry`, `posting_entries`) | `PostingLedgerUnitOfWork` (`get_posting_entry`, `posting_entries`, `save_posting_entry`) |
   | `occupancy_history` | `OccupancyHistoryReads` (`resource_occupancies`, `preemptive_occupancies`) | `OccupancyHistoryUnitOfWork` (`get_resource_occupancy`, `save_resource_occupancy`, `get_preemptive_occupancy`, `save_preemptive_occupancy`) |
   | `shared_entity_reads` | — | `SharedEntityReads` (`get_entity_for_share`) |
   | `scheduled_sequence_query` | — | `ScheduledSequenceQuery` (`max_scheduled_sequence`) |
   | `entity_reads` | `EntityReads` (`entity`, `entities`) | — |

   Each flag defaults to `False`, so a third-party `PersistenceCapabilities(...)` that
   never heard of it stays valid and honest. Every built-in adapter sets all five.
3. **Composites stay.** `Persistence` is `PersistenceCore` plus the two read
   capabilities, and its `transaction()` yields a `UnitOfWork`, which is
   `UnitOfWorkCore` plus the four unit-of-work capabilities. They describe the
   built-in adapters and keep every existing annotation valid. Entry points that need
   only the core accept the core: `Engine`, the durable resource, preemptive, store
   and container managers, `DurableScheduler`, `collect_runtime_diagnostics`, the
   domain storage, entity store, outbox and projector, and the sink outbox. A
   `PersistenceFactory` may return a `PersistenceCore`. `PersistenceRegistry.create()`
   keeps its `Persistence` return annotation, since narrowing a return type is
   breaking, and returns the factory's result through a `cast` (its docstring says
   so): for a third-party adapter that value may be core-only, so callers check a
   capability with `supports()` before calling a capability method. `DomainDefinition` callbacks keep `Persistence`: changing a
   callback parameter type would break callbacks written against it. They are frozen with
   the core: a capability added later is its own protocol and is **not** composed into
   them.
4. **Callers check the capability; absence is visible, never silent.** Code that
   calls a capability method checks the protocol first with
   `sose.core.capability.supports(obj, protocol)`, then uses an
   equivalent fallback or refuses with an error that names the flag:
   - `DurableScheduler._max_sequence` (`core/durable.py`) uses `max_scheduled_sequence`
     only on a `ScheduledSequenceQuery`, else scans the backlog (same result).
   - `core/resource_history.py` and `core/preemption_history.py` refuse an
     owner-stamped grant in a unit of work without `occupancy_history`
     (`OccupancyHistoryUnavailable`, a `TypeError`), so the grant's transaction rolls
     back. Unstamped grants never had a history and are unaffected. Skipping the write
     would lose the history the canonical export relies on (#705).
   - The canonical export (`occupancy_datasets.py`, `preemption_datasets.py`) on a
     persistence without `occupancy_history` raises `ExportContractError` when the run
     holds stamped reservations, and has no occupancy rows otherwise. The manifest has
     no "dataset not available" notion, and the export convention is to refuse what it
     cannot produce faithfully. A store without the capability cannot have recorded
     stamped grants, because the writers refuse them.
   - `DurablePostingLedger` refuses a store or unit of work without `posting_ledger`
     (`TypeError`): postings are its whole purpose.
   - `R2RPeriodGate.check` refuses a unit of work without `shared_entity_reads`: a
     plain read could miss a concurrent period close (#869).
   - `DomainWarehouseProjector` reads through `entity_reads` when present, else reads
     the entities through one core unit of work (`get_entity`), with the same result.
5. **Structural twins below `persistence`.** `core` and `accounting` sit below
   `persistence` and may not gain imports of it (ADR-0021). They check through
   module-local structural twins (`OccupancyHistoryWriter`, `PostingStore`,
   `PostingUnitOfWork`, `SharedEntityReader`). A test keeps each twin's signatures
   (parameter names, kinds, defaults and annotations) equal to the canonical protocol.
   One annotation difference is allowed: `SharedEntityReader.get_entity_for_share`
   returns `Any`, because `accounting` may not import `domain.entity`. `PostingStore`
   is exactly `PostingLedgerReads`; `transaction` is core, and
   `DurablePostingLedger.record` forwards adapter-specific keywords to it.
6. **`supports()`, not `isinstance`.** `isinstance` against a `runtime_checkable`
   protocol looks attributes up statically (Python 3.12+), so it never reaches a
   wrapper's `__getattr__`: every delegating wrapper (`AttributeAttestingPersistence`
   and its units of work, `DomainPersistence`/`DomainUnitOfWork`,
   `FencedEnginePersistence`, `O2CPostingPersistence`, `TransactionEntityReads`)
   looked incapable, and stamped grants through the attesting unit of work were
   refused on capable stores. `supports()` asks the object with `getattr`, so a
   wrapper reports exactly its inner object's capabilities.
   `test_persistence_wrapper_capabilities.py` pins this for every wrapper and every
   offline built-in adapter. Wrappers that implement `entity_reads` themselves
   (`DomainPersistence`, `TransactionEntityReads` via `job_persistence`) add that one
   capability. The three older optimization protocols keep their `isinstance` checks.
7. **Flags are verified.** `PersistenceRegistry.create()` refuses, with a `TypeError`
   naming the flag and protocol, an adapter whose True flag promises a
   `Persistence`-side protocol it lacks, and closes the adapter it created.
   Unit-of-work-side protocols (`shared_entity_reads`, `scheduled_sequence_query` and
   the write sides of `posting_ledger` and `occupancy_history`) cannot be checked
   without opening a transaction, and a probe transaction is not side-effect free
   (a snapshot adapter rewrites its file on commit, PostgreSQL opens a connection,
   owner fencing applies). So SOSE checks them only on demand:
   `verify_unit_of_work()` is a public helper that no SOSE code path calls, and the
   conformance tests call it for every built-in adapter. A false unit-of-work flag
   is not caught at `create()`; the callers' `supports()` checks still refuse or fall
   back. A capability's methods present
   while its flag is False is allowed: callers branch on `supports()`, never on the
   flag alone, so the flag is a promise, not a gate.

`BatchCommandExistence`, `OwnerEventCount` and `ReadSnapshot` predate this ADR. They
are optimizations whose callers always keep a fallback, so no registry flag promises
them; the test that maps protocols to flags lists them explicitly.

## Extension contract: adding a method without a major

A new persistence method is added in one of these ways, and only these:

1. **A new capability protocol** (the default). Declare a `runtime_checkable`
   protocol in `persistence/base.py`, add a `PersistenceCapabilities` flag that
   defaults to `False` (append it, and to `names()`), map the flag in
   `PERSISTENCE_PROTOCOLS` and `UNIT_OF_WORK_PROTOCOLS` (`persistence/capabilities.py`), set it on the built-in adapters that implement it, and make
   every caller check the protocol and fall back equivalently or refuse visibly. The
   protocol is not composed into `Persistence`, `UnitOfWork` or the core. The public
   API snapshot records it as an addition and the flag as a compatible extension.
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
- Newer features are discoverable at runtime (`supports()`) and in configuration
  (`persistence.require = ["posting_ledger"]`).
- Built-in behaviour is unchanged.

### Negative / trade-offs

- Nine more public names, and four structural twins that must track their canonical
  protocols (a test enforces it).
- A core-only adapter cannot run owner-stamped (organization-attested) resource
  queues: the grant is refused, not recorded without history.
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
seven capability protocols; `PersistenceCapabilities` gains five defaulted fields.
`Persistence` and `UnitOfWork` keep their exact member sets. `Engine` and `collect_runtime_diagnostics`
widen their `persistence` parameter from `Persistence` to `PersistenceCore`; the
snapshot classifier (`tests/support/public_api_surface.py`, `PARAMETER_WIDENINGS`)
labels exactly that widening, and `UnitOfWork` to `UnitOfWorkCore`, as compatible,
and only for parameters of functions and of non-protocol classes. On a protocol member
the same widening stays incompatible, because every implementer would have to accept
more. `PersistenceCapabilities.names()`
of built-in adapters now lists the five new flags (visible in `sose` CLI adapter
listings). An adapter written against v0.13.0 that implements only the core keeps
working: the callers above degrade or refuse with a clear error instead of an
`AttributeError`.

## Verification

- `tests/unit/sose/persistence/test_persistence_capability_protocols.py`: core frozen
  at the v0.13.0 method sets; composites are core plus exactly the mapped capabilities;
  each capability maps to its flag; built-in adapters satisfy what their flags promise;
  twins match; callers check the capability.
- `tests/unit/sose/persistence/test_persistence_core_only_adapter.py`: a core-only
  adapter (`tests/support/core_only_persistence.py`) satisfies no capability; stamped
  grants are refused and leave no reservation; the export refuses stamped grants it
  has no history for; the projector falls back; the registry refuses unbacked flags.
- `tests/unit/sose/architecture/test_public_api_surface.py` and
  `docs/architecture/public-api.v1.json`: only additions, compatible extensions and
  the listed parameter widenings.
- `tests/unit/sose/architecture/test_package_import_rules.py`: no new package edge.

## References

- #978, #968, #907, #869, #842, #838, #909; `docs/architecture/persistence-capability-matrix.md`.

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
