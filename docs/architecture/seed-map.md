# Seed map: which draws each domain consumes

Issue #943, part 1 of 4. This page answers "which random draws affect constituent
X". It is generated from execution, never written by hand. The machine-readable
source is [`seed-map.v1.json`](seed-map.v1.json); the section between the generated
markers below is rendered from it. `tests/unit/sose/architecture/test_seed_map.py`
regenerates the map and fails, with the domains and keys that changed, when a domain
starts or stops consuming a stream, mechanism or entity type.

## How the map is made

- `tests/support/seed_map.py` installs `DrawRecorder`, a test-only wrapper around
  both RNG models (`CounterRandomSource` and the legacy `RandomSource` path of
  `draw_uniform`). Each wrapped call returns the original value untouched and records
  the draw's root seed, RNG model, stream, mechanism and the **type** of the keyed
  entity, never its id, so the map does not move when ids do.
- Every domain of `builtin_catalog` and `metric_domain_catalog` is run:
  - **canonical**: the reference run of the #702 canonical byte-identity harness
    (default configuration, 12 triggers, `MemoryPersistence`), at its full horizon;
  - **workload**: for domains with workload support, a Poisson workload shortened for
    CI (2 arrivals per hour, at most 12 cases within 24 hours, 6 triggers). The spec
    declares no case attributes, so `attribute:*` draws are not exercised; a rarely
    taken branch beyond this horizon would be missing too;
  - **opt-in**: for features that draw only when configured (`OPT_IN`), one more
    workload run with that configuration;
  - **chain**: for features that run only in a chain of jobs on one persistence
    (`COMPOSED`, #1025 and #1026), one run of the chain (#1026 at a shortened cut
    of 18 triggers, #1025 at its 30-trigger example cut, where an order is split).
    The domain's run keeps only the draws of its own streams
    (`<domain>/...`); the other domains' draws belong to their own runs.
- Numeric mechanism segments (decision visit counters, item indices) are folded to
  `<n>`, so `decision:browse:3` is recorded as `decision:browse:<n>`.
- The recorder changes no bytes: each recorded `builtin_catalog` canonical run must
  still match its #702 baseline digest, and every other recorded run (metric catalog,
  workload, opt-in, chain) must persist exactly what the same run persists unrecorded.
- Only draws routed through `CounterRandomSource` or `draw_uniform` are seen; no
  `sose` module calls the legacy `RandomSource.for_scope` directly today.
- Root seed source: `domain_default` is the domain config's `random_seed` default;
  `derived` any other root seed. Reference runs pass no seed in their config.

## Reading the map

- A canonical run with no draws is fully deterministic at the default
  configuration: none of today's catalog jobs fires a probabilistic StateChart
  transition (`transition` / `statechart-transition`) or registers a scenario
  (`scenario-activation`) in canonical mode, and the workload runs draw only from
  `workload/arrivals` (arrivals, attributes and decision points). The StateChart and
  scenario draw sites are exercised today by Fleet's standalone scenarios and by tests.
- Workload draws are keyed by `(domain, case index)`, so two domains that share a
  root seed still draw independently. The same domain run twice with the same seed,
  for example for two owners, draws the same values; this is intended (#966, below).
- Not mapped yet: Fleet (draws outside `SimulationJob`) and the `sose.organizational`
  reference experiments; see the last table.

## Regenerate

After a change that intentionally starts or stops consuming a draw:

```bash
python -c "from tests.support.seed_map import write; write()"
```

Review the JSON diff with the change; never regenerate only to make the test pass.

## Seed manifest and parent digest (part 4)

Randomness flows top-down; evidence flows bottom-up. A seed manifest records the
seeds a run **actually used**, for provenance. It never feeds a draw, never changes
a persisted row and is not part of the #702 canonical export: it is an opt-in
report.

- `sose.core.seed_manifest` (pure, imports only `sose.core.encoding`):
  `ComponentSeedManifest(component_id, domain, seed, source, config_fingerprint)`
  for one run, and `ParentSeedManifest(parent_id, children, root_seed=None,
  root_source=None)` for an organization or composition.
- `sose.jobs.seed_manifest` builds them from runs: `job_seed_manifest(job)` reads an
  initialized `SimulationJob`'s checkpointed config, `config_seed_manifest(...)`
  works from a validated `DomainConfig`, `composition_seed_manifest(parent_id, jobs)`
  composes a parent, and `write_seed_manifest(manifest, directory)` writes
  `seed-manifest.json` next to other run outputs.
- `source` is `domain_default` when `random_seed` equals the config model's default,
  `explicit` when the configuration set another value (the source is read from
  the value: an explicit `random_seed` equal to the default is recorded as
  `domain_default`, because the checkpointed config stores every field), and `derived` for a seed
  derived from a parent root seed (part 2, below): a child is `derived` when it ran
  on the seed its organization root derived for it. A parent built with a root seed
  records it as `root_seed` with `root_source` `explicit`; without one both stay
  `None`, so the parent encoding, and the golden digests, are exactly as before.
- `config_fingerprint` is `sha256:<hex>` of `encode_deterministic_parts(config)`
  over `model_dump(mode="json")`; mappings are encoded sorted by key, so field order
  does not matter. A config change with the same seed changes the digest too.

**Encoding.** Both digests are `sha256:` followed by the hex SHA-256 of
`encode_deterministic_parts` output (type-tagged and length-prefixed); seeds are
never summed or XOR-ed.

| Digest | Encoded parts, in order |
|---|---|
| component | `"sose.seed-manifest.component"`, `1`, `component_id`, `domain`, `seed`, `source`, `config_fingerprint` (or `None`) |
| parent | `"sose.seed-manifest.parent"`, `1`, `parent_id`, `root_seed`, `root_source`, `{component_id: component digest}` |

The children enter the parent as a mapping, which the encoder sorts by encoded key,
so the parent digest does not depend on child order; component ids must be unique.
Changing any child's seed, source, domain or config changes its digest and therefore
the parent's. `tests/unit/sose/core/test_seed_manifest_digest.py` pins this encoding with
golden digests for fixed inputs.

## Organization root seed (part 2, #965)

Opt-in. A composition of attested component jobs takes one optional root seed, and
each component derives its own:

```python
organization_component_seed(root_seed, organization_id, component_id)
    == scoped_seed(root_seed, organization_id, component_id) & (2**63 - 1)
```

The mask (`MAX_DERIVED_SEED`) keeps every derived seed within the tightest
`random_seed` bound of any domain config, Fleet's `0 <= random_seed <= 2**63 - 1`;
no other domain config bounds it more tightly. `scoped_seed` and its other uses are
unchanged.

- `build_attested_component_jobs(..., root_seed=None)` stores the derived seed on
  each `AttestedComponentJob` (`seed`), and `AttestedComponentJob.initialize(config)`
  adds it as `random_seed` unless the config sets `random_seed` itself. An explicit
  seed wins and the manifest records it as `explicit`, as for a common-random-numbers
  override.
- The derivation is a name path, never arithmetic over seeds, so it is local: adding,
  removing or renaming a component changes no sibling's seed. The same root gives the
  same organization run; another root varies every component.
- `composition_seed_manifest(parent_id, jobs, root_seed=...)` records the root and
  checks each attested job against the seed derived for its component.
- **Without a root seed nothing changes** (#702): `seed` is `None`, configs pass
  through untouched, every component keeps its domain's default `random_seed`, and
  the persisted bytes and manifest digests are those of main.
  `MANIFEST_VERSION` stays `1`: the parent encoding already carried `root_seed` and
  `root_source` as `None`.
- Tests: `tests/unit/sose/core/test_organization_component_seed.py` (golden derived
  seeds), `tests/integration/sose/composition/test_organization_root_seed.py`, and a
  golden digest with a root in `tests/unit/sose/core/test_seed_manifest_digest.py`.

## The owner is not in the draw identity (part 3, #966)

Decision: option (b). A draw is keyed by root seed, stream, entity, mechanism and
index, never by owner, and the catalog domains' entity ids do not include the owner
either. Two owners running the same domain with the same seed therefore draw
**identical streams**: they are perfectly correlated. This keeps workload bytes
stable. Give them distinct seeds to separate them, for example two organizations
with different root seeds (part 2), since the organization id is in the derivation.
`tests/unit/sose/jobs/test_cross_owner_draw_correlation.py` demonstrates the
correlation and its separation by seed.

Reopen (a) if a use case needs divergence: adding the owner to the draw identity
would change the bytes of every workload run and needs a #702 decision and an ADR.

<!-- BEGIN GENERATED from seed-map.v1.json -->

## Summary

| Domain | Catalog | Default `random_seed` | Run | Root seed drawn (source) | RNG | Streams | Mechanisms | Draw keys |
|---|---|---|---|---|---|---|---|---|
| `airports` | builtin | 612 | canonical | — | — | — | 0 | 0 |
| `audit_capa_complaints` | metric | 738 | canonical | — | — | — | 0 | 0 |
| `audit_capa_complaints` | metric | 738 | workload | 738 (domain_default) | counter | `workload/arrivals` | 3 | 3 |
| `aviation` | builtin | 713 | canonical | — | — | — | 0 | 0 |
| `cards_payments` | builtin | 168 | canonical | — | — | — | 0 | 0 |
| `cards_payments` | builtin | 168 | payment_intake | 168 (domain_default) | counter | `cards_payments/payment_intake` | 1 | 1 |
| `construction` | builtin | 294 | canonical | — | — | — | 0 | 0 |
| `credit_loans` | builtin | 842 | canonical | — | — | — | 0 | 0 |
| `dining_philosophers` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `energy_utilities` | builtin | 1009 | canonical | — | — | — | 0 | 0 |
| `field_service` | builtin | 1223 | canonical | — | — | — | 0 | 0 |
| `hospitality` | builtin | 1319 | canonical | — | — | — | 0 | 0 |
| `hospitals` | builtin | 252 | canonical | — | — | — | 0 | 0 |
| `insurance` | builtin | 511 | canonical | — | — | — | 0 | 0 |
| `itsm` | builtin | 210 | canonical | — | — | — | 0 | 0 |
| `itsm` | builtin | 210 | workload | 210 (domain_default) | counter | `workload/arrivals` | 3 | 3 |
| `job_shop` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `logistics` | builtin | 126 | canonical | — | — | — | 0 | 0 |
| `logistics` | builtin | 126 | commerce_run | 9066751305644516414 (derived) | counter | `logistics/exception_spread`, `logistics/fulfillment_intake`, `logistics/recording_lag` | 28 | 28 |
| `logistics` | builtin | 126 | exception_spread | 126 (domain_default) | counter | `logistics/exception_spread`, `logistics/fulfillment_intake` | 14 | 14 |
| `logistics` | builtin | 126 | fulfillment_intake | 126 (domain_default) | counter | `logistics/fulfillment_intake` | 9 | 9 |
| `logistics` | builtin | 126 | recording_lag | 126 (domain_default) | counter | `logistics/exception_spread`, `logistics/fulfillment_intake`, `logistics/recording_lag` | 30 | 30 |
| `logistics` | builtin | 126 | route_exceptions | 126 (domain_default) | counter | `logistics/fulfillment_intake` | 12 | 12 |
| `manufacturing` | builtin | 84 | canonical | — | — | — | 0 | 0 |
| `manufacturing` | builtin | 84 | workload | 84 (domain_default) | counter | `workload/arrivals` | 4 | 4 |
| `marketing_funnel` | metric | 7331 | canonical | — | — | — | 0 | 0 |
| `marketing_funnel` | metric | 7331 | workload | 7331 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `mro` | builtin | 42 | canonical | — | — | — | 0 | 0 |
| `mro` | builtin | 42 | workload | 42 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `order_to_cash` | builtin | 336 | canonical | — | — | — | 0 | 0 |
| `order_to_cash` | builtin | 336 | card_billing | 336 (domain_default) | counter | `order_to_cash/card_billing` | 1 | 1 |
| `p2p` | builtin | 42 | canonical | — | — | — | 0 | 0 |
| `p2p` | builtin | 42 | material_intake | 42 (domain_default) | counter | `p2p/population` | 1 | 1 |
| `p2p` | builtin | 42 | population | 42 (domain_default) | counter | `p2p/population` | 1 | 1 |
| `producer_consumer` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `product_usage` | metric | 7311 | canonical | — | — | — | 0 | 0 |
| `product_usage` | metric | 7311 | subscription_intake | 7311 (domain_default) | counter | `product_usage/subscription_intake` | 2 | 2 |
| `product_usage` | metric | 7311 | workload | 7311 (domain_default) | counter | `workload/arrivals` | 3 | 3 |
| `readers_writers` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `record_to_report` | builtin | 420 | canonical | — | — | — | 0 | 0 |
| `sales_pipeline` | metric | 42 | canonical | — | — | — | 0 | 0 |
| `sales_pipeline` | metric | 42 | marketing_intake | 42 (domain_default) | counter | `sales_pipeline/marketing_intake` | 4 | 4 |
| `sales_pipeline` | metric | 42 | workload | 42 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `security_operations` | metric | 736 | canonical | — | — | — | 0 | 0 |
| `security_operations` | metric | 736 | workload | 736 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `sleeping_barber` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `software_delivery` | metric | 7351 | canonical | — | — | — | 0 | 0 |
| `software_delivery` | metric | 7351 | workload | 7351 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `storefront` | metric | 7371 | canonical | — | — | — | 0 | 0 |
| `storefront` | metric | 7371 | workload | 7371 (domain_default) | counter | `workload/arrivals` | 4 | 4 |
| `storefront` | metric | 7371 | workload_account_lifecycle | 7371 (domain_default) | counter | `storefront.accounts`, `workload/arrivals` | 21 | 21 |
| `storefront` | metric | 7371 | workload_accounts | 7371 (domain_default) | counter | `storefront.accounts`, `workload/arrivals` | 16 | 16 |
| `storefront` | metric | 7371 | workload_campaign_contacts | 7371 (domain_default) | counter | `workload/arrivals` | 10 | 10 |
| `storefront` | metric | 7371 | workload_item_returns | 7371 (domain_default) | counter | `workload/arrivals` | 16 | 16 |
| `subscription_saas` | builtin | 1531 | canonical | — | — | — | 0 | 0 |
| `subscription_saas` | builtin | 1531 | sales_intake | 1531 (domain_default) | counter | `subscription_saas/sales_intake` | 2 | 2 |
| `telecom` | builtin | 947 | canonical | — | — | — | 0 | 0 |
| `transit` | builtin | 1117 | canonical | — | — | — | 0 | 0 |
| `tutorial_job` | builtin | 1701 | canonical | — | — | — | 0 | 0 |
| `tutorial_job` | builtin | 1701 | workload | 1701 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `warehouse_fulfillment` | builtin | 1429 | canonical | — | — | — | 0 | 0 |
| `warehouse_fulfillment` | builtin | 1429 | network_intake | 1429 (domain_default) | counter | `warehouse_fulfillment/storefront_intake` | 4 | 4 |
| `warehouse_fulfillment` | builtin | 1429 | storefront_intake | 1429 (domain_default) | counter | `warehouse_fulfillment/storefront_intake` | 3 | 3 |
| `warehouse_fulfillment` | builtin | 1429 | workload | 1429 (domain_default) | counter | `workload/arrivals` | 2 | 2 |
| `warehouse_management` | builtin | 5505 | canonical | — | — | — | 0 | 0 |
| `warehouse_management` | builtin | 5505 | network | 5505 (domain_default) | counter | `warehouse_management/network` | 3 | 3 |
| `workforce_recruiting` | metric | 734 | canonical | — | — | — | 0 | 0 |
| `workforce_recruiting` | metric | 734 | workload | 734 (domain_default) | counter | `workload/arrivals` | 4 | 4 |

## Root seeds shared by several domains

| Root seed | Declared as default by | Drawn from by |
|---|---|---|
| 42 | `mro`, `p2p`, `sales_pipeline` | `mro`, `p2p`, `sales_pipeline` |
| 1701 | `dining_philosophers`, `job_shop`, `producer_consumer`, `readers_writers`, `sleeping_barber`, `tutorial_job` | — |

## Runs with no draws

Deterministic at the default configuration: `airports/canonical`, `audit_capa_complaints/canonical`, `aviation/canonical`, `cards_payments/canonical`, `construction/canonical`, `credit_loans/canonical`, `dining_philosophers/canonical`, `energy_utilities/canonical`, `field_service/canonical`, `hospitality/canonical`, `hospitals/canonical`, `insurance/canonical`, `itsm/canonical`, `job_shop/canonical`, `logistics/canonical`, `manufacturing/canonical`, `marketing_funnel/canonical`, `mro/canonical`, `order_to_cash/canonical`, `p2p/canonical`, `producer_consumer/canonical`, `product_usage/canonical`, `readers_writers/canonical`, `record_to_report/canonical`, `sales_pipeline/canonical`, `security_operations/canonical`, `sleeping_barber/canonical`, `software_delivery/canonical`, `storefront/canonical`, `subscription_saas/canonical`, `telecom/canonical`, `transit/canonical`, `tutorial_job/canonical`, `warehouse_fulfillment/canonical`, `warehouse_management/canonical`, `workforce_recruiting/canonical`.

## Draws per domain

Each row is one `(stream, mechanism, entity type)` key the run consumed.

### `audit_capa_complaints`

Default `random_seed` 738, declared in `sose.examples.audit_capa_complaints.config.AuditCapaComplaintsConfig`.

**workload** — root seed 738 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:action:<n>` | `workload-case` |
| `workload/arrivals` | `decision:verdict:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `cards_payments`

Default `random_seed` 168, declared in `sose.examples.cards_payments.config.CardsPaymentsConfig`.

**payment_intake** — root seed 168 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `cards_payments/payment_intake` | `authorization` | `card_payment` |

### `itsm`

Default `random_seed` 210, declared in `sose.examples.itsm.config.ITSMConfig`.

**workload** — root seed 210 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:closure:<n>` | `workload-case` |
| `workload/arrivals` | `decision:outcome:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `logistics`

Default `random_seed` 126, declared in `sose.examples.logistics.config.LogisticsConfig`.

**commerce_run** — root seed 9066751305644516414 (derived); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `logistics/exception_spread` | `spread:exception:<n>` | `logistics_delivery` |
| `logistics/exception_spread` | `spread_at:exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier_change` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay_length:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_at:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_reason:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `freight_delay` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `hub` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `last_mile_carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `leg:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `pickup_delay` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:carrier_handoff` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:delivered` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:hub_arrival` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:hub_departure` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:out_for_delivery` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:picked_up` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:spread:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:delivered` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:hub_arrival` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:hub_departure` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:out_for_delivery` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:spread:exception:<n>` | `logistics_delivery` |

**exception_spread** — root seed 126 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `logistics/exception_spread` | `spread:exception:<n>` | `logistics_delivery` |
| `logistics/exception_spread` | `spread_at:exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier_change` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay_length:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_at:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_reason:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `freight_delay` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `hub` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `last_mile_carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `leg:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `pickup_delay` | `logistics_delivery` |

**fulfillment_intake** — root seed 126 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `logistics/fulfillment_intake` | `carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier_change` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay_length:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `freight_delay` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `hub` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `last_mile_carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `leg:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `pickup_delay` | `logistics_delivery` |

**recording_lag** — root seed 126 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `logistics/exception_spread` | `spread:exception:<n>` | `logistics_delivery` |
| `logistics/exception_spread` | `spread_at:exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier_change` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay_length:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_at:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_reason:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `freight_delay` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `hub` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `last_mile_carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `leg:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `pickup_delay` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:carrier_handoff` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:delivered` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:hub_arrival` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:hub_departure` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:out_for_delivery` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:picked_up` | `logistics_delivery` |
| `logistics/recording_lag` | `lag:spread:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:carrier_handoff` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:delivered` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:exception:<n>` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:hub_arrival` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:hub_departure` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:out_for_delivery` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:picked_up` | `logistics_delivery` |
| `logistics/recording_lag` | `lag_length:spread:exception:<n>` | `logistics_delivery` |

**route_exceptions** — root seed 126 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `logistics/fulfillment_intake` | `carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `carrier_change` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `delay_length:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_at:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `exception_reason:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `freight_delay` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `hub` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `last_mile_carrier` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `leg:<n>` | `logistics_delivery` |
| `logistics/fulfillment_intake` | `pickup_delay` | `logistics_delivery` |

### `manufacturing`

Default `random_seed` 84, declared in `sose.examples.manufacturing.config.ManufacturingConfig`.

**workload** — root seed 84 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:inspection:<n>` | `workload-case` |
| `workload/arrivals` | `decision:release:<n>` | `workload-case` |
| `workload/arrivals` | `decision:setup:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `marketing_funnel`

Default `random_seed` 7331, declared in `sose.examples.marketing_funnel.config.MarketingFunnelConfig`.

**workload** — root seed 7331 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:conversion:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `mro`

Default `random_seed` 42, declared in `sose.examples.mro.config.MROConfig`.

**workload** — root seed 42 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:planning:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `order_to_cash`

Default `random_seed` 336, declared in `sose.examples.order_to_cash.config.OrderToCashConfig`.

**card_billing** — root seed 336 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `order_to_cash/card_billing` | `retry` | `o2c_payment_attempt` |

### `p2p`

Default `random_seed` 42, declared in `sose.examples.p2p.config.P2PConfig`.

**material_intake** — root seed 42 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `p2p/population` | `supplier` | `p2p_requisition` |

**population** — root seed 42 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `p2p/population` | `supplier` | `p2p_purchase_order` |

### `product_usage`

Default `random_seed` 7311, declared in `sose.examples.product_usage.config.ProductUsageConfig`.

**subscription_intake** — root seed 7311 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `product_usage/subscription_intake` | `active_day` | `product_entitled_use` |
| `product_usage/subscription_intake` | `uses` | `product_entitled_use` |

**workload** — root seed 7311 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:purchase:<n>` | `workload-case` |
| `workload/arrivals` | `feature:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `sales_pipeline`

Default `random_seed` 42, declared in `sose.examples.sales_pipeline.config.SalesPipelineConfig`.

**marketing_intake** — root seed 42 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `sales_pipeline/marketing_intake` | `amount` | `sales_inbound_opportunity` |
| `sales_pipeline/marketing_intake` | `decision_delay` | `sales_inbound_opportunity` |
| `sales_pipeline/marketing_intake` | `loss_reason` | `sales_inbound_opportunity` |
| `sales_pipeline/marketing_intake` | `outcome` | `sales_inbound_opportunity` |

**workload** — root seed 42 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:qualification:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `security_operations`

Default `random_seed` 736, declared in `sose.examples.security_operations.config.SecurityOperationsConfig`.

**workload** — root seed 736 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:alerting:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `software_delivery`

Default `random_seed` 7351, declared in `sose.examples.software_delivery.config.SoftwareDeliveryConfig`.

**workload** — root seed 7351 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:review:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `storefront`

Default `random_seed` 7371, declared in `sose.examples.storefront.config.StorefrontConfig`.

**workload** — root seed 7371 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:browse:<n>` | `workload-case` |
| `workload/arrivals` | `decision:cart:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |
| `workload/arrivals` | `sku:<n>` | `workload-case` |

**workload_account_lifecycle** — root seed 7371 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `storefront.accounts` | `birth_year` | `storefront_account` |
| `storefront.accounts` | `birth_year_missing` | `storefront_account` |
| `storefront.accounts` | `region` | `storefront_account` |
| `storefront.accounts` | `segment` | `storefront_account` |
| `workload/arrivals` | `account_closure` | `workload-case` |
| `workload/arrivals` | `account_link` | `workload-case` |
| `workload/arrivals` | `account_pick` | `workload-case` |
| `workload/arrivals` | `checkout_change` | `workload-case` |
| `workload/arrivals` | `checkout_change_kind` | `workload-case` |
| `workload/arrivals` | `checkout_change_value` | `workload-case` |
| `workload/arrivals` | `decision:after_purchase:<n>` | `workload-case` |
| `workload/arrivals` | `decision:authorization:<n>` | `workload-case` |
| `workload/arrivals` | `decision:browse:<n>` | `workload-case` |
| `workload/arrivals` | `decision:cart:<n>` | `workload-case` |
| `workload/arrivals` | `decision:pay:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |
| `workload/arrivals` | `profile_change` | `workload-case` |
| `workload/arrivals` | `profile_change_kind` | `workload-case` |
| `workload/arrivals` | `profile_change_value` | `workload-case` |
| `workload/arrivals` | `return_reason:<n>` | `workload-case` |
| `workload/arrivals` | `sku:<n>` | `workload-case` |

**workload_accounts** — root seed 7371 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `storefront.accounts` | `birth_year` | `storefront_account` |
| `storefront.accounts` | `birth_year_missing` | `storefront_account` |
| `storefront.accounts` | `region` | `storefront_account` |
| `storefront.accounts` | `segment` | `storefront_account` |
| `workload/arrivals` | `account_link` | `workload-case` |
| `workload/arrivals` | `account_pick` | `workload-case` |
| `workload/arrivals` | `decision:after_purchase:<n>` | `workload-case` |
| `workload/arrivals` | `decision:authorization:<n>` | `workload-case` |
| `workload/arrivals` | `decision:browse:<n>` | `workload-case` |
| `workload/arrivals` | `decision:cart:<n>` | `workload-case` |
| `workload/arrivals` | `decision:pay:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |
| `workload/arrivals` | `profile_change` | `workload-case` |
| `workload/arrivals` | `profile_change_kind` | `workload-case` |
| `workload/arrivals` | `profile_change_value` | `workload-case` |
| `workload/arrivals` | `sku:<n>` | `workload-case` |

**workload_campaign_contacts** — root seed 7371 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `contact_campaign:<n>` | `workload-case` |
| `workload/arrivals` | `contact_count` | `workload-case` |
| `workload/arrivals` | `contact_offset:<n>` | `workload-case` |
| `workload/arrivals` | `decision:after_purchase:<n>` | `workload-case` |
| `workload/arrivals` | `decision:authorization:<n>` | `workload-case` |
| `workload/arrivals` | `decision:browse:<n>` | `workload-case` |
| `workload/arrivals` | `decision:cart:<n>` | `workload-case` |
| `workload/arrivals` | `decision:pay:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |
| `workload/arrivals` | `sku:<n>` | `workload-case` |

**workload_item_returns** — root seed 7371 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:after_purchase:<n>` | `workload-case` |
| `workload/arrivals` | `decision:authorization:<n>` | `workload-case` |
| `workload/arrivals` | `decision:browse:<n>` | `workload-case` |
| `workload/arrivals` | `decision:cart:<n>` | `workload-case` |
| `workload/arrivals` | `decision:pay:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |
| `workload/arrivals` | `item_return_second` | `workload-case` |
| `workload/arrivals` | `promise_days` | `workload-case` |
| `workload/arrivals` | `promise_missing` | `workload-case` |
| `workload/arrivals` | `refund_partial:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `return_line:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `return_line_reason:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `return_pick:<n>` | `workload-case` |
| `workload/arrivals` | `return_quantity:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `return_reason_missing:<n>:<n>` | `workload-case` |
| `workload/arrivals` | `sku:<n>` | `workload-case` |

### `subscription_saas`

Default `random_seed` 1531, declared in `sose.examples.subscription_saas.config.SubscriptionSaaSConfig`.

**sales_intake** — root seed 1531 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `subscription_saas/sales_intake` | `churn` | `saas_inbound_subscription` |
| `subscription_saas/sales_intake` | `tenure` | `saas_inbound_subscription` |

### `tutorial_job`

Default `random_seed` 1701, declared in `sose.examples.tutorial_job.config.TutorialJobConfig`.

**workload** — root seed 1701 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:admission:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `warehouse_fulfillment`

Default `random_seed` 1429, declared in `sose.examples.warehouse_fulfillment.config.WarehouseFulfillmentConfig`.

**network_intake** — root seed 1429 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `warehouse_fulfillment/storefront_intake` | `backorder_delay` | `warehouse_storefront_order` |
| `warehouse_fulfillment/storefront_intake` | `first_part` | `warehouse_storefront_order` |
| `warehouse_fulfillment/storefront_intake` | `origin` | `warehouse_storefront_order` |
| `warehouse_fulfillment/storefront_intake` | `split` | `warehouse_storefront_order` |

**storefront_intake** — root seed 1429 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `warehouse_fulfillment/storefront_intake` | `backorder_delay` | `warehouse_storefront_order` |
| `warehouse_fulfillment/storefront_intake` | `first_part` | `warehouse_storefront_order` |
| `warehouse_fulfillment/storefront_intake` | `split` | `warehouse_storefront_order` |

**workload** — root seed 1429 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:confirmation:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

### `warehouse_management`

Default `random_seed` 5505, declared in `sose.examples.warehouse_management.config.WarehouseManagementConfig`.

**network** — root seed 5505 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `warehouse_management/network` | `adjustment` | `warehouse_stock_position` |
| `warehouse_management/network` | `adjustment_units` | `warehouse_stock_position` |
| `warehouse_management/network` | `lead_time` | `warehouse_replenishment` |

### `workforce_recruiting`

Default `random_seed` 734, declared in `sose.examples.workforce_recruiting.config.WorkforceRecruitingConfig`.

**workload** — root seed 734 (domain_default); RNG counter.

| Stream | Mechanism | Entity type |
|---|---|---|
| `workload/arrivals` | `decision:interview_attendance:<n>` | `workload-case` |
| `workload/arrivals` | `decision:offer_response:<n>` | `workload-case` |
| `workload/arrivals` | `decision:screening_outcome:<n>` | `workload-case` |
| `workload/arrivals` | `interarrival` | `workload-case` |

## Not mapped

| Constituent | Reason |
|---|---|
| `fleet_management` | not a catalog domain: its population, telemetry and anomaly generators draw from CounterRandomSource(config.seed) outside SimulationJob; its streams are declared in sose.examples.fleet_management (STREAMS) |
| `sose.organizational` | reference experiments, not catalog domains: per-replication seeds are scoped_seed(root_seed, crn_group, replication) and frozen by ADR-0007 gates |

<!-- END GENERATED -->
