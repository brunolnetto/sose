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

## Persistence compatibility in 1.x

### Supported persistence adapters

Maintainer decision of 2026-12-23 (#996). From 1.0 the supported persistence
adapters are `sqlite`, `sqlite_incremental` and `postgres`. A store that a supported
adapter wrote under a 1.x release opens in every later 1.x release, migrated on open
where its schema changed; breaking that needs a major version.

- `duckdb`, `ducklake` and `jsonl` are **experimental**: no promise on their storage
  format or conformance level. A minor release may change either, and a store one
  of them wrote need not open in a later release.
- `clickhouse` is an **experimental write-only mirror**: committed state is appended
  for analytics and never read back, so it is not a source of truth.
- `memory` is **in-process only**: nothing outlives the process.

The experimental tiers waive only the storage and conformance promise. Removing or
renaming an adapter class still follows the deprecation cycle
([ADR-0011](../architecture/decisions/adr-0011-deprecation-policy.md)) wherever it
is public API; `JSONLJournalPersistence`, for one, is
in the frozen `sose.api` surface.

The tier of each adapter is recorded in the
[persistence capability matrix](../architecture/persistence-capability-matrix.md#support-tiers),
whose test fails if a supported adapter has a guaranteed-but-untested cell.

### Legacy durable read paths

Maintainer decision of 2026-12-23 (#992). These paths stay for the whole of 1.x and
are removed no earlier than 2.0:

- `sose migrate-owners`, the offline conversion of unowned SOSE ≤ 0.8 SQLite state;
- the SQLite codec 1 stamp, which accepts a codec 1 owner-qualified snapshot and
  stamps it codec 2 on open;
- the schema migrations of the supported adapters (SQLite 1 → 2, SQLite incremental
  1 and 2 → 3, PostgreSQL 1 → 2), run once on open.

Removing one is a breaking change: it ships only in a major version, with the
migration tool and a release-note entry. Every path, its window and its guard test
are listed in [legacy durable read paths](../architecture/legacy-read-paths.md).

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

## Published GitHub Releases

A `v*` tag push publishes a GitHub Release for the tag (#984). The `publish` job of
`.github/workflows/release.yml` runs only after the `validate` job passed: version and
release-note checks, the build, the clean-install smoke and both upgrade gates. It
attaches the wheel and sdist that job built and validated, and takes the release body
from `docs/releases/vX.Y.Z.md`.

What the workflow enforces:

- **Tag only.** The job runs only when the ref is a `v*` tag. A `workflow_dispatch` on a
  branch (a branch proof) validates and stops; dispatched on a tag ref, it publishes.
- **Least privilege.** The workflow token is `contents: read`; only the `publish` job
  gets `contents: write`.
- **Draft, then publish.** The release is created as a draft, the wheel and sdist are
  uploaded to it, and only then is it published. Assets are never added to a published
  release: if the tag already has a published release, the job fails.
- **Resumable draft, no overwrite.** A draft left by a failed run is resumed: an asset
  already attached with the same name and size is skipped, a missing one is uploaded,
  and a same-name asset of a different size fails the job. Nothing passes `--clobber`.
- **Lookup errors fail.** Only a "release not found" answer leads to creating the
  release; any other error looking it up (authentication, network) fails the job.

`test_release_candidate_contract.py` checks these properties against `release.yml`.

What the repository settings enforce (applied 2026-12-24):

- **Tags.** The tag ruleset "release tags: immutable (v*)" (id 30425333) targets
  `refs/tags/v*` and blocks update, deletion and non-fast-forward, with no bypass
  actors. Creating a new tag is still allowed.
- **Releases.** GitHub immutable releases are enabled: once a release is published, its
  assets and tag cannot be changed, even by a token with `contents: write`.

The first release published under this workflow is the next `v*` tag. Releases for
the tags before it (v0.9.0–v0.14.0) are not backfilled; that optional step is out of
scope of #984.
