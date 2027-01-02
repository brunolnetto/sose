# ADR-0023 — OLAP outside SOSE: dbt and DuckDB read the canonical export through ODCS contracts

- **Status:** Accepted
- **Date:** 2026-12-24
- **Decision owners:** SOSE maintainers (decided by the maintainer on 2026-12-24)
- **Related PRD(s):** none
- **Related TRD(s):** [TRD-0008](../../technical/requirements/trd-0008-canonical-export-contract.md) (canonical export contract)
- **Related issues:** #704 (metric catalog derivation plan), #741 and #941 (unit economics), #753 (dataset bindings)
- **Related ADRs:** [ADR-0005](adr-0005-canonical-experiment-data-product.md) (canonical data product), [ADR-0013](adr-0013-canonical-export-contract.md) (canonical export), [ADR-0017](adr-0017-chart-of-accounts-and-posting-contract.md) (postings), [ADR-0011](adr-0011-deprecation-policy.md) (deprecation)
- **Supersedes:** none
- **Superseded by:** none

## Context

SOSE holds metric logic in two places, built on two different ideas.

1. **The canonical export** (ADR-0013, #751–#753) publishes datasets per run and cut:
   `entity`, `state_entry`, `resource_*` and `job_trigger`. It also publishes a
   bindings manifest that gives each column a semantic id, a value kind and a
   fidelity (`exact`, `assumed`, `proxy` or `missing`). Its registry says *"Metric
   formulas stay in the downstream catalog: nothing here computes or names a
   metric."* The downstream catalog is `meta_metrics`: 210 metrics in 15
   departments, from which dbt Semantic Layer definitions are generated
   ([metric-catalog-derivation.md](../metric-catalog-derivation.md)).
2. **`sose.unit_economics`** (#741, #960–#964) computes CAC, LTV, payback and revenue
   per employee inside SOSE. It reads the store through adapters and uses exact
   `Fraction` arithmetic. Each result carries a derivability status and an evidence
   class. Its metric definitions live in Python literals (`catalog.py`): a tuple of
   dataclasses built positionally, with assumptions held as string constants.

The second idea makes SOSE a semantic layer of its own, parallel to the downstream
catalog, so two definitions of "LTV" can drift. The registries are also Python
literals (`sose.export.semantics.SEMANTICS`, `unit_economics.catalog.METRICS`). Only
code that imports the package can read them. A data catalog, dbt or another language
cannot.

## Decision

1. **SOSE is the OLTP producer. OLAP lives in a separate repository.** A dbt project
   on DuckDB holds every metric model: staging, marts and the semantic layer for the
   catalog of over 200 metrics. SOSE has no dbt dependency and runs no dbt in its CI.
   SOSE computes no catalog metric in its product code. This narrows ADR-0005 without
   conflicting with it. ADR-0005 still owns the metrics surface of the canonical data
   product: its meaning, identity, versioning and relationships. Catalog formulas were already
   downstream (the bindings registry, #753); this ADR also moves the computation
   there.
2. **The interface is the canonical export, not the store.** dbt sources read the
   Hive-partitioned JSON Lines export (`sose_export/v1/run_id=…/next_tick=…/`), and
   only partitions committed by a `manifest.json`. The store's tables are internal:
   migrations change them (#993), and nothing outside SOSE reads them.
3. **Each exported dataset has an ODCS contract (Open Data Contract Standard v3).**
   - SOSE generates the contract from `manifest.json` and the bindings manifest. It
     is a derived artifact, like the bindings, and never a second schema source.
   - The OLAP repository declares its dbt sources and source tests from these
     contracts.
   - A contract change follows the export's schema evolution rules ([canonical-export-contract.md](../canonical-export-contract.md) §9): a
     new column is a minor, a changed meaning is a major.
4. **Every catalog metric is traceable to its source rows.** The OLAP repository
   proves the chain:

   metric → dbt model(s) → contracted source dataset(s) → column semantic id →
   SOSE row key (`run_id`, `entity_id`, …) → the committed record or event.

   - A metric may not read a column whose fidelity is `missing`.
   - A `proxy` or `assumed` input makes the metric at best a proxy, and the metric
     records which input made it so.
   - A metric whose inputs SOSE does not export stays *not derivable*. It is never
     zero-filled. The catalog lists it with the dataset it lacks.
5. **The export grows to carry the facts the catalog needs.** Unit economics already
   reads facts that no dataset exports: posting entries (ADR-0017) and the opt-in
   subscription events of #963. Each one becomes an export dataset kind, with its
   semantics and its ODCS contract, in its own issue. Each export manifest already
   carries its job's organization attestation (`run.organization`, contract §3).
   What #964 needs downstream is the join across exports: proof that the revenue
   job and the workforce job share one admitted organization. The issue for that
   join decides whether the manifest field is enough, or whether a dataset of
   attested components is needed.
   #1035 decided the manifest field is enough: contract section 3.1 states the
   join.
6. **`sose.unit_economics` becomes a test oracle.** The module is internal: it is not
   in `sose.api.__all__` and not an advanced surface (`public-api.md`), so moving it
   breaks no compatibility promise.
   - Its exact computations become the expected values for fixture exports. SOSE
     publishes those values with its export fixtures.
   - The OLAP repository's CI asserts that its dbt models reproduce them exactly.
   - Its definitions in `catalog.py` move to the OLAP repository as semantic-layer
     YAML.
   - The module moves out of product code (`src/sose`) into test support once the
     OLAP repository consumes the fixtures. Until then it stays where it is, with no
     new metrics.
7. **Registries become declarative data.** The meanings, value kinds and fidelities in
   `sose.export.semantics` move to a data file validated by a JSON Schema in CI. The
   Python module loads and checks that file and keeps the compatibility checks
   against the manifest. The ODCS contracts are generated from it.

## Consequences

- **One definition per metric,** in the semantic layer of the OLAP repository, with
  lineage down to SOSE rows.
- **SOSE's contract surface is the export:** its manifest, its bindings and the ODCS
  contracts. Store migrations stay internal.
- **Some metrics wait for export work.** Unit-economics metrics stay *not derivable*
  downstream until posting and subscription datasets are exported, and until the
  cross-export owner join of #964 is specified
  (decision 5; specified in contract section 3.1 by #1035).
- **Exactness is checked across repositories,** through published oracle values
  instead of a shared runtime. The OLAP repository pins the SOSE export contract
  version it reads.
- **The unit-economics design work is kept.** Its derivability rules (never
  zero-fill, an owner and provenance are required, a projection is never observed)
  become rules of the OLAP repository's tests.

## Follow-ups

- #1031: one ODCS v3 contract per exported dataset, generated from the manifest and
  the bindings (decision 3). See
  [dataset-bindings-manifest.md §7](../dataset-bindings-manifest.md#7-odcs-v3-contracts-1031).
- #1032: the semantic registry as JSON data files, one per dataset kind and schema
  major, validated by JSON Schemas in the tests (decision 7). See
  [dataset-bindings-manifest.md §1.1](../dataset-bindings-manifest.md#11-the-registry-files-1032-adr-0023-decision-7).

## Alternatives considered

- **dbt reads the store directly** (DuckDB `ATTACH` on SQLite, or `postgres_scanner`).
  This skips the export step but couples the OLAP layer to internal tables that
  migrations change. Lineage would stop at the table rather than at a contracted row
  key. Rejected.
- **The dbt project inside the SOSE repository.** Schema and model changes could
  share one pull request, but the OLTP and OLAP split would exist only by convention,
  and SOSE's dependencies and CI would grow. Rejected.
- **Keep `sose.unit_economics` as a parallel calculator.** This keeps two definitions
  that can diverge. Rejected.
- **Remove `sose.unit_economics` outright.** This is simpler, but it loses the
  cross-check of exact values. Rejected.
