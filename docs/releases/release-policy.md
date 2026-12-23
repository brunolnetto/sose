# Release policy

## Purpose

SOSE uses releases to freeze a tested architectural contract.

Version numbers should not advance merely because several features merged. A
release is ready when its declared compatibility and durability gates are green.

## Versioning before 1.0

SOSE is pre-1.0.

- patch releases (`0.x.y`) are compatible bug fixes and documentation corrections;
- minor releases (`0.x.0`) may intentionally evolve public APIs, but every such
  change must be documented with migration guidance;
- removals of previously documented public surfaces require an explicit
  deprecation/migration note even before 1.0.

The goal of the 0.x line is to discover and stabilize the public contract. 1.0
will mean that the supported public API follows ordinary semantic-versioning
compatibility expectations.

## Adoption-oriented minor: 0.14 until 1.0

Maintainer decision, 2026-12-23 (#983): **0.14 is the adoption-oriented minor**
that 1.0 readiness §1 requires (`docs/architecture/version-1-readiness.md`).

From the v0.14.0 tag until 1.0, the public-API snapshot
(`docs/architecture/public-api.v1.json`) shows no removal and no incompatible
signature change against the v0.14.0 surface. Additions and compatible extensions
(new parameters or fields with defaults) are still allowed, and are reviewed as
compatibility changes.

This is enforced by
`tests/unit/sose/architecture/test_public_api_surface.py`. The frozen v0.14.0
surface is the `baseline` in `docs/architecture/public-api-adoption.v1.json`.
While `sose.__version__` is below 0.14, regenerating the snapshot also refreshes
that baseline, so at the tag it equals the v0.14.0 surface. From 0.14 on it is
frozen, and a removal or incompatible change fails unless it is listed under
`breaking_changes` with its reason. The release PR that bumps the version to
0.14.0 pins the baseline's sha256 in `ADOPTION_BASELINE_SHA256`
(`tests/support/public_api_surface.py`); from then on an edited baseline fails. Such an entry is an exception to this
decision: it needs the maintainer's sign-off and release-note migration guidance.
The deprecation rules above still apply on top.

At the end of 0.14, the snapshot diff since v0.14.0 is recorded as evidence in
version-1-readiness.md §1.

## Release artifacts

A release candidate should produce and validate:

1. source distribution;
2. wheel;
3. installation of the built wheel in a clean environment;
4. package metadata/version consistency;
5. test matrix for supported Python versions;
6. branch-coverage gate;
7. release note and changelog entry.

Publishing to an external package index is a separate, explicit action from
building and validating artifacts.

## Release documentation

For a version `X.Y.Z`:

- `CHANGELOG.md` records user-visible changes;
- `docs/releases/vX.Y.Z.md` records the completed milestone and compatibility
  contract;
- a pre-release plan may live at `docs/releases/vX.Y.Z-plan.md`, but must not
  claim incomplete gates are satisfied.

## Compatibility surfaces

Release notes must distinguish:

- **public** — documented for domain/integration authors and compatibility-relevant;
- **advanced** — supported but lower-level and more likely to evolve before 1.0;
- **internal** — implementation detail, no compatibility promise;
- **compatibility-only** — retained for older callers but not recommended for new
  code.

The canonical classification is maintained in
`docs/architecture/public-api.md` once that contract is introduced.

## Tagging gate

A release tag is created only after:

- CI is green at the release commit;
- built artifacts install and pass smoke validation;
- version metadata is consistent;
- release documentation describes the actual commit;
- no known release-blocking defect remains open.

## Roll-forward policy

SOSE prefers corrective roll-forward releases over rewriting published tags.
Published release artifacts and release tags are immutable.
