# ADR-0025 — Canonicals as building blocks of domains and organizations

- **Status:** Accepted (maintainer, 2027-01-01)
- **Date:** 2027-01-01
- **Decision owners:** SOSE maintainers (direction decided and record accepted by the maintainer on 2027-01-01)
- **Related PRD(s):** none
- **Related TRD(s):** none
- **Related issues:** #1091 (this ADR), #1075 (epic), #1092 (verify the matrix hypotheses), #1093 (embeddable canonicals), #1094 (canonical members), #1078/#1084 (organization declarations), #1083 (producer-independent intake)
- **Related ADRs:** [ADR-0006](adr-0006-cross-domain-boundary-messages.md) (boundaries), [ADR-0007](adr-0007-versioned-scientific-freezes.md) (freezes), [ADR-0012](adr-0012-seeded-domain-workload-generation.md) (opt-in, canonical bytes), [ADR-0013](adr-0013-canonical-export-contract.md) (export evolution), [ADR-0017](adr-0017-chart-of-accounts-and-posting-contract.md) (owner-qualified identities), [ADR-0021](adr-0021-package-import-rules.md) (import rules), [ADR-0023](adr-0023-olap-layer-outside-sose.md) (facts only)
- **Supersedes:** none
- **Superseded by:** none

## Context

The five canonicals in `src/sose/examples/canonical/` (producer_consumer, sleeping_barber,
dining_philosophers, readers_writers, job_shop) are whole `DomainDefinition`s over a shared
`common.py`. Only the catalog and their own tests import them. The matrix links the 31
domains to them as `hypothesis_not_executable_registry`. All five are in the #702 byte-identity
baseline (`tests/fixtures/canonical_byte_identity/baseline.json`). They draw no randomness.

Their names are literals: the entity type `canonical_case`, the keys `("canonical", name)`, the
action store `__canonical_actions__` with items `{canonical}:tick:{n}`, the stores `buffer`,
`abandoned` and `completed_operations`, the resources `fork-{i}`, `machine-{i}`, `barber`,
`reader_slots` and `writer_gate`, and request and item ids such as `consumer-{i}`. A seed
defines its stores only on an empty persistence. `seed_case` builds its own context at
`ORIGIN` with the default `CanonicalConfig`, so `created_at` never follows `start_at`. None of
this survives being placed inside another domain.

On 2027-01-01 the maintainer decided that canonicals may be used inside domains and as members
of organizations next to domains.

## Decision

### 1. The embedding API: a block factory

Each canonical module gains `<canonical>_block(prefix: str | None) -> CanonicalBlock`, a frozen
dataclass in `sose/examples/canonical/blocks.py`:

| Field or method | Meaning |
|---|---|
| `kind`, `namespace` | The canonical, and `Namespace(prefix)`, which names every entity type, key, store, resource, request id, item id and action item. |
| `entity_types`, `store_definitions`, `resource_definitions` | What the host registers and defines. |
| `config_model` | A `CanonicalBlockConfig` subclass with the mechanism's parameters only (`participants`, `capacity`, ...), never the grid or `random_seed`, which stay the host's. |
| `stream_scope` | `("canonical", kind)` standalone, `(prefix, kind)` embedded. Every draw the block ever makes uses a scoped counter stream under it. |
| `seed(persistence, context, config, *, owner_id)` | Defines the block's stores and resources that are absent by name, and creates its case in `context`. |
| `reconcile(persistence, engine, backend, config)` | One tick. It finds its case by its deterministic key and binds its tick action before side effects (`resolve_tick_action`). |
| `port(persistence, engine, backend)` | The typed operations a host drives: P/C `offer`/`take`, SB `arrive`/`serve`, DP `acquire_all`/`release_all`, RW `read(key, holder, hold)`/`write(key, holder, hold)`/`granted`/`release` (keyed, see §3), JS `submit(job, route)`. |

**Names.** `Namespace(None)` holds an explicit table of the legacy literals listed above
(`actions` → `__canonical_actions__`, `case` → `canonical_case`, key `("canonical", kind)`, ...).
`Namespace(prefix)` gives `f"{prefix}__{local}"` and the key `(prefix, kind)`. A prefix matches
`[a-z][a-z0-9]*(_[a-z0-9]+)*`: it starts with a letter and holds no `__`. So no embedded name
can equal a legacy one, and `__` appears only as the separator. The prefix is the host config
field that holds the block's config, so it is read from code, not from a registry. The host's
`build_runtime` raises `ValueError` naming the field when a name collides with a host name or
another block. Two canonicals, or one canonical twice (`inbound_buffer`, `outbound_buffer`),
never collide.

**Delegation.** The host config holds `<prefix>: <Canonical>BlockConfig | None = None`, an
opt-in block, omitted when unset. When it is set, the host:

- registers `block.entity_types`;
- calls `block.seed(..., context=<host context>)` at the end of its own `seed`;
- drives `block.port(...)` from its own reconcile steps, and calls `block.reconcile(...)`
  once per tick, at a fixed position documented in the host.

The block never reads host entities, and the host reaches the block's stores only through the
port.

### 2. Layers: a pure mechanism, and member adapters beside it

Both parts stay in the top-level package `examples` (layer 16). Consumer → canonical imports are
therefore intra-package, and `examples` → `composition` already follows the target order and
is in the baseline. So `import-rules.v1.json` gets **no new pair, no contract change and no
layer change**. #1093 rewords the `why` of the `reference examples` layer to name both modules
(ADR-0025). Two module-level guard tests, in the style of the BPMN isolation test, enforce the
split inside `examples`:

- **`sose.examples.canonical`** is the pure mechanism. It imports only `sose.api`, `sose.core`,
  `sose.domain`, `pydantic`, `statemachine` and itself. It does not import `sose.composition`,
  `sose.persistence`, `boundary_handoff`, any other `sose.examples` module or
  `canonical_members`.
- **`sose.examples.canonical_members`** holds the organization adapters (§4). It may import
  `sose.examples.canonical`, `sose.examples.boundary_handoff`, `sose.composition` and
  everything `canonical` may import. Only the catalog and the organization declarations import it.

Moving the mechanism below `examples` stays possible (§6), and the guard keeps that a move.

### 3. Standalone canonicals are rebuilt on the factory, byte for byte

Each `definition` except `readers_writers` (see "Keyed mechanisms" below) becomes
`standalone_definition(<canonical>_block(None), <Config>)`. The
wrapper keeps three things from today:

- the empty-persistence store check;
- the synthetic drivers, which now call the port;
- `seed_case`'s own context at `ORIGIN` with the default config. The block's `seed` receives
  that context, not one built from the run config.

`CanonicalConfig` keeps its fields, defaults and `runtime_mutable_fields`. #1093 proves the
rebuild three ways: the #702 test passes with the fixture untouched, the five canonical exports
compare equal to `origin/main` (except `sose.commit`), and the seed map shows no new stream.

**Keyed mechanisms.** The readers/writers block guards one shared object per **key**, so a host
can lock, for example, one stock position per `(warehouse, sku)`. Its port is
`read(key, holder, hold)` / `write(key, holder, hold)` / `granted(request)` / `release(request)`,
and it takes a policy: `reader_preference`, `writer_preference` or `fifo`. A hold ends only by an
explicit `release`, which the host issues; the block never schedules work of its own, and grants
are decided by policy, in one transaction, from the durable request order, with no draws. Its lock and request
state are namespaced entities, not the two global resources of the standalone demonstration.
When a block's mechanism cannot reproduce its standalone canonical byte for byte, as with this
keyed lock, the standalone module stays unchanged and the block ships beside it. The standalone
bytes are then kept trivially, and the module records which block supersedes it for embedding.
The other four canonicals are rebuilt as above (#1093).

### 4. A canonical as an organization member

A member is a separate catalog domain in `canonical_members`, for example `bounded_buffer`
(`kind = "canonical_member"`) built on `producer_consumer_block`. It is an ordinary participant:
it consumes contracts and publishes its **own** contracts, caused by its own transitions. The
standalone canonicals do not change. A member entity `bounded_buffer_item` (`buffered` →
`released`) carries the source contract and message id, so the queueing is visible in the
exported facts. A job of it appears in a #1078 declaration like any job.

- **Ingress.** The member consumes the producer's contract as a normal consumer, through
  `due_deliveries`, `lease_delivery` and `consume_delivery`, with its source domain in its
  config. Routing uses what #1084 has: the contract file lists `bounded_buffer` in `consumers`
  and `[intake]`. Its `[wire]` entry is a `wire(producer, consumer, *, producer_id, consumer_id)`
  completer that fills the member's ingress config (producer domain and job). It is not a
  routing pointer. A publisher with a `destination` argument (`publish_shipments`) needs
  nothing more. A publisher with a fixed `DESTINATION` and `destination_argument = false`
  (`publish_releases`) gains an opt-in keyword `destination: str = DESTINATION`, and its
  contract file switches to `destination_argument = true`. The existing organizations then
  pass the old constant, so message ids and bytes stay the same. The contract keeps its single
  `producer`; no conversion to `producers`/`[source]` is needed.
- **Egress: `bounded_buffer.item_released` v1.** This is the member's own contract. The
  `release` transition of an item causes it, through `TransitionSource` and
  `publish_transitions`, so `_unpublished`'s identity check applies unchanged. The message id
  is `deterministic_id` over the member domain, `source_identity(owner_id, item_id)`, the
  contract and the destination. The payload holds the source contract, the source message id
  and the source payload verbatim.
- **Downstream.** A consumer accepts it through an opt-in intake variant, such as
  `buffered_intake: BufferedIntakeConfig | None = None`. The variant uses `consume_delivery`
  with `source_domain=None`, or `due_deliveries_from`, as merged in #1083. It unwraps the
  payload and calls the consumer's existing handler. The defaults of existing intakes do not
  change. `contracts/bounded_buffer.item_released.toml` restates, per consumer, the
  `[[reference]]`s of the source contract and adds the item's own references, so the check
  stays at 0 dangling.
- **Backpressure: credits.**
  - The member publishes `bounded_buffer.capacity_granted` v1 to its producer. The activation
    transition of the member's case causes one message granting `capacity` credits, and each
    item `release` causes one message granting 1 credit.
  - The producer has an opt-in mode, `credit_gate: CreditGateConfig | None = None`. In it, the
    producer consumes the grants into a durable credit balance, and it issues the transition
    that feeds its egress only while the balance is positive, decrementing in the same
    transaction.
  - The producer and the member form a loop, which #1084 admits (as it does for Warehouse
    Management ↔ P2P). A credit takes effect one trigger later.
  - With the mode off, the producer's bytes do not change.
  - The gate is feasible only for a producer whose egress transition is issued from reconcile,
    not pre-scheduled. #1094 picks such a pilot.
  - Without the gate, the honest guarantee is weaker: the buffer holds at most `capacity`
    items, the excess waits as pending deliveries upstream, and the producer is not throttled.
- **Limit.** Deliveries are addressed to a domain, so #1094 makes admission refuse two jobs of one member
  domain that consume the same contract.

**Vocabulary** (generated into the inventory and matrix):

| Term | Where | Value |
|---|---|---|
| embedded canonical | inventory `domains[].embedded_canonicals` | `[{canonical, prefix}]`, read from the host `config_model` fields typed with a `CanonicalBlockConfig` subclass |
| canonical member | inventory `organizations[].canonical_members`, `counts.canonical_members`; `domains[].kind = "canonical_member"` | `[{job, domain, canonical, ingress, egress, credit_gate}]` from the declarations |
| binding status | matrix `canonical_binding_status`, per hypothesis | `hypothesis_not_executable_registry`, then `verified`, `no_primitive` or `undetectable` (#1092), and `embedded` once a host has an opt-in block |
| member component | matrix `process_components[].kind` | `canonical_member` (omitted means `domain`) |

### 5. Byte and export policy

- The standalone canonicals keep their bytes (§3). A new member domain gets its own #702
  baseline entry, reviewed, and the other entries stay byte-equal.
- Adoption by a domain is opt-in and per domain. It targets only hypotheses that #1092 marks
  `verified`. Each adoption comes in its own PR with a CHANGELOG line, the seed-map OPT_IN entry
  and a SQLite restart test.
- **Datasets.** A configured block adds datasets to the host's export: `entity.<prefix>__<type>`,
  its `state_entry` rows and its resource or store records. The manifest and bindings pick them
  up like any entity type. The block's entity types declare their export attributes and one
  semantic kind file per canonical, shared by every prefix. Under ADR-0013 an export that gains
  only these datasets is a **minor**. The default export is unchanged, because the block is
  unset.
- Making a block a host's *default* changes its canonical bytes. That is a separate maintainer
  decision: an explicit #702 regeneration, an ADR-0013 minor or major, and a semver note in the
  CHANGELOG. Frozen evidence (ADR-0007) is never regenerated.
- Organizations without members, and producers and consumers without the opt-in modes, keep
  their bytes.

### 6. Guardrails

- No global clock, global transaction or super-StateChart (#495, #496, ADR-0006). A block lives
  inside one domain and one owner. A member is one job, linked only by boundary messages.
- No domain reads another domain's store.
- Draws are seeded and scoped only. Restart equals a continuous run: block, item, credit and
  delivery state is all durable.
- Facts only (ADR-0023): waiting shows as put, get, release and delivery times, not as metrics.
- The public API is unchanged. Exposing `CanonicalBlock` in `sose.api`, or moving the mechanism
  below `examples` (an ADR-0021 amendment), is a later, additive decision.

## Decision drivers

- Reuse a verified mechanism instead of reimplementing it, without moving any existing byte.
- Names read from code, with no hand-kept registry (ADR-0023, #1084).
- No new import pair while every consumer is a reference example.

## Consequences

### Positive

- One implementation per mechanism, embeddable any number of times.
- Organizations gain shared mechanisms between domains, with real flow control where the
  producer opts in.
- The matrix hypotheses become verifiable facts.

### Negative / trade-offs

- Four standalone modules become a block plus a wrapper; `readers_writers` stays as it is, beside its keyed block.
- A buffered link needs three opt-ins: a producer destination keyword (only for fixed-destination
  publishers), a downstream intake variant and, for flow control, a credit gate.
- One member domain per contract per organization, until destinations can name a job.

### Constraints introduced

- `__` in names is reserved for blocks. A block's position in the host tick is frozen once the
  host exports with it.

## Alternatives considered

- **Migrate all domains onto the canonicals.** This was rejected. It would change up to 31
  domains' canonical bytes at once, before #1092 shows which hypotheses hold.
- **A super-StateChart or an organization-level canonical runtime.** This was rejected. It would
  amount to a global transaction and a shared clock (#495, #496, ADR-0006).
- **A relay that republishes the source contract unchanged.** This was rejected. Intakes filter
  on one fixed `source_domain` (`warehouse_fulfillment/storefront_intake.py`), fixed-destination
  publishers cannot target the member, and `_unpublished` ties a message to a transition event,
  not to a consumed message.
- **A `member` mode inside the standalone canonicals.** This was rejected. It would pull
  boundary imports into the pure mechanism and put the standalone bytes at risk.
- **A new top-level `sose.mechanisms` package now.** This is the later promotion target. It adds
  pairs and a layer for no consumer outside `examples`.
- **The host subclasses the canonical's definition.** This was rejected. Delegation keeps one
  definition per host and allows several blocks.

## Compatibility and migration

Nothing changes until #1093 and #1094 land. After them, every existing byte and the public API
stay the same unless a block, a member or an opt-in mode is configured.

## Verification

- #1093: the #702 identity and an export comparison for the five canonicals, both guard tests, a
  collision test (two canonicals, and one twice), and a pilot host with a restart test, export
  bindings and an `embedded_canonicals` entry.
- #1094: static admission with a member; the pilot end to end with restart equivalence; item
  waiting in the facts, and fewer in-flight items with the credit gate than without; 0 dangling
  references; and byte identity of the organizations without members.
- #1092: the generated classification and its regeneration test.

## References

- `src/sose/examples/canonical/`, `src/sose/examples/boundary_handoff.py`,
  `src/sose/examples/storefront/release_handoff.py`,
  `src/sose/examples/warehouse_fulfillment/shipment_handoff.py`,
  `src/sose/composition/organization.py`, PR #1084.

## Notes

After status becomes **Accepted**, substantive changes to the recorded decision require a new ADR that supersedes this one. Lifecycle metadata such as `Status`, `Superseded by`, and reciprocal supersession links may still be updated.
