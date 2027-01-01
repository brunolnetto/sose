# ADR-0025 — Canonicals as building blocks of domains and organizations

- **Status:** Proposed
- **Date:** 2027-01-01
- **Decision owners:** SOSE maintainers (direction decided by the maintainer on 2027-01-01; this record awaits acceptance)
- **Related PRD(s):** none
- **Related TRD(s):** none
- **Related issues:** #1091 (this ADR), #1075 (epic), #1092 (verify the matrix hypotheses), #1093 (embeddable canonicals), #1094 (canonical members), #1078/#1084 (organization declarations)
- **Related ADRs:** [ADR-0006](adr-0006-cross-domain-boundary-messages.md) (boundaries), [ADR-0007](adr-0007-versioned-scientific-freezes.md) (freezes), [ADR-0012](adr-0012-seeded-domain-workload-generation.md) (opt-in, canonical bytes), [ADR-0013](adr-0013-canonical-export-contract.md) (export evolution), [ADR-0017](adr-0017-chart-of-accounts-and-posting-contract.md) (shared contracts), [ADR-0021](adr-0021-package-import-rules.md) (import rules), [ADR-0023](adr-0023-olap-layer-outside-sose.md) (facts only)
- **Supersedes:** none
- **Superseded by:** none

## Context

The five canonicals in `src/sose/examples/canonical/` (producer_consumer, sleeping_barber,
dining_philosophers, readers_writers, job_shop) are whole `DomainDefinition`s of 120 to
200 lines over a shared `common.py`. Only the catalog and their own tests import them.
The matrix links the 31 domains to canonicals as `hypothesis_not_executable_registry`.

Their names are literals: the entity type `canonical_case`, the keys `("canonical", name)`,
the stores `buffer` and `completed_operations`, the resources `fork-{i}` and `machine-{i}`,
the action store `__canonical_actions__` with items `{canonical}:tick:{n}`. Their seeds
define stores only when the persistence holds none (`if not persistence.store_definitions()`),
and `seed_case` builds its own runtime. None of this survives being placed inside another
domain. They draw no randomness today. All five are in the #702 canonical byte-identity
baseline (`tests/fixtures/canonical_byte_identity/baseline.json`).

On 2027-01-01 the maintainer decided that canonicals may be used inside domains and as
members of organizations next to domains.

## Decision

### 1. The embedding API: a block factory

Each canonical module gains a factory, `<canonical>_block(prefix: str | None) -> CanonicalBlock`.
`CanonicalBlock` is a frozen dataclass in `sose/examples/canonical/blocks.py`:

| Field or method | Meaning |
|---|---|
| `kind` | The canonical, e.g. `"producer_consumer"`. |
| `namespace` | `Namespace(prefix)`. `name(local)` returns `local` when `prefix is None`, else `f"{prefix}__{local}"`. |
| `entity_types` | The namespaced `EntityType`s the host registers in its `build_runtime`. |
| `store_definitions`, `resource_definitions` | The namespaced stores and resources. |
| `config_model` | A `CanonicalBlockConfig` subclass: the mechanism's parameters only (`enabled`, `participants`, `capacity`, ...), never the grid (`start_at`, `tick_step`) or `random_seed`, which stay the host's. |
| `stream_scope` | `("canonical", kind)` standalone, `(prefix, kind)` embedded. Every draw the block ever makes uses a scoped counter stream under it. |
| `seed(persistence, context, config, *, owner_id)` | Defines the block's absent stores and resources by name and creates its case entity with the key `namespace.key(kind)`. It uses the host's context; it never builds a runtime. |
| `reconcile(persistence, engine, backend, config)` | One tick of the mechanism. It finds its case by its deterministic key, and binds its tick action in its own action store `name("actions")` (`__canonical_actions__` standalone). |
| `port(persistence, engine, backend)` | The typed operations a host drives: P/C `offer`/`take`, SB `arrive`/`serve`, DP `acquire_all`/`release_all`, RW `read`/`write`, JS `submit(job, route)`. |

**Prefix.** The prefix is the host config field that holds the block's config, so it is
read from code and not from a registry. It matches `[a-z][a-z0-9]*(_[a-z0-9]+)*`, so it has
no `__`. The host's `build_runtime` raises `ValueError` naming the field when a namespaced
name collides with a host name or with another block. Two canonicals, or one canonical
twice (`inbound_buffer`, `outbound_buffer`), therefore never collide.

**Delegation.** The host config holds `<prefix>: <Canonical>BlockConfig | None = None`,
an opt-in block, omitted when unset (the `test_domain_parameter_discovery` rule). When it
is set, the host:

- registers `block.entity_types` in `build_runtime`;
- calls `block.seed(...)` at the end of its own `seed`;
- in `reconcile_tick`, drives `block.port(...)` from its own steps and calls
  `block.reconcile(...)` once, at a fixed position documented in the host. The position is
  part of the host's determinism and never changes without a byte note (§5).

The block never reads host entities, and the host never writes the block's stores except
through the port. A config that would do nothing, such as a block with `enabled = False`
whose host also drives its port, is refused with an error naming the field.

### 2. Layer: the mechanism stays in `sose.examples.canonical`

`blocks.py` and the factories live in `sose.examples.canonical` (layer 16, reference
examples). The reasons:

- every consumer (the 31 reference domains, the declared organizations and their runner)
  is in `examples`. Domain → canonical is an intra-package import: no ADR-0021 edge, no
  baseline entry, no debt;
- the canonicals keep being built as a user would build them, through `sose.api`;
- moving them below `examples` means a new top-level package and edges from it to `core`
  and `domain`, for consumers that do not exist yet. Promotion stays possible (§6).

**The `import-rules` change.** None to the contracts, layers or baseline. #1093 rewords the
`why` of the `reference examples` layer in `import-rules.v1.json` to name the canonical
blocks (ADR-0025). It adds a module-level guard test, in the style of the BPMN isolation test:
`sose.examples.canonical` imports only `sose.api`, `sose.core`, `sose.domain`, `pydantic`,
`statemachine` and itself, and no other `sose.examples` module. This keeps a later move
below `examples` a move, not a cycle break.

### 3. Standalone canonicals are rebuilt on the factory, byte for byte

Each module's `definition` becomes `standalone_definition(<canonical>_block(None), <Config>)`.
With `prefix=None`, the namespace gives back every legacy literal listed under Context.
The standalone seed keeps its "define only on an empty persistence" check, which now sits
in the standalone wrapper and not in the block. `CanonicalConfig` becomes the block config
plus the grid and seed fields, with the same defaults and `runtime_mutable_fields`. The
synthetic drivers (`item-{i}`, `consumer-{i}`, ...) move into the wrapper and call the port.

Proof in #1093:

- `tests/unit/sose/examples/test_canonical_byte_identity.py` passes with the fixture
  untouched;
- a test compares the canonical export of all five against `origin/main`, except for
  `sose.commit`;
- the seed map shows no new stream for them.

### 4. A canonical as an organization member

A member is a `[[job]]` of a #1078 declaration whose `domain` is a canonical. It runs the
standalone definition with an opt-in `member` block: `member: MemberConfig | None = None`,
which names its ingress and egress contracts. The synthetic driver is then replaced by
boundary intake and egress. Admission is unchanged: the canonical is a catalog domain with
StateChart types.

- **Ingress.** The member consumes an existing contract unchanged. The contract file adds
  the canonical to `consumers`. The intake (`boundary_handoff.lease_delivery` and
  `consume_delivery`) claims a delivery only when the port accepts it, e.g. a free buffer
  slot. Otherwise the delivery stays pending in the boundary queue: that is the
  backpressure, durable and restart-safe.
- **Egress: a relay.** The member republishes a taken item under the same contract name
  and version, with the payload unchanged. The canonical joins the contract's `producers`
  (the #1077 form). The message id is deterministic over the contract, the member's
  owner-qualified identity (`source_identity(owner_id, source_message_id)`) and the source
  message, and goes through the shared `BoundaryIdentityConflict` check. The contract's
  `[wire]` points the downstream intake at the member job. The payload keeps naming the
  original producer's entities, so the referential check holds without new references.
  The member's export adds its own facts: the case, the store puts and gets, and the
  source and relayed message ids.
- **Scope.** The member does not throttle its producer. Producer-side refusal needs a
  reply contract, which is left to the compensation ADR (#1052).

**Vocabulary** (inventory and matrix, both generated from code):

| Term | Where | Value |
|---|---|---|
| embedded canonical | inventory `domains[].embedded_canonicals` | `[{canonical, prefix}]`, read from the host `config_model` fields typed with a `CanonicalBlockConfig` subclass |
| canonical member | inventory `organizations[].canonical_members`, `counts.canonical_members` | `[{job, canonical, ingress, egress}]` from the declarations |
| binding status | matrix `canonical_binding_status` per hypothesis | `hypothesis_not_executable_registry`, then `verified`, `refuted` or `undetectable` (#1092), and `embedded` once an opt-in block exists in the host |
| member component | matrix `process_components[].kind` | `canonical_member` (the default, omitted, is `domain`) |

### 5. Byte policy for adoption

- The standalone canonicals keep their bytes (§3).
- Adoption by a domain is opt-in and per domain. The block config is `None` by default, so
  the host's canonical mode, the #702 baseline, golden digests and frozen evidence
  (ADR-0007) do not change. Each adoption is its own PR, with a CHANGELOG line, the
  seed-map entry (OPT_IN) and a SQLite restart test.
- Adoption targets only domains where #1092 classifies the hypothesis as `verified`, with
  the evidence showing that the mechanism is reimplemented.
- Replacing a host's own reimplementation by the block *by default* changes that host's
  canonical bytes. It is a separate maintainer decision: an explicit regeneration of the
  #702 baseline and, for an exported domain, a dataset evolution under ADR-0013 (a minor
  if only datasets or nullable columns are added, otherwise a major) with a semver note in
  the CHANGELOG. Frozen v1 evidence is never regenerated.
- Organizations without canonical members keep their bytes.

### 6. Guardrails

- No global clock, global transaction or super-StateChart (#495, #496, ADR-0006). A block
  is a set of entity types inside one domain and one owner. A member is one job among
  jobs, linked only by boundary messages.
- Never read another domain's store. The host reaches the block only through the port.
- Seeded, scoped draws only (§1 `stream_scope`). Restart equals a continuous run: all block
  state is durable, and tick actions are bound before side effects (`resolve_tick_action`).
- Facts only (ADR-0023). Backpressure appears as put, get and delivery times, not as a metric.
- The public API is unchanged. Exposing `CanonicalBlock` in `sose.api` for user packages is
  a later, additive decision. So is promotion to a package below `examples`: that is an
  ADR-0021 amendment, with a new layer between `organizational` and `api`.

## Decision drivers

- Reuse a verified mechanism instead of reimplementing it, without moving any existing byte.
- Names derived from code, with no hand-kept registry (ADR-0023 turns registries into validated data; #1084 keeps none).
- No new import edge while every consumer is a reference example.

## Consequences

### Positive

- One implementation per mechanism, tested once, embeddable any number of times.
- Organizations gain shared mechanisms (buffer, workshop, registry) between domains without
  editing either domain.
- The matrix hypotheses become verifiable facts.

### Negative / trade-offs

- The standalone modules become a block plus a wrapper: more indirection for a demo.
- A relay egress republishes another domain's contract name, so the envelope's producer
  and the contract's name prefix differ. The `producers` list makes this explicit.
- A user package cannot embed a block through the public API yet.

### Constraints introduced

- Block names are `{prefix}__{local}`, and `__` is reserved for them.
- A block's position in the host tick is frozen once the host exports with it.

## Alternatives considered

### Migrate all domains onto the canonicals

This was rejected. It would change the canonical bytes of up to 31 domains at once, before
#1092 shows which hypotheses hold. It would also force a baseline regeneration and
export majors with no per-domain review.

### A super-StateChart or an organization-level canonical runtime

This was rejected. A canonical that coordinates several domains' entities directly would
be a global transaction and a shared clock (#495, #496, ADR-0006). Members talk only
through boundary messages.

### A new top-level `sose.mechanisms` package now

This was viable, and it is the promotion target. It was rejected for now: new edges and a
layer change, with no consumer outside `examples`.

### An envelope egress contract per canonical (`producer_consumer.item_released`)

This was rejected. Every downstream domain would need a new opt-in intake, and the
references inside the payload would need new `[[reference]]` entries.

### Host subclasses the canonical's `DomainDefinition`

This was rejected. A domain has one definition. Composition by delegation keeps the
host's definition its own, and allows several blocks.

## Compatibility and migration

Nothing changes until #1093 and #1094 land. After them, the canonical bytes, the host
bytes, the organization bytes and the public API are all unchanged unless a block or a
member is configured. The matrix gains values, and no existing value changes meaning.

## Verification

- #1093: the #702 byte identity of the five canonicals, an export comparison against main,
  the import guard test, a collision test (two canonicals, and one canonical twice), a
  pilot host with a SQLite restart test and an `embedded_canonicals` inventory entry.
- #1094: static admission of an organization with a member, the relay pilot end to end
  with restart equivalence and visible waiting in the exported facts, 0 dangling
  references, and byte identity of the organizations without members.
- #1092: the generated classification and its regeneration test.

## References

- `src/sose/examples/canonical/`, `src/sose/examples/boundary_handoff.py`,
  `src/sose/composition/organization.py`, PR #1084 (declaration format).
- `docs/architecture/canonical-domain-organization-matrix.v1.json`,
  `docs/architecture/organization-inventory.v1.json`.

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
