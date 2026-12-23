# SOSE 1.0 readiness criteria

SOSE 1.0 should mean **compatibility confidence**, not feature completeness.

A library can always gain new adapters, domains, optimizations, and tooling after
1.0. The threshold is whether users can depend on the documented contract
without routine breaking changes.

## 1. Public API stability

Required evidence:

- `sose.api` has remained stable through at least one adoption-oriented minor
  release;
- public additions/removals are reviewed as compatibility changes;
- any replacement of a public symbol has exercised a documented deprecation
  cycle;
- public type/signature changes have executable anti-drift coverage;
- optional backends remain opt-in and do not make the core facade import-heavy.

1.0 promise:

- public API breaking changes require a major version;
- compatible additions may ship in minor versions;
- compatible fixes ship in patch versions.

## 2. Durable semantic compatibility

Required evidence:

- deterministic identity and event semantics remain stable across upgrades;
- ScheduledWork ownership/replay remains idempotent;
- Resource, Store, Container, and preemption terminal identities survive
  supported upgrades;
- restart equivalence remains green across supported persistence adapters;
- immutable occurrence/event history is not silently reinterpreted.

1.0 promise:

- supported upgrades preserve durable semantic truth or provide an explicit
  migration.

## 3. Persistence compatibility

Required evidence:

- schema and codec versions are explicit;
- every supported schema bump has a tested migration path;
- future schemas/codecs are rejected without mutation;
- at least one external persistence adapter has survived real upgrade/reopen
  usage;
- persistence compatibility policy covers module/type-path changes used by the
  durable codec;
- backup/restore and migration failure recovery are documented.

PostgreSQL is **not** itself a 1.0 requirement. A stable persistence contract is.

What each adapter guarantees today, guarantee by guarantee and with the test that
shows it, is in the
[persistence capability and conformance matrix](persistence-capability-matrix.md).
Its "guaranteed but untested" cells are open work before an adapter can be called
supported.

## 4. Release/distribution maturity

Required evidence:

- wheel and source distribution build on every change;
- built wheel installs in a clean environment;
- supported Python versions are explicit;
- release candidate metadata/tag/release-note checks are automated;
- published tags/artifacts are immutable;
- changelog and release closure documents describe actual behavior;
- at least two consecutive release cycles use the same release discipline.

## 5. Diagnostics and operability

Required evidence:

- users can inspect durable recovery position and subsystem ownership;
- consistency problems have stable machine-readable issue codes;
- support/debug guidance does not require backend-private state;
- common recovery failures have documented diagnostic paths;
- telemetry integrations, if added, observe rather than own semantic truth.

### §5 status (#972, assessed 2026-12-22)

The entry point is the [troubleshooting index](troubleshooting.md). It lists the
read-only commands, every issue code with its diagnostic path, and the common
recovery errors.

| Criterion | Status | Evidence |
|---|---|---|
| Users can inspect durable recovery position and subsystem ownership | met | `sose inspect` prints the job checkpoint and its `SimulationPosition`. `Engine.diagnostics()` and `collect_runtime_diagnostics(persistence, owner_id=...)` return the position, the owner's counts and issues, and the ownerless records under `unattributed` ([runtime diagnostics](runtime-diagnostics.md#owner-scope); `tests/unit/sose/core/test_owner_diagnostics_contract.py`). The recovery participants and their order are in [runtime recovery phases](runtime-recovery-phases.md). The writer-lease epoch is readable only from Python (`writer_epoch()`, `scoped_writer_epoch(scope)`); no command shows it. |
| Consistency problems have stable, machine-readable issue codes | met | 18 codes across runtime diagnostics, `sose doctor` and the storage plan. Since #972 they are frozen in the generated [`diagnostic-issue-codes.v1.json`](diagnostic-issue-codes.v1.json). `test_committed_code_list_matches_the_codes_the_source_emits` fails on any added, renamed or removed code, and says that removals and renames need a deprecation cycle. `test_issue_types_are_only_built_by_the_scanned_emitters` fails if a new module starts building issues outside the scan. |
| Support and debug guidance needs no backend-private state | met | Every path in the troubleshooting index uses a public command or `sose.api` function. [Runtime diagnostics](runtime-diagnostics.md) is defined as a read-only view over durable semantic truth that does not inspect backend-native state. The PC6 PostgreSQL forensics documents read backend tables, but they are research evidence, not support guidance. |
| Common recovery failures have documented diagnostic paths | met | [Troubleshooting index](troubleshooting.md), added by #972. `test_every_code_has_a_troubleshooting_entry` fails when a code has no row. It also covers the errors that carry no code: missing required capabilities, `StaleWriterError`, a recovery job still on the namespace-wide lease, and a refused owner migration. |
| Telemetry, if added, observes rather than owns semantic truth | met: no telemetry integration exists; boundary documented | The criterion is conditional: it applies once a telemetry integration exists, and none does (no telemetry SDK in `pyproject.toml` or `src/sose`), so it holds today. The rule an integration must follow is written down in [runtime diagnostics § observability boundary](runtime-diagnostics.md#observability-boundary): it adapts the pull-based diagnostics surface and never owns semantic truth. Reassess when an integration is proposed. |

## 6. Performance characterization

Required evidence:

- benchmark workloads are reproducible and versioned;
- performance reports record environment metadata;
- key persistence/runtime cost centers are understood;
- any claimed performance targets are measured on controlled runners;
- optimizations do not weaken deterministic/restart semantics.

A specific throughput number is not a 1.0 gate unless the project publishes it
as an SLA.

## 7. Documentation/adoption

Required evidence:

- a new user can build a minimal restart-safe domain from public APIs;
- persistence setup/migration is documented;
- public vs advanced vs internal surfaces are documented;
- at least one external-user feedback cycle has informed docs/API decisions;
- References remain executable specifications rather than required reading for
  basic adoption.

## 8. Architecture restraint

Before 1.0, the project should re-evaluate abstractions that were deliberately
not promoted:

- Money;
- TemporalCapacity;
- QualifiedResource;
- generic inventory ledger.

They should enter core only if repeated independent domain/adoption evidence
shows a stable shared contract.

Absence of these abstractions is not a 1.0 blocker.

## 9. Proposed 1.0 release gate

A 1.0 release candidate should require:

1. all normal CI/release artifact gates green;
2. no unresolved public API migration;
3. no unresolved durable schema migration;
4. all supported persistence adapters pass conformance;
5. restart/hardening suites green;
6. release upgrade test from the previous supported minor version;
7. completed 1.0 compatibility/release document;
8. no known defect that can corrupt durable semantic truth.

## Decision rule

Do not release 1.0 because the feature list looks long.

Release 1.0 when:

> the cost of preserving the documented contract is understood and accepted,
> and users can upgrade without guessing what durable truth means.
