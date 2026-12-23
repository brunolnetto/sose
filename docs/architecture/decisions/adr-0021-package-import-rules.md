# ADR-0021 — Package import rules: hard contracts, a shrinking baseline and a target layer order

- **Status:** Accepted (2026-12-23, #1000)
- **Date:** 2026-12-22
- **Decision owners:** SOSE maintainers
- **Related PRD(s):** none
- **Related TRD(s):** none
- **Related issues:** #949, #1000 (acceptance), #978 (`Persistence` port)
- **Related ADRs:** [ADR-0010](adr-0010-codebase-quality-ratchet.md) (ratchet precedent), [ADR-0012](adr-0012-seeded-domain-workload-generation.md) (workload), [ADR-0020](adr-0020-bpmn-collaboration-modeling-profile.md) (BPMN modelling isolation)
- **Supersedes:** none
- **Superseded by:** none

## Context

`src/sose` has no package layering today. Counting every static import between top-level
packages (module- and function-level, absolute and relative), 19 packages form one
strongly connected component: accounting, api, backends, composition, core, domain,
examples, export, factories, forecast, jobs, organizational, persistence, probability,
scenarios, sinks, statecharts, survey and workload. Any of them can reach any other.
The kernel imports storage and builders (`core` → persistence, factories, scenarios),
storage imports the records of higher packages (`persistence` → composition, jobs, sinks),
and library code imports reference examples (`composition`, `jobs`, `organizational`,
`unit_economics` → examples).

Nothing stops a new edge from making this worse. The only import rules in force are
local: the BPMN isolation test (#922) and, in an open PR, a test that `workload` does not
import jobs, backends or persistence (#906).

## Decision

Package dependencies are governed by one committed, machine-readable file,
[`docs/architecture/import-rules.v1.json`](../import-rules.v1.json), checked by a
stdlib-only AST test in `tests/unit` (no new dependency, no workflow change):

- scanner: `tests/support/import_graph.py`;
- rules test: `tests/unit/sose/architecture/test_package_import_rules.py`;
- scanner self-test: `tests/unit/sose/architecture/test_import_graph_scanner.py`.

### 1. What an edge is

`A -> B` when a module of the top-level package (or loose module) `A` statically imports a
name under `sose.B`. Module-level and function-level imports both count, since a lazy
import is still a dependency. Imports inside `if TYPE_CHECKING:` are recorded as
**type_checking** edges: they never run, so they are not runtime edges, but they still
couple the packages, so they get their own baseline. A pair imported both ways is a
runtime edge only. Dynamic imports (`importlib.import_module` with a computed name, the
`sose._deprecation` re-export table) are out of scope.

### 2. Hard contracts

A contract holds for runtime and type_checking imports alike. Only rules that hold on
`main` today are contracts. Breaking one fails the test, and the baseline cannot excuse
it.

| Contract | Rule | Why |
|---|---|---|
| `modeling-imports-only-composition` | `modeling` imports only `composition` from SOSE. | ADR-0020: the modelling layer reads composition and nothing else. |
| `nothing-imports-modeling` | No package imports `modeling`. | ADR-0020: a diagram is never an input of execution. This is the package-level twin of `tests/unit/sose/bpmn/test_bpmn_module_isolation.py`, which stays because it checks dotted names. |
| `workload-stays-off-the-runtime` | `workload` does not import api, backends, composition, examples, jobs, persistence or any cli package. | ADR-0012: generation is pure and seeded. This is a superset of the #906 test, and compatible with it. |
| `cli-is-an-entry-point` | Only `cli`, `cli_commands`, `cli_recovery` and `cli_validation` import one another. | Entry points sit on top. |
| `testing-and-dsl-are-leaves` | No package imports `testing` or `dsl`. | They consume the library. The rule also forbids `testing` → `dsl`, which does not exist today and would tie the conformance harness to one authoring front end. If a harness needs it, exempt that one pair in the rules file (`except_sources`, or a narrower contract) in a reviewed PR. |
| `low-layers-stay-low` | `core`, `persistence`, `backends`, `probability`, `scenarios`, `statecharts` and `export` do not import api, examples, organizational, testing or any cli package. | Kernel and infrastructure never depend on examples, organization building blocks, the facade or tooling. |

All six candidate contracts hold today, so none was demoted to debt.

### 3. Baseline ratchet

`baseline.runtime` (126 edges) and `baseline.type_checking` (1 edge) list every current
direct edge. The test fails:

- on any edge that is not in the baseline. The message names the importing file and line;
- on any baseline entry whose edge no longer exists. The message tells the author to
  delete it.

So the baseline can only shrink. Removing an import and deleting its entry go in the
same PR.

Pairs alone would let debt grow silently: a second `core` → `persistence` import passes a
pair check. So for the runtime pairs that go **against the target order** (§5, §6),
`baseline.against_target_statements` also freezes the number of import statements per
pair and file (distinct lines; 18 pairs, 119 statements). The test fails:

- when a file has more statements than its count, or appears without one. The message
  names the file and every line of that pair in it;
- when a file has fewer statements than its count. The message says "lower the count to
  N", or "delete the entry" at zero.

So debt only shrinks too. Counting per file means moving lines within a file never
churns. Pairs that follow the target order keep pair-only tracking, so ordinary
refactors cause no churn. A test also checks that the counted pairs are exactly the
runtime baseline pairs against the target. When the layer order changes, the counts
change with it.

### 4. Adding a legitimate edge

A pair that **follows** the target layer order (below) is added to the baseline in the
same PR as the import. The PR description says why the dependency is right, and a
reviewer signs off on that hunk explicitly. A pair **against** the target order is debt,
and debt is frozen since acceptance (§7): such a pair, or a higher statement total for an
existing debt pair, is a maintainer decision that amends this ADR and raises the ceiling
in [`import-rules-ceiling.v1.json`](../import-rules-ceiling.v1.json), with a follow-up
issue to remove it. A changed **contract** is an
architectural change: it needs a new ADR or an amendment of this one.

### 5. Target layer order

Layers are listed lowest first. An edge follows the target when its target sits in a
**strictly lower** layer. Packages in the same layer stay independent. The order is data
(`layers` in the rules file). The test reports it but does not enforce it beyond the
baseline.

| # | Layer | Packages | Justification |
|---|---|---|---|
| 0 | foundation | `sose`, `_deprecation` | Version metadata and the deprecation shim. They import nothing. |
| 1 | kernel | `core` | Clock, identities, events, resources, randomness and the engine contract: the vocabulary every other package uses. |
| 2 | kernel ports | `backends`, `export` | The execution-backend port and the export column vocabulary. Each needs only the kernel. |
| 3 | entity model | `domain` | Entities, the registry, delivery and entity storage. An entity declares its export attributes. |
| 4 | models over entities | `accounting`, `probability`, `scenarios` | Pure models: chart of accounts and postings, seeded probability, scenario definitions. |
| 5 | lifecycles | `statecharts` | Entity lifecycles with probabilistic transitions. |
| 6 | builders | `factories` | Builders of entities, commands, events, schedules and statecharts. |
| 7 | persistence | `persistence` | Durable storage of everything below it. It must not know the records of higher packages. |
| 8 | sinks | `sinks` | Output sinks and the canonical export producer, fed from persistence. |
| 9 | forecast | `forecast` | Forecasts issued by a simulated planning step (ADR-0016). |
| 10 | workload | `workload` | Seeded workload generation (ADR-0012), which may consume forecasts. |
| 11 | jobs | `jobs` | Simulation jobs: they run the engine with persistence, sinks and workload. |
| 12 | composition | `composition` | Static organization composition and fail-closed admission (ADR-0008). |
| 13 | organization | `organizational` | Organization-level building blocks on top of composition. |
| 14 | analytics and modelling | `exogenous`, `modeling`, `survey`, `unit_economics` | Read-only projections, inputs and models over organization outputs. |
| 15 | public facade | `api` | The stable public API. |
| 16 | reference examples | `examples` | Reference domains and scenarios, built as a user would build them, through the facade. |
| 17 | tooling | `dsl`, `testing` | The authoring DSL and the conformance harness for user packages. |
| 18–21 | command line | `cli_validation` < `cli_recovery` < `cli_commands` < `cli` | The entry point and its helpers, in their existing import order. |

The direction of each mutual pair follows the semantics above. Where the semantics are
neutral, it follows the import-count majority on `main`: `persistence` → `core` 20 vs 8,
`persistence` → `domain` 9 vs 7, `jobs` → `persistence` 13 vs 4, `factories` →
`statecharts` 2 vs 1.

`core` is the exception. `core` → `domain` has 8 statements and `domain` → `core` only 4,
so the import-count majority would put `domain` below `core`. We keep `core` at the bottom
anyway, for three reasons:

- `domain` also imports persistence and export;
- every other package, `domain` included, imports `core`'s clock, identities, events and
  resources;
- most of `core`'s upward reach is wiring, not vocabulary. `core/context.py` and
  `core/engine.py` are the points where the simulation is assembled: `context.py` pulls in
  factories, probability and scenarios, and `engine.py` pulls in domain, persistence and
  scenarios. Together they hold 14 of `core`'s 29 upward statements. That code belongs a
  layer up, not the vocabulary below it.

### 6. Current debt: baseline edges against the target

18 of the 126 runtime edges (119 import statements) and the single type_checking edge go
against the order. If all of them were removed, the graph would be acyclic.

- **Kernel reaches up** (`core` wires the engine to everything): `core` → backends (5),
  domain (8), factories (5), persistence (8), probability (1), scenarios (2).
- **Storage knows higher records:** `persistence` → composition (10:
  bindings/effects/model), jobs (4: `jobs.model`), sinks (4: `sinks.model`); `sinks` →
  jobs (4: `jobs.model`).
- **Entity model reaches storage:** `domain` → persistence (7: `persistence.base`,
  `persistence.codec`); type_checking `domain` → workload (`workload.support`).
- **Library imports reference examples:** `composition` → examples (38), `jobs` → examples
  (5: `examples.catalog`), `organizational` → examples (8), `unit_economics` → examples (6).
- **Generators read organization ground truth:** `workload` → organizational (2) and
  `forecast` → organizational (1), both through `organizational.domain_reference_ground_truth`.
- **Sibling builders:** `statecharts` → factories (1: `factories.event`).

The usual fixes are to move a record or port down (`jobs.model`, `sinks.model`,
`composition.model` beside the storage that persists them), to invert through a port the
higher package implements, or to move a catalog out of `examples`. Each fix shrinks the
baseline in the same PR. Two items are larger pieces of work and should be planned as
such:

- **`core` wiring.** The realistic fix is to move the assembly in `core/context.py` and
  `core/engine.py` up a layer, above factories, scenarios and persistence, behind a
  context or engine builder. Six small PRs, one per `core` → X pair, would not do it,
  because the six pairs share these two wiring points. The rest of `core`'s upward
  statements (to `backends.base`, `persistence.base` and `domain.entity` from stores,
  preemption and receipts) are mostly port references.
- **`persistence` port.** `persistence`'s 18 upward statements (to composition 10, jobs 4,
  sinks 4) come from the records that the `Persistence` port in `persistence/base.py`
  declares. `base.py` imports `composition.bindings`, `composition.effects`,
  `composition.model`, `jobs.model` and `sinks.model`, and the in-memory adapter
  (`memory.py`, `memory_reads.py`, `memory_uow_boundary.py`) follows it. `persistence.base` is imported at 104 places outside `persistence`,
  so moving those records down is a coordinated change, not a small PR.

### 7. Acceptance: no mandatory removals, a frozen baseline

Maintainer decision, 2026-12-23 (#1000):

- This ADR is accepted.
- No debt edge (§6) must be removed before 1.0. Removing debt stays welcome, and each
  removal shrinks the baseline in the same PR.
- The baseline in `import-rules.v1.json` is frozen and may only shrink. Any new edge
  fails the gate, as before. A pair that follows the target order can still enter the
  baseline through the reviewer sign-off of §4. Debt cannot grow:
  [`import-rules-ceiling.v1.json`](../import-rules-ceiling.v1.json) records the debt at
  acceptance (the 18 runtime pairs against the target order with 119 statements in total,
  and the one `TYPE_CHECKING` pair `domain` → `workload`), and
  `test_baseline_only_shrinks_below_the_frozen_ceiling` fails when the baseline holds a
  pair against the target order outside it, or a debt pair with more statements in total
  than its ceiling. Statements may move between files of one pair.
- The `persistence` → composition, jobs and sinks edges are revisited with the #978
  capability split. If #978 makes the `Persistence` port public, those edges become part of
  the 1.0 contract and are decided there.

## Decision drivers

- Stop the cycle from growing before paying it down.
- Keep rules reviewable in one diff, with no new dependency (ADR-0010 precedent: ratchets
  live in committed baselines).
- Failure messages that name the file and line.

## Consequences

- A PR that adds an import between packages either edits the rules file, which makes the
  change visible in review, or fails `tests/unit`.
- Deleting the last import of an edge also requires deleting its baseline entry. That is
  intended friction: it records the progress.
- Contracts can only get stricter without a new decision.
- The layer order is part of the accepted decision. Changing it amends this ADR; the debt
  count follows it, and must not rise above the ceiling.

## Alternatives considered

- **import-linter:** expressive contracts, but a new dependency, and its layer contracts
  cannot express a ratchet over an existing cycle without many ignores.
- **ruff `flake8-tidy-imports` banned-api:** module-level bans only. It has no notion of
  package edges or a baseline.
- **Enforcing the layer order now:** 18 edges and 119 statements would fail at once, which
  is not reviewable in one PR.

## Verification

`PYTHONPATH=src:. python -m pytest tests/unit/sose/architecture`. The report test prints
the upward-edge and statement counts. Both failure modes of the debt-statement ratchet
(a count goes up, naming the file and line; a count goes down, asking for the lower
count) are tested on synthetic edges, and so is the frozen ceiling (a new pair or a higher
debt total fails; an allowed-direction pair and a move between files of one pair pass). The scanner is tested on synthetic trees: relative imports,
function-level imports, `TYPE_CHECKING`, `import sose.x.y as z`, root and loose modules.
