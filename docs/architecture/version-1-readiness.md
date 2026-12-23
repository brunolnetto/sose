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

### §4 status (#971, assessed 2026-12-22)

| Criterion | Status | Evidence |
|---|---|---|
| Wheel and sdist build on every change | met | The `distribution` job in `.github/workflows/ci.yml` runs `python -m build` on every pull request and every push to `main`, and is a required check in the `main: CI required` ruleset. |
| The built wheel installs in a clean environment | met | The same job installs `dist/*.whl` into a fresh venv, runs `pip check`, checks `importlib.metadata.version("sose") == sose.__version__` from outside the checkout and runs `sose --help`. `.github/workflows/release.yml` repeats this on every `v*` tag. |
| Supported Python versions are explicit | met | `requires-python = ">=3.12"` plus 3.12, 3.13 and 3.14 classifiers in `pyproject.toml` (added by #971). Each is a required `pytest (Python X.Y)` check. 3.15 runs in the matrix but is not required yet (#942). `test_supported_python_versions_are_explicit_and_tested` fails if a classifier is not in the CI matrix or the floor drifts from `requires-python`. |
| Release-candidate metadata, tag and release-note checks are automated | met | `release.yml` runs `scripts/check_release_candidate.py --tag` (version consistency, tag = `v<version>`, `docs/releases/v<version>.md` present and, since #971, a `## <version>` CHANGELOG section), then the clean-install smoke and the upgrade gate `scripts/check_release_upgrade.py` from the previous minor. Tests: `tests/e2e/sose/core/test_release_candidate_contract.py`. `test_release_workflow_upgrade_gate_targets_the_previous_minor` fails a version bump that leaves `PREVIOUS_MINOR_REF` stale. |
| Published tags and artifacts are immutable | **gap** | Policy only: [release policy](../releases/release-policy.md) says "Published release artifacts and release tags are immutable". Nothing enforces it. The only ruleset (`main: CI required`) targets the default branch; no tag ruleset protects `v*`. The repository's immutable-releases setting is disabled. Tags v0.9.0–v0.13.0 have no GitHub Release; release artifacts exist only as 30-day workflow artifacts, and nothing is published to a package index. |
| Changelog and release closure documents describe actual behaviour | met | `docs/releases/v0.9.0.md`–`v0.13.0.md` and the matching `CHANGELOG.md` sections, reviewed in each release PR (#648, #653, #660, #664, #674). Deviations were recorded rather than hidden, e.g. the #634 removal deferred from 0.10 to 0.11. Accuracy is a review property; only presence is checked mechanically. |
| Two consecutive release cycles used the same discipline | met | Five consecutive minors (0.9.0–0.13.0, 2026-11-18 to 2026-11-21) each went through a `release/X.Y.0` PR and a green `Release candidate` run on the tag (runs 44424238313, 44505358654, 44744694679, 44795460190, 44938514417). |

Gap issue [#984](https://github.com/brunolnetto/sose/issues/984): "Enforce immutable release tags: add a `v*` tag ruleset (no update or
deletion) and enable immutable releases". Until a release publishes wheels to an index
or a GitHub Release, the artifact half of this criterion can be waived. The tag half
cannot.

## 5. Diagnostics and operability

Required evidence:

- users can inspect durable recovery position and subsystem ownership;
- consistency problems have stable machine-readable issue codes;
- support/debug guidance does not require backend-private state;
- common recovery failures have documented diagnostic paths;
- telemetry integrations, if added, observe rather than own semantic truth.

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
