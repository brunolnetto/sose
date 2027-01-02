# Changelog

## Unreleased

### Added

- A digital service provider that runs end to end (#1079, part of #1075):
  `sose.examples.digital_service.DigitalServiceProvider` composes the Marketing funnel
  (usually in workload mode), Sales Pipeline, Subscription / SaaS and Product usage jobs
  by four ADR-0006 boundary contracts, each v1 with a deterministic identity, causation
  by the durable transition event, idempotent publication and consumption in one
  transaction: `marketing_funnel.lead_accepted` (an accepted lead opens a
  `sales_inbound_opportunity`, won or lost), `sales_pipeline.contract_won` (a win opens a
  `saas_inbound_subscription`, activated and possibly churned),
  `subscription_saas.subscription_activated` (a `product_entitlement` and its daily
  `product_entitled_use`) and `subscription_saas.subscription_churned` (the compensation:
  the entitlement is revoked and the use not yet recorded is withdrawn). Opt-in blocks
  `sales_pipeline.marketing_intake`, `subscription_saas.sales_intake` and
  `product_usage.subscription_intake`; unset, they are omitted and existing runs keep
  their bytes. New streams `sales_pipeline/marketing_intake`,
  `subscription_saas/sales_intake` and `product_usage/subscription_intake` (seed map runs
  of the digital chain). `check_digital_references` and `trace_leads` read only the
  exported entity rows: a lead is traced to an active subscription and its product use
  with 0 dangling references. Each message's `source_identity` is qualified by its
  publishing job (`<job>/<entity id>`, `boundary_handoff.source_identity`) and its payload
  names it (`source_owner_id`); causation and `produced_at` are the durable event's, so a
  re-publication after a restart is the same message and passes the identity-conflict
  check; each intake reads only its
  producer's (required `source_job_id`, set by the organization), so two providers on
  one store never read each other's messages, and the first message it cannot claim
  stops the pass. A churn revokes as of its `churned_at` (`revoked_at`); uses are
  booked one tick after their `used_at`, so no use after a churn is ever recorded.
  `boundary_handoff.consume_due` merges several contracts of one source in production
  order and consumes each delivery with `consume_delivery`; `due_deliveries` takes an
  optional `source_owner`; `consume_delivery` accepts a handler without announcements.
  Shared `boundary_intake.IntakeEffects`. The four contracts are declared
  (`organizations/contracts/`, with `[wire]` functions that set each intake's
  `source_job_id`) and `digital_service_provider` under `organizations/static/` admits
  statically; Subscription / SaaS publishes activations and churns by
  `publish_activations` and `publish_churns`, one declared boundary each. The organization
  matrix (1.3.0) adds the chain as the integrated organization `digital_service_chain`
  (runner `DigitalServiceProvider`, `COMPONENTS`): the inventory reports its boundary
  coverage `complete` and executable `end_to_end`; the `digital_service_provider` template,
  whose components are audited domains only, stays at `none`. Billing,
  posting and incidents into `itsm` are later links; see
  `docs/examples/digital-service/README.md`.
- Cross-export owner join (#1035, follow-up of ADR-0023 and #964): a downstream model
  can prove from exported data only that a revenue export (`order_to_cash`) and a
  workforce export (`workforce_recruiting`) belong to one admitted organization. The
  manifest's `run.organization` is enough, so no dataset kind or column is added and
  the contract version stays 1.3: the exports join when every run is attested, lives in
  one `run.store_namespace`, and shares organization, definition fingerprint and config
  epoch, with distinct jobs and components (contract section 3.1). The fingerprint, not
  the name, decides: two organizations with one name, a stale epoch or a partly
  re-attested organization do not join. `sose.export.shared_organization` (with
  `SharedOrganization` and `NotOneOrganization`) checks parsed manifests. Export bytes
  are unchanged.
- `sose organization-export --organization <id> (--profile <p> | --config f.toml) --output DIR`
  builds, admits, runs and exports any organization declared as data (#1078, part of #1075).
  Organizations, boundary contracts and domain references are TOML package data of
  `sose.examples.organizations` (`<id>.toml`, `contracts/<name>.toml`, `domains/<domain>.toml`),
  validated by `sose.examples.organization_run`; rules beyond plain references are small
  modules under `organizations/checks/`. A contract has one producer, several, or any
  (`producers = ["*"]`), each handing a producer-independent publisher its `source`; a
  reference may be typed by a discriminator column (`type_column`). The referential check is collected from each job's
  domain and each boundary's contract, in place of one hand-written commerce tuple. Static
  admission (declarations only, not audited process evidence) builds a static `OrganizationDefinition` (#495), matches every boundary to its contract's
  producer and consumer domains, and requires one trigger to tick every job and publish every
  boundary once. Commerce is the first declared organization: `sose commerce-export` is the same
  run and writes the same bytes (tiny and small profiles compared byte for byte, the producer
  commit aside). Opt-in; canonical mode is unchanged. Documented in
  `docs/getting-started/organization-export.md`.
  The shared contracts of #1077 are declared too: `p2p.material_requested` (producers
  `manufacturing` and `construction`, whose source is not declared yet), its
  `p2p.material_received` and `p2p.material_declined` outcomes, `mro.maintenance_*`,
  `ledger.postable_fact` and `billing.payment_requested` (any producer, Order to Cash's
  sources in `organizations/checks/finance.py`) and `billing.payment_outcome`. Their
  references and rules (typed requisition, work order, journal and payment references,
  the material settlement rule) move from the commerce check into those declarations.
  `industrial_manufacturer`, `airport_ecosystem` and `trading_company` of the
  organization inventory are declared under `organizations/static/` and admit
  statically (they do not run); the procured plant, maintained fleet and finance tests
  check their exports through them. A contract with `producers` and no `[source]`, and
  a job id that shadows a model attribute (`mro`), are refused. Admission compares every boundary
  contract's name and version with its publisher's module constants and with the
  `(name, version)` key its consumer's intake reads (a contract's new `[consume]`), and a
  test runs P2P's receipt and decline publishers, which share a module, to check the
  contract each emits. Record to Report's declared StateChart types include `IntakePeriodChart`.
- Code verification of the matrix's canonical hypotheses (#1092, part of #1075; ADR
  issue #1091). `tests/support/canonical_hypotheses.py` reads each domain package's
  resources, stores and their use with `ast`: `ResourceDefinition`, `StoreDefinition`,
  request sites (request wrappers included, resolved by position or keyword), put/get,
  `resources.release`/`withdraw` and `resources.cancel_pending` (the receiver is checked,
  so `scheduler.cancel_pending` timers do not count), hold-and-wait, and call-order
  traces for job-shop precedence. It classifies every `canonical_pattern_hypotheses`
  entry of the 31 domains as `verified`, `undetectable` (part of the shape) or
  `no_primitive` (none of the SOSE primitives; a hand-rolled mechanism is not refuted),
  with its evidence: 14 verified, 7 plausible, 34 undetectable, 38 no_primitive, and 5
  unhypothesised mechanisms verified (3 more plausible). `plausible` is job_shop's
  serial-stage form (a script or dispatcher fixes the order; the release need not be the
  same entity's): it is listed apart and is never an adoption candidate. Adoption
  candidates per canonical: producer_consumer in airports, aviation, construction,
  field_service, hospitals, insurance, itsm, manufacturing, mro and p2p; sleeping_barber
  in hospitals, insurance, itsm and logistics; dining_philosophers in construction,
  hospitals, manufacturing and mro; readers_writers in none; job_shop (routed
  operations past a completion check on the job key, outside tick dispatchers and
  `run_*` scripts) in warehouse_fulfillment. Plausible job_shop: cards_payments,
  construction, hospitals, itsm, logistics, manufacturing, mro, p2p, record_to_report
  and workforce_recruiting. The five
  canonicals are the calibration: each verifies its own mechanism and no other, not even
  as plausible. The
  result is generated data, `docs/architecture/canonical-hypotheses.v1.json`, rendered
  in `docs/architecture/canonical-hypotheses.md`, guarded by a byte-for-byte
  regeneration test. The matrix hypotheses are unchanged; no runtime or export bytes
  change.
- ADR-0025 (Accepted, #1091, part of #1075): canonicals become building blocks of
  domains (an opt-in, namespaced block factory) and members of organizations (a member
  domain with its own egress contract and credit-based backpressure, in the #1078 format). No code or byte change yet.
- Typed boundaries to two shared domains: postings to Record to Report and card
  billing through Cards & Payments (#1077, part of #1075). Two shared contracts, each
  consumed whatever domain produced it (the shared `boundary_handoff.due_deliveries`
  and `consume_delivery` take `source_domain=None` for any producer):
  - `ledger.postable_fact` v1 (`sose.examples.record_to_report.postable_fact`): a
    producer declares a `PostableSource` and publishes each transition with an
    ADR-0017 source effect (integer `amount_minor`, null when unrecorded). Opt-in
    `posting_intake: {}` in Record to Report opens the period of the fact's UTC month
    (`accounting_period`, `pending` -> `open`), journals each fact as a
    `journal_entry` in that period and posts it under `sose.reference` into the
    durable posting ledger behind the `R2RPeriodGate`, in the consumption
    transaction; a fact it cannot post is `rejected` with `rejection_reason`
    (`unmapped`, `unavailable`, `conflict`, `period_closed`, `invalid`). The posting
    entry keeps the producer's owner, so `posting_entry` is exported with the
    producer's run and the journal's `posting_entry_id` joins them.
  - `billing.payment_requested` / `billing.payment_outcome` v1
    (`sose.examples.cards_payments.payment_contract`): opt-in `payment_intake`
    (`decline_probability`) in Cards & Payments creates the requested
    `card_payment` and authorizes or declines it (new stream
    `cards_payments/payment_intake`, seed map run `cards_payments/payment_intake`);
    the outcome goes back to the requesting domain. Opt-in `card_billing`
    (`max_attempts`, `retry_after_min`, `retry_after_max`) in Order to Cash pays the
    due receivable by card, one `o2c_payment_attempt` at a time: an authorization
    collects it; a decline requests the next attempt at a seeded retry instant (new
    stream `order_to_cash/card_billing`, seed map run `order_to_cash/card_billing`);
    after the last decline the receivable is overdue and the canonical collection
    case opens (Order to Cash models no write-off).
  - Message identities of the shared contracts are owner-qualified
    (`boundary_handoff.source_identity`), and the shared egress raises
    `BoundaryIdentityConflict` when an identity is already held by a message of
    another cause or instant, instead of skipping it; the five commerce contracts
    keep their bytes (tiny commerce export identical). The period rule reuses
    `exogenous.periods.period_of`, a new `examples -> exogenous` import pair in the
    ADR-0021 baseline.
  - In the organization inventory (#1076) each contract names its first producer
    and consumer (`SOURCE_DOMAIN`, `DESTINATION`); the outcome contract moves to
    its own module, `sose.examples.cards_payments.payment_outcome`.
    `trading_company` goes from `partial` to `complete` boundary coverage (its
    missing cards_payments -> order_to_cash and order_to_cash -> record_to_report
    pairs now exist); it stays not executable.
  Every transition that follows a consumption is durable work scheduled with it, so
  a crash after a consumption recovers to the history of an uncrashed run, and a
  restarted SQLite run equals a continuous one. The composition
  `sose.examples.order_to_cash_finance.OrderToCashFinance` runs Order to Cash (real
  producer of both contracts), Cards & Payments and Record to Report on one tick
  grid; `check_finance_references` checks the exported references. Intake journal
  and payment columns are declared `when_observed`; unset, every block is omitted
  and canonical runs keep their bytes.
- Typed boundaries for material requests to `p2p` and maintenance requests to `mro`
  (#1077, part of #1075, ADR-0006). Both are opt-in and producer-independent: a
  producer names one transition of its own job and maps it to the request.
  - Material: `p2p.material_requested` v1 from any domain, answered by
    `p2p.material_received` or `p2p.material_declined` v1 to the requester.
    `P2PConfig.material_intake` (`sources`, `materials`; needs `population`) buys
    each demand as a `p2p_requisition` under the population's contracts, in
    production order across sources. The warehouse keeps its
    `warehouse_management.replenishment_ordered` v1 unchanged, byte for byte: a
    message identity includes the contract name. The first producer is Manufacturing:
    a production order's `wait_for_material`. With `ManufacturingConfig.purchasing`
    the plant consumes the outcome: a receipt stocks the lot and releases the order,
    a decline cancels it and keeps P2P's `retry_at`. Composition:
    `sose.examples.procured_manufacturing.ProcuredManufacturing`. The supplier draw
    of a requisition reuses stream `p2p/population` (new seed map run
    `p2p/material_intake`).
  - Maintenance: `mro.maintenance_requested` v1 (`failure` or `scheduled`),
    answered by `mro.maintenance_completed` v1. `MROConfig.maintenance_intake`
    (`sources`, `failure_repair_time`, `scheduled_repair_time`) replaces the
    reference work order and opens an `mro_maintenance_order` per request; no draw.
    The first producer is Aviation: `AviationConfig.maintenance_provider` (with
    `inspection_fail`) publishes a failed inspection and, instead of the in-house
    AOG work order, returns the aircraft to service when it consumes the completion.
    Composition: `sose.examples.maintained_fleet.MaintainedFleet`.
  - Each contract is versioned, is published idempotently under a deterministic
    identity, and is consumed once in one transaction with durable follow-up work.
    Restart and crash tests show that a recovered run equals a continuous one. The
    commerce referential check gains `TypedReference` rules (`p2p_requisition.demand_id`,
    `mro_maintenance_order.request_id` and `asset_id`, whose target type is a column of
    the row), the requisition's contract and supplier references, and production
    order rules (its outcome matches its requisition; it leaves waiting only with its
    receipt). A handoff `build`
    may return None, so completions and receipts are routed to each requester.
    Identities are owner-qualified (ADR-0017): request source identities are
    `<job>/<entity id>`, requisition and work-order ids include the consuming and the
    requesting jobs, and outcomes carry `requester_owner`, so two jobs of one domain
    never collapse into one demand. A plant's decline cancels its order (its demand id
    is the order, so a retry would be a duplicate); an aircraft waits for its provider
    without a timeout (documented).
    In the organization inventory (#1076) each contract names its first producer and
    consumer (`SOURCE_DOMAIN`, `DESTINATION`), as any requester may use it:
    `airport_ecosystem` goes from `none` to `partial` boundary coverage (aviation ->
    mro); `industrial_manufacturer` stays `partial` (its required pairs are not
    manufacturing <-> p2p).
    Unset, every new block is omitted and existing runs keep their bytes.

- Organization inventory generated from code (#1076, part of #1075):
  `docs/architecture/organization-inventory.v1.json` and its Markdown list, for every domain
  definition (both catalogs and the uncatalogued `fleet_management`), the base, workload and
  opt-in entity types (each with the option that turns it on), the boundary contracts with
  producer, consumer and version, and, for each organization, the existing and missing
  boundaries (producer, consumer, business fact) and two separate facts:
  `boundary_coverage` (`none`, `partial`, `complete`: which required typed boundaries exist)
  and `executable` (`none`, `end_to_end`: whether a runner actually composes it). `tests/support/organization_inventory.py` regenerates it; a test
  requires the same bytes and fails when an entity type or contract of the code is not in it.
  The canonical × domain × organization matrix (`1.2.0`) adds the 8 workload domains and
  `fleet_management` with canonical hypotheses and a PC0* audit, the #1029 commerce
  organization, per-organization `boundary_requirements`, and generated canonical × domain
  and domain × organization usage tables.
- Sales subscription events in the canonical export (#1034, follow-up of ADR-0023).
  The opt-in `sales_subscription_event` records (#963) are exported as the generic
  `entity.sales_subscription_event` dataset; no new dataset kind and no contract
  version change. An event is now saved `pending` and then `record`ed by a one-step
  `SubscriptionEventChart`, registered only with `subscriptions`: the run-owned
  transition is the evidence that attributes it to the run (canonical export contract,
  section 6). Its attributes are declared `emit="when_observed"` columns; the exact MRR
  stays two integer columns, `mrr_minor_numerator` and `mrr_minor_denominator`. A
  consumer of the files alone reproduces the accrued revenue of
  `sose.unit_economics` exactly. Runs without `subscriptions` keep their bytes; runs
  with it gain one `record` transition per event and a
  `state_entry.sales_subscription_event` dataset.
- Logistics recording lag: a route reading reaches the job some time after it was
  observed (#1060, part of #1020; consumer brunolnetto/sqldim#204). Opt-in through
  `fulfillment_intake.recording_lag` (`probability`, `lag_min`, `lag_max`): a reading is
  due, with that probability, a drawn lag after its `observed_at`, and never before its
  cause is due, so the `entered_at` of its `recorded` state entry is never before
  `observed_at` nor before its cause's, across shipments too. `observed_at`, `sequence`
  and `causation_id` do not change. A reading observed and not yet due at the cut has no
  record and is not exported. The reading before a problem that spread (#1059) causes
  nothing after it, so it can be recorded after later readings of its shipment. The
  delivery's state is the furthest one its recorded readings reach, through every state
  before it in the same tick; a late reading of an earlier stop moves nothing, so a
  delivery is `delivered` only with its delivery reading recorded. New stream
  `logistics/recording_lag` (seed map run `logistics/recording_lag`); unset, the block is
  omitted and existing runs keep their bytes. The commerce referential check adds
  "delivered logistics_delivery has its delivered reading". The tiny commerce run of the
  tests records a third of its readings 30 minutes to 2 hours late.
- Logistics problems that spread from one shipment to another (#1059, part of #1020;
  consumer brunolnetto/sqldim#204). Opt-in through
  `fulfillment_intake.route_exceptions.spread` (`probability`, `within`): a shipment's own
  `exception` reading at `t` can reach another shipment under way at `t` whose last
  reading names the same carrier, or the same hub. That shipment records an `exception`
  reading at `t` plus a draw in `[1 s, within]`, before its next reading, with the
  problem's `reason`; its `causation_id` names the other shipment's problem, and its next
  reading names it, so the chain crosses shipments and goes on to the delivery. At most
  one per leg; a spread problem does not spread again and moves no other reading
  (`MAX_READINGS` 11 -> 16). Every cause is strictly earlier, so the causal graph has no
  cycle. The spread depends only on the seed, the shipments' plans and their durable
  `received_at`, so a restart equals a continuous run. New stream
  `logistics/exception_spread` (seed map run `logistics/exception_spread`); unset, the
  block is omitted and existing runs keep their bytes. The commerce referential check
  now resolves `logistics_route_reading.causation_id` (a reading, or the delivery's
  hand-over `message_id`; `Reference.also`) and checks that the cause is earlier. The
  tiny commerce run of the tests lets half of its problems spread. A tick works out the
  spread only for the deliveries it advances, each against the problems of its own time
  window; every received delivery is still re-planned (documented in the specification).
- Storefront visits that leave a closed account (#1061, consumer brunolnetto/sqldim#204).
  The opt-in `accounts.closed_account_visits` (omitted when unset) takes `"guest"`, the
  behaviour when unset, or `"leave"`: the closing visit and every later visit that picks a
  closed account record it as the session's `closed_account_id` and end the session at
  their first step, with no cart, checkout or order, so closed accounts with earlier
  orders get no later guest orders. `"leave"` without `closure_probability` is refused,
  naming the field; no draw moves. SF-13 also reports a checkout or order of such a visit,
  and the commerce referential check resolves `storefront_session.closed_account_id`.
- Storefront profile changes at checkout (#1061 part 2, part of #1020). With the opt-in
  `accounts.checkout_change_probability` (omitted when unset), a signed-in visit that
  places its order draws `checkout_change` and may change the account's region or
  segment: the next revision (cause `checkout_region_change` or
  `checkout_segment_change`) takes effect at the order's `placed_at` and the previous one
  is superseded at the same instant, so the order belongs to the new version. No change
  is taken when a revision already began at that instant (at most one per instant). A
  configuration whose change could pick no dimension with a second label is refused,
  naming the field.
- Storefront account closure (#1061 part 1, part of #1020; consumer brunolnetto/sqldim#204).
  With the opt-in `accounts.closure_probability` (omitted when unset), a returning visit
  draws `account_closure` and closes its account when nothing of it is still open: no
  other session not ended, no order outside `cancelled`/`returned`/`closed`, no return or
  return line not received (a return in course prevents the closure). The account moves
  to `closed` and its last revision `end`s at the same instant, with no successor; the
  closing visit and every later visit that picks the account continue as guests, so no
  session, order or contact names a closed account after its closure, and earlier
  orders and returns keep their `account_id`. New invariant SF-13 (sessions, orders and
  campaign contacts of a closed account start before its closure); SF-07 and SF-08 accept
  a closed account. The account charts gain `close` and `end`. Canonical runs are unchanged; every run
  with accounts, with or without the new options, exports a longer description of the
  revision `cause` column in its bindings and ODCS contracts. The integrated commerce
  referential check now also resolves the `account_id` of sessions, campaign contacts and
  account revisions.
- Logistics route exceptions: a problem on the way of a shipment that goes on to
  its delivery (#1058, part of #1020; consumer brunolnetto/sqldim#204). Opt-in through
  `fulfillment_intake.route_exceptions` (`probability`, `reasons`): a held-up leg
  records, with that probability, a `logistics_route_reading` of kind `exception` with
  its own `observed_at` between its neighbours, the `location` and `carrier` of the
  reading before it and a drawn `reason`. It is one link of the `causation_id` chain and
  does not move the delivery, whose `delivered` reading stays the last and only one.
  New draws `exception:<n>`, `exception_at:<n>`, `exception_reason:<n>` on stream
  `logistics/fulfillment_intake` (seed map run `logistics/route_exceptions`). Refused with
  `delay_probability = 0`; unset, omitted from the serialized intake, so existing runs keep
  their bytes. The tiny commerce run of the tests turns it on (half the legs held up for
  10 to 20 minutes, every one recording a problem): its export carries exception readings,
  and the referential check finds none dangling. The bundled small profile is unchanged.
- The canonical export has a `posting_entry` dataset kind (#1033, ADR-0017, ADR-0023
  decision 5), added in export contract 1.3. It has one row per line of each committed
  posting entry of the run, keyed by `run_id, entry_id, line`. Each row carries the
  account, the side and `amount_minor` (integer minor units) with its `currency`, the
  entry's chart, rule and content hash, and its owner-qualified source effect.
  - An entry belongs to the run when its source effect's `owner_id` is the job's. A
    source event of another owner is refused.
  - A reversal is its own rows and is never netted. A consumer can rebuild the
    ledger's balances from the rows.
  - Bindings (new value kind `money_minor`) and the ODCS contract are generated for
    the kind. Each row carries `currency_exponent`, taken from the entry's chart
    (passed as `export_run(..., charts=...)` / `export_job(..., charts=...)`) and never
    assumed from ISO 4217. The contract names the `currency` and `currency_exponent`
    columns of `amount_minor`.
  - Each dataset kind maps to the contract minor that introduced it. A manifest whose
    `contract_version` is lower than a kind it carries is refused.
  - An example sits in `docs/architecture/examples/canonical-export/posting_entry/`,
    and a test keeps it in sync.
  - The dataset is emitted only when the run has postings. An export without it keeps
    contract version `1.2` and its bytes: each export now declares the lowest minor
    that has its kinds (`contract_version_of`).
- Export attribute columns declared "only when observed" (#1041). `AttributeColumn`
  gains `emit` (`"always"`, the default, or `"when_observed"`); a `when_observed`
  declaration must be nullable, and its column is emitted only when an exported
  entity of its type carries the attribute (a `null` value counts), with `null` for
  the others. The manifest, bindings and ODCS contracts describe the columns the
  export has, so a run without the opt-in feature exports, binds and contracts byte
  for byte as before the declaration; no contract, bindings or schema version
  changes (canonical export contract sections 5 and 9). Declared this way:
  `account_id` on `storefront_order` and `storefront_session` (now bound as an
  `identifier` with its meaning when accounts are on, instead of an inferred
  column), `storefront_order.promised_delivery_at`, and
  `warehouse_replenishment.cancelled_at` and `retry_at` (#1028), which a network
  without P2P declines no longer exports as columns of nulls; these had not been in
  a release.
- Recorded stock counts with a calendar per warehouse in the Warehouse Management
  network (#1062, part of #1020; consumer brunolnetto/sqldim#204). The network's opt-in
  `count_calendars` (`CountCalendar`: `warehouse`, `every_days`, `first_day`) counts a
  warehouse every `every_days` days from day `first_day` of the run, at midnight in
  `start_at`'s offset on the logical clock; a warehouse without an entry is counted daily. Every count of a position
  is a `warehouse_stock_count` fact (`counted_at`, `book_units`, `counted_units`,
  `adjustment_movement_id`, `through_sequence`), with or without a difference, and its
  `adjustment` movement names the count as its cause, so the consumer compares counted
  with book stock from the export alone. The draws stay keyed by position and day.
  `sose commerce-export` accepts the field and its referential check resolves the new
  references. Opt-in: unset, the count stays daily, the field is omitted from the
  serialized network and the count chart is not registered, so canonical and existing
  network runs keep their bytes. The network's docs now say what the count already did:
  it runs at midnight in `start_at`'s offset, which is 00:00 UTC only for a UTC start.

- An integrated commerce run: one organization, one seed, one cutoff and one coherent
  export across domains (#1029, part of #1020; consumer brunolnetto/sqldim#204).
  `sose.examples.commerce_organization.CommerceOrganization` runs the storefront,
  Warehouse Fulfillment, P2P, Warehouse Management and Logistics jobs on one persistence
  and tick grid (`ProcuredFulfillmentNetwork` plus the Logistics job; each shipment is
  published to both the network and the carrier). `sose.examples.commerce_run` reads one
  configuration file (`CommerceRunConfig`: `organization_id`, `root_seed`, `cutoff` and
  each job's configuration), derives every job's `random_seed` from the root seed
  (`organization_component_seed`, #965), refuses a second seed or tick grid, runs to the
  cutoff and writes the canonical export of every job at that same cut, with bindings,
  ODCS contracts (#1031), the seed manifest and `commerce-manifest.json` (SOSE version and
  commit, configuration and its SHA-256, root seed, cut, the SHA-256 of every file),
  written last. `generate_commerce_export(config, output, persistence=None,
  max_triggers=None)` and `sose commerce-export --config FILE | --profile small --output DIR
  [--state SQLITE] [--max-triggers N]` resume a stopped durable run at the first
  uncommitted trigger, and write the bytes of a continuous run. A referential check over
  the exported files (`check_references`, `verify_commerce_export`) fails the export
  before its manifest when a reference of the storefront order -> fulfillment ->
  logistics shipment -> WMS pick and movement -> P2P purchase order chain, of contacts to
  orders or of returns to items does not resolve (including every id of an intake order's
  `shipment_ids`, and a release or reorder that never reached its consumer); only a
  release or reorder of the cut's last tick may wait, counted with its window, and two
  facts kept on purpose (#1054 short picks not fed back, the storefront not consuming the
  delivery notice) are counted by name. The output directory must be empty or hold the
  same run (`commerce-run.json`), the manifest hashes only the files the run wrote, and a
  checkout with uncommitted `src/sose` changes is recorded as `<commit>+dirty`. So that
  every exported intake order names exported shipments, the Warehouse Fulfillment
  storefront intake (#1025, opt-in) now creates the order and its shipments `pending` and
  fires `receive` / `plan` at the receipt instant, which runs at the next tick: their
  charts gain a `pending` initial state and the exported state entries gain those rows.
  The bundled small profile (a day of hourly ticks, a few hundred order items) and its
  generation time are documented in `docs/getting-started/commerce-export.md`, with the
  decision that ADR-0015's `late_arrival` does not model out-of-order route readings. A
  new seed-map run records the chain. Opt-in: no existing configuration, chart or byte
  changes.
- Storefront campaign contacts linked to the orders (#1024, part of #1020).
  `StorefrontConfig` accepts an opt-in `campaign_contacts` block (`CampaignContacts` of
  `sose.examples.storefront.contact_config`: `campaigns` of `ContactCampaign` with `key`,
  `channel` and `weight`, `count_weights`, `prior_window`), read by workload mode only. Before its session starts, a visit records
  zero or more `storefront_campaign_contact`s, each with the campaign identity
  `marketing_funnel` exports for `marketing_campaign` (`campaign_key`, `channel`), its
  `contacted_at`, the visit, session and account (null for a guest), and a `touch`: the
  last contact (`arrival`) brought the visit at its session start, earlier ones (`prior`)
  fall within `prior_window`. At its first transition (`release` or `cancel`, so every
  exported link names an exported order), an order is linked, by `storefront_order_contact`
  records, to every contact recorded before its placement by its account's visits (or by
  its own visit for a guest), so an order reaches zero, one or several campaigns and no
  linked contact is later than the order (new invariant SF-12 checks the exact set).
  The defaults name the campaigns of marketing_funnel's default configuration, and
  `ContactCampaign.of(spec)` copies a `CampaignSpec`. Under ADR-0023 no attribution weight
  is computed: the consumer attributes from the exported facts. Draws are keyed by the
  visit (`contact_count`, `contact_campaign:<n>`, `contact_offset:<n>` on
  `workload/arrivals`), recorded by a new seed-map run, and leave every other record of a
  run unchanged; a SQLite run reopened before every trigger, and a run crashed before
  every contact step, equal a continuous run. Off by default: canonical configurations,
  charts and bytes are unchanged.
- Procure-to-Pay buys the warehouse network's supplier reorders from a population of
  suppliers with contracts by SKU (#1028, part of #1020). `P2PConfig` accepts an opt-in
  `population` (`SupplierPopulation`: `suppliers` with identity and `name`, `contracts`
  between a supplier and a SKU with `unit_price_minor`, ISO 4217 `currency`, `lead_time`
  and an optional `valid_from` / `valid_to`). The configuration refuses a contract that
  does not start before it ends, overlapping contracts of one supplier and SKU, and the
  happy-path fields the population would ignore. Each
  `warehouse_management.replenishment_ordered` v1 boundary message (new
  `warehouse_management.replenishment_handoff.publish_replenishments`) becomes one
  `p2p_purchase_order` placed under a contract in force at its instant (one drawn with
  equal weights when several are; stream `p2p/population`, recorded by a new composed
  seed-map run), with `amount_minor = unit_price_minor * quantity` and `due_at`; without
  a contract it is `unsourced` and its purchase values are null. Receipts go back as
  `p2p.goods_received` v1 messages (`p2p.receipt_handoff.publish_receipts`), which a
  network with the new opt-in `WarehouseNetwork.purchasing` (the P2P job id) books as
  its receipt movements, so they reconcile one to one; declines go back as
  `p2p.purchase_declined` v1 messages (`publish_declines`) carrying `retry_at`, the
  next contract start for the SKU (null when none starts later); they cancel the
  replenishment (`cancelled`, `cancelled_at`, `retry_at`), release its units on order
  and hold the position until `retry_at` (for good when null), so it reorders once at
  the next contract start instead of every tick. The network refuses a `purchasing`
  job that is not an initialized P2P job with a population, or that has no contract
  for a SKU its supplier replenishes; `StorefrontFulfillmentNetwork` refuses
  `purchasing`. `p2p_supplier` and `p2p_supply_contract`
  export the population. `sose.examples.procured_network.ProcuredFulfillmentNetwork`
  runs storefront, fulfillment, network and P2P on one persistence. A crash right after
  a consumption leaves the history of an uncrashed run, and a SQLite run reopened before
  every trigger equals a continuous run. The network's `warehouse_replenishment.due_at`
  column is now nullable (null until P2P receives a purchased order), and it gains
  nullable `cancelled_at` and `retry_at` columns for a declined purchase: the
  `warehouse_replenishment` export of #1027 (unreleased) therefore carries these two
  columns, null, even in runs without `purchasing`. Off by default:
  canonical configurations, charts and bytes are unchanged.
- ODCS v3 contract per exported dataset (#1031, ADR-0023 decision 3).
  `sose.export.build_contracts(manifest, bindings)` derives one Open Data Contract
  Standard document per dataset (`apiVersion: v3.2.0`, `ODCS_API_VERSION`): schema,
  nullability and the row key as `primaryKey` from `manifest.json`; semantic id, value
  kind and fidelity from the bindings manifest, as `customProperties`. A `missing`
  column is marked `consumable: false` with the tag `fidelity:missing`.
  `check_contracts` checks the bindings, rebuilds every contract and fails on drift.
  `sose write-contracts` writes one `<dataset>.odcs.yaml` per dataset outside the
  partition and `sose check-contracts` checks them (`write_contracts`,
  `check_published_contracts`, `partition_contracts` in `sose.sinks.canonical_export`).
  The tests validate the contracts against the official ODCS v3.2.0 JSON Schema,
  vendored under `tests/fixtures/odcs/v3.2.0/` with its Apache-2.0 license. The
  `canonical-export/v1` contracts are committed in `docs/architecture/examples/odcs-contracts/v1/`.
  Additive: export and bindings bytes are unchanged; no new dependency.
- Warehouse Management keeps the stock of a warehouse network, by SKU (#1027, part of
  #1020). `WarehouseManagementConfig` accepts an opt-in `network` (`WarehouseNetwork`:
  `warehouses` with `country` and an optional `substitute`, directed `routes` with
  `hours`, `stock` positions with `opening`, `reorder_point`, `reorder_quantity` and
  `replenish_from`, supplier lead times and daily cycle-count adjustments). The job then
  books every change of on-hand stock as a `warehouse_stock_movement` with its own
  `moved_at`, warehouse, SKU, signed integer `quantity` and `kind` (`receipt`, `pick`,
  `transfer_out`, `transfer_in`, `adjustment`); positions export `opening_on_hand`,
  `on_order` and `in_transit`, and `warehouse_replenishment` / `warehouse_transfer` /
  `warehouse_stock_pick` record the causes. Stock never goes below zero: units neither the
  origin nor its substitute holds are `short` on the pick. Under ADR-0023 the daily
  snapshot is not an export dataset: the opening units plus the movements up to a day's end
  give it, and a test rebuilds it from the exported files alone, for every day, and checks
  it against the simulated stock after every tick. Warehouse Fulfillment's
  `StorefrontIntake` accepts an opt-in `origin_warehouses` (one drawn per order), and
  the network consumes the `warehouse_fulfillment.shipment_shipped` v1 boundary messages
  of #1026, published with `destination="warehouse_management"`. `sose.examples.fulfillment_network.StorefrontFulfillmentNetwork`
  runs storefront, fulfillment and network on one persistence. Draws use the stream
  `warehouse_management/network` and the intake's new `origin` mechanism, both recorded by
  new composed seed-map runs; a SQLite run reopened before
  every trigger equals a continuous run. Off by default: canonical configurations, charts
  and bytes are unchanged.
- Storefront promised delivery date, returns by order item and refund amount due (#1023,
  part of #1020). `StorefrontConfig` accepts two opt-in blocks, read by workload mode
  only and omitted from the serialized configuration when unset: `delivery_promise`
  (`DeliveryPromise`: `days`, `missing_probability`) records `promised_delivery_at` on
  the order at placement, never before it, or no promise (`null` in the export);
  `item_returns` (`ItemReturns`: `line_probability`, `second_return_probability`,
  `second_return_after`, `partial_refund_probability`, `partial_refund_share`,
  `reason_missing_probability`) turns a `return_order` intention into one or two
  `storefront_return` records with `storefront_return_line` items. A line names the
  order item as (`order_id`, `line`), the identity of the `storefront.order_released`
  contract (#1025), with its quantity, `refund_due_minor` (at most the price of the
  units, floored exactly, never as a float product) and a `reason` or `null`; the
  return header carries no totals (ADR-0023). A return is requested inside the
  return window, and its parcel may arrive after the order closes. The order then follows the keep path; the refund
  payment stays in `cards_payments`. Draws are keyed by visit index, return and line;
  restarts and crashes recover to the records of a continuous run (memory and SQLite
  tested). New invariants SF-09 (returned units never exceed delivered units),
  SF-10 (refund due never exceeds the price) and SF-11 (promise not before the order).
  The seed map gains the `workload_item_returns` run (`OPT_IN_DECISIONS` lets an
  opt-in run set decision weights). Off by default: canonical configurations,
  charts and bytes are unchanged.
- Logistics population mode: deliveries of the fulfillment shipments, with carrier, promise,
  freight and route readings (#1026, part of #1020). `LogisticsConfig` accepts an opt-in
  `fulfillment_intake` (`FulfillmentIntake`: `carriers` of `CarrierSpec` with `weight`,
  `promised_transit`, `freight_base_minor` and `freight_per_unit_minor`; `currency`, `hubs`,
  pickup, leg, held-up delay and freight-bill delay ranges, `delay_probability`,
  `carrier_change_probability`). The job then has no reference shipment: each tick it
  consumes the `warehouse_fulfillment.shipment_shipped` v1 boundary messages (ADR-0006)
  produced by then, which
  `sose.examples.warehouse_fulfillment.shipment_handoff.publish_shipments` publishes from each
  shipment's `ship` transition (one message per destination domain, `logistics` by default,
  with a stable payload), and creates one `logistics_delivery` per shipment, with its
  carrier and `promised_at`. Each route reading is a `logistics_route_reading` (kind,
  location, carrier, `observed_at`, `causation_id`), recorded in the first tick that reaches
  its observation time, so its exported state entry gives the time it reached the job. The
  freight bill is a `logistics_freight_charge` (integer `amount_minor`, `currency`,
  `billed_at`), absent until it arrives. A shipment with non-positive units is refused. A
  delivery may change carrier at the hub; a delivered one has exactly one delivery reading,
  the last.
  `sose.examples.logistics.delivery_notice.publish_delivery_notices` hands each delivery
  back to the storefront as a `logistics.shipment_delivered` v1 message (not consumed yet).
  `sose.examples.storefront_delivery.StorefrontDelivery` runs storefront, fulfillment and
  logistics on one persistence. Routes are counter draws on stream
  `logistics/fulfillment_intake`, keyed by the shipment. The seed map gains chain runs
  (`tests/support/seed_map.py` `COMPOSED`), each keeping its domain's own streams:
  `logistics/fulfillment_intake` and, for #1025, `warehouse_fulfillment/storefront_intake`.
  Canonical configurations omit `fulfillment_intake` and its charts are registered only when
  it is set, so canonical runs keep their bytes. No new ADR-0021 import pair.
- Storefront customer accounts with repeat purchase and a dated registration history
  (#1021, part of #1020): `StorefrontConfig` accepts an opt-in `accounts` block
  (`AccountPopulation`: `size`, `link_probability`, `regions`, `segments`, `birth_years`,
  `birth_year_missing_probability`, `change_probability`, `region_change_share`), read
  by workload mode only. A visit may sign in to one account of the population, so an
  account returns and buys again; its session and orders carry `account_id`. The
  first linked visit registers the `storefront_account` (stable identity, birth year
  or `null`, never 0) before its session starts, so no linked order predates it.
  Region and segment live in `storefront_account_revision` records: a later visit may
  change one of them, and the new revision's `take_effect` and its predecessor's
  `supersede` share one logical instant, so the exported `state_entry` rows rebuild
  SCD2 versions with no gap or overlap. Draws are keyed by visit index and account
  number (stream `storefront.accounts`); restarts and crashes recover to the records
  of a continuous run (memory and SQLite tested). New invariants SF-07 and SF-08.
  Under ADR-0023, `ecommerce.purchasers`, `ecommerce.repeat_purchase_rate` and
  `ecommerce.customer_lifetime_orders` move from not derivable to derived downstream
  from the export; `metrics.py` reports them as `downstream`, with no value. Off by
  default: canonical configurations, charts and bytes are unchanged.
- Warehouse Fulfillment ships the orders the storefront releases, in parts (#1025, part of
  #1020). `WarehouseFulfillmentConfig` accepts an opt-in `storefront_intake`
  (`StorefrontIntake`: `origin_warehouse`, `handling_time`, `split_probability`,
  `backorder_delay_min`, `backorder_delay_max`). The job then has no order or arrival process
  of its own: each tick it consumes the `storefront.order_released` v1 boundary messages
  (ADR-0006) produced by then and creates a `warehouse_storefront_order` and its
  `warehouse_shipment` parcels, with the storefront's SKU keys, each item's `line`, quantity
  and the origin warehouse. A line of several units may be split into two shipments; the
  splits and the back-order delay are counter draws keyed by the storefront order and line.
  `sose.examples.storefront.release_handoff.publish_releases` publishes a storefront job's
  releases, caused by their `release` transition events, and
  `sose.examples.storefront_fulfillment.StorefrontFulfillment` runs the two jobs on one
  persistence. There is no `order_to_cash` in between. `examples` → `composition` joins the
  ADR-0021 baseline (it follows the target order). Canonical configurations omit
  `storefront_intake` and the intake charts are registered only when it is set, so canonical
  runs keep their bytes. The intake requires `auto_progress_fulfillment=true` and refuses a
  line with a non-positive quantity.
- Storefront brand and category tree in the SKU catalog (#1022, part of #1020): `SkuSpec`
  accepts an optional `brand` and `category`, and `StorefrontConfig` an opt-in
  `categories` tree (`CategorySpec`: `key`, optional `parent`), with branches of any depth
  and SKUs without a category. A duplicate key, an unknown parent or SKU category, or a
  cycle is refused with an error that names the field. When configured, seeding publishes
  each category (new entity type `storefront_category`, `drafted` to `published`, parents
  first) and classifies each listing (`classify` on `storefront_sku`, writing `brand` and
  `category_id`), so the export carries the tree with `parent_category_id` and no orphan
  node. Nothing is sampled. Unset values are omitted from the serialized configuration, so
  a configuration without them records the same data and exports the same bytes.
- ADR-0023 (OLAP outside SOSE) accepted (maintainer decision 2026-12-24). Catalog
  metrics live in a separate dbt + DuckDB repository that reads the canonical export
  through ODCS contracts derived from the manifest and bindings, never the store;
  every metric must trace to SOSE row keys. `sose.unit_economics` becomes a test
  oracle, and its new metrics stop. Semantic registries move to schema-validated
  data. Documentation only; no code changes.
- Revenue and workforce under one owner for unit economics (#964, sub-issue of #941):
  `sose.unit_economics.ownership.ownership(store, revenue_job_id=, workforce_job_id=)` reads
  each job's `OrganizationJobAttestation` (#496) as an `OrganizationBinding`, and
  `measure_unit_economics(..., ownership=OwnershipFacts)` checks that the revenue job
  (`order_to_cash` for recognized revenue, `sales_pipeline` for bookings) and the
  `workforce_recruiting` job are components of one admitted organization, under the same
  definition fingerprint and config epoch. `hr.revenue_per_employee` and
  `hr.revenue_per_fte` are `derived` only with recognized revenue of such a shared owner,
  and `not_calculable`, with the reason, when the jobs are unbound, bound to other
  organizations, definitions or epochs, or bound to other sources, or when the
  `OwnershipFacts` were not read by `ownership()`. Their coverage adds
  `owner_bound_sources`. Both stay `proxy` on main: no canonical run composes
  `order_to_cash` with `workforce_recruiting`. Read-only, so canonical bytes are unchanged.
- `order_to_cash` declares its `registered_entity_types` (`sales_order`, `receivable`,
  `collection_case`, the charts its runtime already registers), so organization admission
  accepts an `order_to_cash` component (#964). Runs and canonical bytes are unchanged. The
  Trading Company customer BPMN pilot now reports the next refusal of its O2C flows (missing
  egress manifest) instead of the chart refusal; its pin, scenario document and the
  regenerated mapping-contract table follow.

- Subscription lifecycle feed for unit economics (#963, sub-issue of #941):
  `sales_pipeline` accepts an opt-in `subscriptions` configuration
  (`SubscriptionLifecycle`: `owner`, `provenance`, `churn_probability`,
  `contraction_probability`, `contraction_bp`). Each account's signed contracts then
  become one co-termed subscription, recorded as immutable `sales_subscription_event`
  records: `start` and `expansion` from signed contracts (MRR = contract amount /
  `term_months`, exact: a full term accrues exactly the contract amount), and at each term end a seeded counter-RNG draw (stream
  `sales_pipeline.subscription`) that decides `renewal`, `contraction` or `churn`.
  `sose.unit_economics.sources` adds `sales_subscriptions` (the events as
  `SubscriptionFacts`) and `cost_of_revenue_by_month` (cost of goods sold of each
  month from the #740 report, as accrual pools). With the feed and cost of revenue
  per account, `finance.ltv`, `finance.cac_payback_months` and `finance.ltv_cac_ratio`
  are derived from observed accrual margin; a report pool is allocated (proxy);
  without cost they are `not_calculable`, never zero-filled. `finance.ltv_projected`
  moves from not derivable to proxy on main and is never reported as observed. A cost
  of revenue period now needs to be observed only through its own end, so horizons of
  several closed months are calculable. Off by default, so canonical bytes are
  unchanged.
- Release workflow publishes a GitHub Release (#984): on a `v*` tag, after every
  validation step and both upgrade gates pass, a separate `publish` job (the only one with
  `contents: write`) creates a draft release with the body from `docs/releases/vX.Y.Z.md`,
  attaches the wheel and sdist, then publishes it. It never runs for a branch
  `workflow_dispatch` and never changes a published release. Release tags (`v*`) are
  protected by a tag ruleset and releases are immutable; the first release published this
  way is the next tag.

### Changed

- The semantic registry of the export bindings is declarative data (#1032, ADR-0023
  decision 7). `sose.export.semantics.SEMANTICS`, `GAPS` and `MONEY_COLUMNS` are loaded
  through `importlib.resources` from `sose/export/registry/<kind>.v<major>.json`, one file
  per dataset kind and schema major, and `gaps.json`, shipped in the wheel. JSON Schemas
  beside them (`kind.schema.json`, `gaps.schema.json`) are checked in the tests: an
  unknown value kind, fidelity or key fails there. The posting-entry bindings of
  `sose.export.posting_semantics` moved to `posting_entry.v1.json` and the module is
  removed. The ODCS generator reads the same files. Bindings and contract bytes do not
  change.
- CI: the `coverage` job timeout goes from 60 to 90 minutes as a stopgap. The suite now finishes at about 98% of 60 minutes and was cancelled twice on #1072. Sharding the job stays open in #1086.

- Boundary egress and intake of the composed examples read incrementally (#1042). The
  publishers (`publish_releases`, `publish_shipments`, `publish_delivery_notices`,
  `publish_replenishments`, `publish_receipts`, `publish_declines`) rescanned the whole
  event log on every tick, an O(N²) cost over a horizon; they now share
  `sose.examples.boundary_handoff`, which remembers per persistence object, in memory,
  how far it has read and which matching transitions were not due yet, and reads only
  the events appended since. Nothing new is persisted: a restarted run rescans once
  and continues from the published messages, as before. The four intake copies of
  `due_deliveries` and the claim helper are shared too, and the claim leases the one
  delivery it holds with the new `BoundaryService.claim_delivery` instead of
  `claim_next`, which reads every delivery. New optional capability `event_log_reads`
  (ADR-0022 extension contract): `EventLogReads.events_from(start)` is
  `events()[start:]`, exported from `sose.api`, set on every built-in adapter; without
  it the reader slices `events()`, with the same result. Every module keeps its public
  functions and signatures. Messages, ids, order and every persisted collection are
  byte-identical before and after (the four composed runs, a SQLite chain reopened
  before every trigger). On a 300-visit storefront→fulfillment→logistics run (48
  ticks, 12,012 events), egress CPU went from 94.8 s to 5.4 s, and from 2.93 s to
  0.16 s per tick over the last quarter.
- Unit economics (#964): without `ownership`, revenue per employee and per FTE from
  recognized revenue are now `proxy`, not `derived`: no owner is established, and the
  `reason` says that no composition binds revenue and workforce to one owner.

### Fixed

- Marketing funnel export (#1079): the nullable attributes are declared
  (`marketing_session.campaign_id` and `conversion_id`, `marketing_conversion.campaign_id`,
  `marketing_lead.first_touch_campaign_id`, `converting_campaign_id`, `threshold_at` and
  `unsubscribed_at`, `marketing_campaign.end_at`), so a run with direct traffic or an
  open-ended campaign exports instead of failing on a null or all-null column.
- Seed map regeneration (#1046): `write()` renders `seed-map.md` from the sorted JSON
  round-trip, as the Markdown test does, so running the documented regeneration on a
  clean checkout leaves both files unchanged. Since the composed chain runs (#1026) the
  unsorted `collect()` order made a fresh regeneration fail the test.

## 0.14.0 — 2026-12-24

Release note: `docs/releases/v0.14.0.md`. The adoption-oriented minor: the public API
is frozen against v0.14.0 until 1.0. The namespace-wide recovery lease is removed, every
record store records codec and table versions (opening a store migrates it permanently),
the supported adapters are decided, and the persistence protocols split into a frozen
core and capability protocols.

### Added

- FTE source for unit economics (#960, sub-issue of #941): `workforce_recruiting`
  accepts an opt-in `contract_terms` configuration (`weekly_hours`,
  `standard_weekly_hours`, `owner`, `provenance`, `weekly_hours_after_role_change`)
  and records effective-dated contract terms on each employee. `sose.unit_economics`
  reads them as `FteTerm`s (`EmployeeSpan.terms`, replacing the unused `fte` field)
  and weighs each by the share of the window it was in force. `hr.revenue_per_fte`
  moves from not derivable to proxy on main: `derived` with recognized revenue,
  proxy with bookings, and `not_calculable`, naming the employees, when any employed
  time in the window has no FTE (never zero-filled). Its coverage adds
  `fte_terms_in_window`. Off by default, so canonical bytes are unchanged.
- Persistence capability split (#978, ADR-0022). `PersistenceCore` and `UnitOfWorkCore`
  are the frozen core: exactly the v0.13.0 methods, never changed outside a major. The
  13 methods added since v0.13.0 move to `runtime_checkable` capability protocols, each
  promised by a new `PersistenceCapabilities` flag (default `False`, set on every
  built-in adapter): `posting_ledger` (`PostingLedgerReads`, `PostingLedgerUnitOfWork`),
  `occupancy_history` (`OccupancyHistoryReads`, `OccupancyHistoryUnitOfWork`),
  `shared_entity_reads` (`SharedEntityReads`) and `scheduled_sequence_query`
  (`ScheduledSequenceQuery`). `entity`/`entities`, used everywhere but never declared,
  become `entity_reads` (`EntityReads`, standalone, not composed into `Persistence`;
  `sose.core.entity_reads.entity_reads_of` falls back to a core unit of work, and
  `SimulationJob` applies it to the persistence it hands to domain code). Flags and mappings live in
  `sose.persistence.capabilities`; `PersistenceRegistry.create()` refuses a flag the
  adapter does not back. `Persistence` and `UnitOfWork` stay the composites of the
  built-in adapters; `Engine`, the durable managers, `collect_runtime_diagnostics`
  and domain storage accept `PersistenceCore`. Callers check the capability: an
  owner-stamped grant without `occupancy_history` is refused
  (`OccupancyHistoryUnavailable`), the canonical export refuses stamped grants it has
  no history for, and `DurablePostingLedger` and `R2RPeriodGate` refuse a store
  without theirs, each naming the flag. Compatible: the public snapshot only gains
  names, defaulted fields and `Persistence` → `PersistenceCore` parameter widenings.
- Frozen public API surface (#968, 1.0 readiness §1). `docs/architecture/public-api.v1.json`
  records every `sose.api` name with its kind and signature, plus the signatures of
  its public members. `tests/unit/sose/architecture/test_public_api_surface.py`
  regenerates it and fails on any unreviewed addition, removal or signature change.
  The failure message labels removals and incompatible changes "needs deprecation
  cycle", and additions and compatible extensions (new parameters with defaults)
  "review". Dataclass fields with `init=False` are frozen as attributes. An
  attribute records its kind, never its value. Signatures render identically
  on Python 3.12–3.15. A second test checks that `import sose.api` loads no optional
  backend. The §1 status table in `docs/architecture/version-1-readiness.md` records
  each criterion. Runtime behaviour is unchanged.
- Organization root seed and cross-owner correlation (#965, #966; #943 parts 2
  and 3 of 4). Opt-in: `build_attested_component_jobs(..., root_seed=...)` runs each
  component job on `organization_component_seed(root, organization_id,
  component_id)` (`scoped_seed` over that name path, masked to 63 bits to fit every
  domain's seed bound) unless its config sets `random_seed`, and
  `composition_seed_manifest(..., root_seed=...)` records the root and marks those
  children `derived`. Without a root seed, seeds, persisted bytes and
  manifest digests are unchanged (#702); `MANIFEST_VERSION` stays 1. The owner stays
  out of the draw identity: two owners with the same domain and seed draw identical
  streams, as a new test shows and `docs/architecture/seed-map.md` documents.
- Seed manifest and parent digest (#943, part 4 of 4), for provenance: a
  `ComponentSeedManifest` records the seed a run actually used, its source
  (`domain_default` or `explicit`; `derived` is reserved for an organization root
  seed) and a config fingerprint, and a `ParentSeedManifest` digests its children
  (`sose.core.seed_manifest`). `sose.jobs.seed_manifest` builds them from initialized
  `SimulationJob`s (`job_seed_manifest`, `composition_seed_manifest`) and writes an
  opt-in `seed-manifest.json` (`write_seed_manifest`). Digests are `sha256:` over
  `encode_deterministic_parts`; the parent encodes its children as a mapping, so
  child order does not matter. No draw, persisted row or canonical byte changes. The
  encoding is documented in `docs/architecture/seed-map.md`.
- Generated seed map (#943, part 1 of 4): `docs/architecture/seed-map.md` and its
  machine-readable `seed-map.v1.json` list, for every `builtin_catalog` and
  `metric_domain_catalog` domain, the root seed and its source, the streams,
  mechanisms and `(stream, mechanism, entity type)` keys its canonical reference run
  (the #702 harness) and, where supported, a shortened workload run consume. The map
  comes from a test-only pass-through recorder of the random source
  (`tests/support/seed_map.py`); `tests/unit/sose/architecture/test_seed_map.py`
  proves that recorded runs persist the same bytes as unrecorded ones and as the #702
  baseline, and fails with the changed keys when a domain starts or stops consuming a
  draw. No draw value, generator or canonical byte changes. Today no catalog job draws
  in canonical mode; workload runs draw only from `workload/arrivals`; default seed 42
  is shared by `mro`, `p2p` and `sales_pipeline`, and 1701 by `tutorial_job` and the
  five canonical problems.
- 1.0 readiness §3, persistence compatibility (#970): a §3 status table in
  `docs/architecture/version-1-readiness.md` gives each criterion a status and its
  evidence. The new `docs/architecture/persistence-compatibility.md` covers each
  adapter, from its code. It gives the schema and codec versions, what opening a store
  does, backup and restore, and how to detect and recover from a failed migration.
  Migrations are atomic in `sqlite`, `sqlite_incremental` and `postgres`, and there is
  no downgrade. DuckDB and DuckLake create their tables before refusing an unsupported
  schema version, a finding recorded as a gap. The new
  `tests/unit/sose/persistence/test_codec_class_path_pins.py` checks that every class
  moved with a pinned codec path still encodes and resolves under it, and fails if a
  recorded pin is dropped. `docs/architecture/sqlite-migrations.md` now gives the
  current codec version, 2. Runtime behaviour is unchanged.
- Posted sales cost for unit economics (#961, sub-issue of #941):
  `sose.unit_economics.posted_acquisition_costs` reads sales and marketing cost from a
  replayed #739 posting ledger (durable through `DurablePostingLedger`) for one owner,
  period, currency and value status, through `AcquisitionAccounts`, which maps named
  expense accounts of one chart major to a cost category. `finance.cac` is `derived`
  when sales and marketing cost of the window both exist; with either missing it stays
  a proxy whose reason names the missing category (a sales-only CAC is no longer
  described as marketing-only). An account without postings gives no cost, never 0;
  an unclosed period makes CAC not calculable, and so do mapped postings of the owner's
  period in another currency or value status or a net reversal (returned as unusable
  cost items, `amount_minor=None` with a reason); one category from two source domains
  (funnel spend and posted marketing expense) is refused as possible double counting.
  CAC coverage adds `marketing_cost_items` and `sales_cost_items`. No chart, domain or
  canonical byte changes: no SOSE domain posts sales cost yet, so CAC stays a proxy on
  main.

- Engine restart equivalence on every offline persistence adapter (#991, 1.0 readiness
  §2): `tests/unit/sose/persistence/test_engine_restart_equivalence_adapters.py` runs one
  Engine scenario (two work orders, eight durable scheduled commands) on `memory`,
  `sqlite`, `sqlite_incremental`, `jsonl`, `duckdb`, `ducklake` (when its extension is
  installed) and `postgres`. Each run stops with pending ScheduledWork, reopens the store
  and continues from the persisted `simulation_position`, through a SimPy backend and
  `rebuild_backend` and through `Engine.advance_tick`; a third test crashes a tick
  before its commit. Entities, events, ScheduledWork and position equal an uninterrupted
  run on the same adapter and on `MemoryPersistence`, on every adapter. The test helper
  `crash_after_durable_write` no longer tears a JSONL journal when the crashing commit
  appended nothing (an Engine tick's nested read scope): it used to cut the last committed
  line instead. The `ducklake conformance` CI job also runs the new suite, whose DuckLake cases
  are marked `slow`. Runtime
  behaviour is unchanged.
- Workload statistical validation (#906): one workload configuration runs under a
  fixed seed list (`sose.examples.workload_characterization_runner`) and the pure
  `sose.workload.characterization` tests each pooled quantity
  against its mechanistic source (#699): an exact Poisson test of the arrival count,
  an index-of-dispersion test of arrivals per interval, chi-square goodness of fit
  of decision shares, and a KS test (with a conservative DKW bound) of the declared
  service and of the transition it schedules. Contention-shaped quantities are
  reported as not derivable. Statistics are pure Python, pinned to published
  tables. Family-wise α = 0.01 per domain with Bonferroni; 8 seeds in CI and 200
  under `slow`; a planted share bias must be rejected. ITSM and Fleet (arrivals
  only) are declared in `sose.examples.workload_characterization`, whose command
  writes the report as JSON and Markdown, byte-identical for the same seed list
  (TRD-0007 §14.4). Generator semantics and canonical bytes are unchanged.
- 1.0 supported persistence adapters decided (#996): `sqlite`, `sqlite_incremental`
  and `postgres` carry the 1.x persistence compatibility promise; `duckdb`,
  `ducklake` and `jsonl` are experimental (no storage-format or conformance promise;
  removing a public adapter class still follows the deprecation cycle), `clickhouse`
  is an experimental write-only mirror and `memory` is in-process only. Recorded in
  the release policy, the adapter roadmap and a new `support_tiers` field of the
  capability matrix, whose test fails if a supported adapter has a
  guaranteed-but-untested cell.
- Compatibility windows of the legacy durable read paths decided (#992):
  `sose migrate-owners`, the SQLite codec 1 stamp and the schema migrations stay
  for the whole of 1.x and are removed no earlier than 2.0. Recorded in the release
  policy and `docs/architecture/legacy-read-paths.md`.
- Persistence capability and conformance matrix (#907):
  `docs/architecture/persistence-capability-matrix.md` and its machine-readable
  `.v1.json` state, for each of the eight registered adapters, whether atomic commit,
  idempotent retry, crash recovery, namespace and organization isolation, ordering,
  concurrent writers, migration and legacy read, and export byte identity are
  guaranteed and tested, guaranteed but untested, not provided or not applicable.
  Every tested cell cites a test that a recorded mutation made fail; a test keeps the
  Markdown in sync with the JSON and the JSON consistent with the adapter registry.
  - The shared `PersistenceConformanceSuite` now runs from one parametrized module over
    memory, SQLite, incremental SQLite, JSONL, DuckDB and PostgreSQL, and a new
    `DurablePersistenceConformanceSuite` checks the same stores through a reopened
    handle, including a crash after the durable write and the canonical export bytes.
  - `ducklake` and `clickhouse` cannot run offline; their declared capabilities are
    listed as guaranteed but untested.
- Codec and auxiliary-table versions for every record store (#993). Each store now
  records `codec.CODEC_VERSION` (2) and one version per auxiliary table group in a
  version table: `<namespace>_record_version` (`sqlite_incremental`, `postgres`),
  `sose_record_version` (`duckdb`, `ducklake`), `domain_version` and
  `<namespace>_version` (domain warehouses). The JSONL journal writes `codec_version`
  on every line. A newer or unknown codec or table version is refused when the store
  is opened, before anything is written. Schema bumps: `sqlite_incremental` 3 → 4,
  `postgres` 2 → 3, `duckdb` and `ducklake` 1 → 2, `jsonl` 1 → 2. Existing stores keep
  opening: the first open with this release creates the version table and stamps the
  current versions in the same transaction as the check, and a journal keeps its
  schema 1 lines. There is no downgrade: an older release refuses a record store once
  this release has opened it, or a journal once this release has appended to it. See [Persistence compatibility § Version
  tables](docs/architecture/persistence-compatibility.md#version-tables-993).
- ClickHouse concurrent writers against a real server (#952).
  `tests/e2e/sose/persistence/test_clickhouse_concurrent_writers.py` has six
  `ClickHousePersistence` handles commit at once and checks that the table holds every
  committed snapshot exactly once, each equal to the state of one writer after one
  commit. It skips without `SOSE_TEST_CLICKHOUSE_HOST`; a new `clickhouse concurrent
  writers` CI job (not yet a required check) runs it against a pinned
  `clickhouse/clickhouse-server:26.8.73.10` service. The capability matrix cell moves
  from guaranteed-but-untested to tested, with a hand-run mutation recorded in the
  audit; mutation rows now carry the date and commit of their run. No runtime change.
- DuckLake conformance in CI (#951). The shared and durable persistence conformance
  suites now run on `ducklake` wherever its DuckDB extension is installed, and a new
  `ducklake conformance` CI job (not yet a required check) installs one pinned build:
  cached by DuckDB version, extension version and SHA-256, downloaded only on a cache
  miss, its checksum verified on every run. The six DuckLake cells of the capability
  matrix (atomic commit, idempotent retry, crash recovery, isolation, ordering, export
  byte identity) move from guaranteed-but-untested to tested, each with a hand-run
  mutation recorded in the audit; mutation rows now carry the date and commit of their
  run. No runtime change.
- Release upgrade gate covers Resource, Store, Container and preemption records
  (#990). `scripts/check_release_upgrade.py` now also has the previous minor leave a
  held reservation with a demand queued behind it, a completed store get with an item
  left behind and a get waiting on an empty store, a completed container get, and a
  preempted grant with its preemption result and a demand waiting behind it: 15 records
  across 17 collections (intents are transient and empty). It also releases a grant,
  which leaves no durable record, so only its absence is checked. The release
  candidate must reopen every collection with the same tagged-JSON bytes, then grant
  the queued demands, satisfy the waiting get, take the remaining item and refill the
  container from its reopened level. The previous minor writes these records without
  an owner, so this covers unstamped records. A unit test runs both fixture scripts on
  the current tree. The 1.0 readiness §2 row moves from gap to met. No runtime change.
- 0.14 is the adoption-oriented minor (#983, maintainer decision 2026-12-23). From
  the v0.14.0 tag until 1.0, the public-API snapshot takes no removal and no
  incompatible signature change; additions and compatible extensions are reviewed.
  Recorded in `docs/releases/release-policy.md` and `docs/releases/v0.14.0-plan.md`.
  `docs/architecture/public-api-adoption.v1.json` holds the adoption baseline: while
  `sose.__version__` is below 0.14, regenerating the snapshot refreshes it; from 0.14
  it is frozen, and `test_public_api_surface.py` fails on any removal or incompatible
  change against it that is not listed under `breaking_changes` with a reason. The
  1.0 readiness §1 row moves from gap to "decided; evidence pending" until 0.14 has
  run its full minor. No runtime change.
- Unpromoted abstractions decided for 1.0 (#999, maintainer decision 2026-12-23).
  TemporalCapacity, QualifiedResource and the inventory ledger stay out of core.
  Money stays out of core too, and its two representations stay separate, with no
  unification before 1.0: `sose.accounting`'s `amount_minor: int` plus `currency` is
  an exact ledger value, and `CustomerSettlementBinding`'s `amount: float` plus
  `currency` is recorded identity evidence that is compared, never computed with.
  `docs/architecture/reference-money-semantics.md` documents both. The four 1.0
  readiness §8 abstraction rows move from gap to met. No runtime change.
- ADR-0021 (package import rules) accepted (#1000, maintainer decision 2026-12-23). No
  debt edge must be removed before 1.0. The baseline in
  `docs/architecture/import-rules.v1.json` is frozen and may only shrink:
  `docs/architecture/import-rules-ceiling.v1.json` records its debt at acceptance (18
  runtime pairs against the target order with 119 statements, 1 `TYPE_CHECKING` pair),
  and `test_package_import_rules.py` now fails when the baseline holds a pair against
  the target order outside that ceiling or a debt pair with more statements in total
  than its ceiling. A pair that follows the target order still enters the baseline with
  a reviewer sign-off (ADR-0021 §4). The `persistence` →
  composition/jobs/sinks edges are revisited with #978. The 1.0 readiness §8 import-rules
  row moves from gap to met. No runtime change.
- Package import rules (ADR-0021, Proposed). `docs/architecture/import-rules.v1.json`
  holds six hard contracts that hold today, a baseline of every current direct edge
  between top-level `sose` packages (126 runtime, 1 `TYPE_CHECKING`), and a target layer
  order. A stdlib AST test in `tests/unit/sose/architecture` fails on a broken contract,
  on a new edge and on a stale baseline entry, so the baseline only shrinks. For the 18
  baseline edges that go against the target order, it also ratchets the 119 import
  statements per file: more fails, and so does fewer until the count is lowered. No
  runtime change.
- PostgreSQL release upgrade gate (#995). `scripts/check_release_upgrade.py` takes
  `--adapter sqlite|postgres` (default `sqlite`). With `postgres`, the previous minor's
  wheel writes the mid-flight tutorial job into a fresh `upgrade_<hex>` namespace on the
  server in `SOSE_UPGRADE_POSTGRES_DSN`; this release reopens it, finishes the job, and
  the namespace's tables are dropped. `release.yml` now runs the gate for both adapters,
  PostgreSQL against a `postgres:19` service container. No runtime change.
- BPMN conformance fixtures in CI (#924, #914). `tests/fixtures/bpmn/conformance/` holds
  one small `.bpmn` per diagnostic code and a `VALID` one; `expected.json` pins each
  file's verdict and findings (code, severity, element and a message fragment), including
  the Trading Company pilots' `INVALID` result: their boundary cycles, the unattested
  `o2c.fulfillment_requested.v2`, the `procure_to_pay`/`p2p` wire domain alias and the
  unregistered StateCharts. The pilots run against the real registries.
  - The scenario documents record their diagram's semantic fingerprint, and a test
    recomputes it: a layout-only edit keeps it, a semantic edit must update it.
  - Tests check each classification table against its `.bpmn`, and each implemented
    contract against the scenario registry and the canonical matrix, in both directions.
    The scenario documents' expected-result tables now match the validator.
  - The tests never write a file; a test checks the documents and the git working tree
    are unchanged. No CI workflow changed.

- 1.0 readiness §4 assessment (#971). The §4 status table in
  `docs/architecture/version-1-readiness.md` gives each release and distribution
  criterion a status and evidence. One gap remains: published tags are not protected
  by a tag ruleset. The release-candidate check now also requires a `## <version>`
  section in `CHANGELOG.md` for a tagged release. New tests fail when the release
  workflow's upgrade gate still starts from an older minor after a version bump, and
  when the new Python classifiers in `pyproject.toml` (3.12, 3.13, 3.14) drift from
  `requires-python` or the CI matrix. Runtime behaviour is unchanged.

- Preemptive resource history in the canonical export (#909, #838 gap 4):
  - Preemptive demands, reservations, release intents and preemption results take
    an optional `owner_id`, which the codec omits when `None`. Jobs stamp it on the
    same rule as the common queue: organization-attested jobs, or the ADR-0019
    opt-in.
  - Each owner-stamped grant records a `PreemptiveOccupancy` that is closed once:
    at the effective release, or at the preemption, naming the result and the
    preempting request. A request requested again after a preemption is a new
    grant that names the one it resumes.
  - The export adds the `resource_preemption` dataset kind (contract 1.2). It never
    names another owner's request.
  - Unstamped queues persist nothing new, so canonical bytes are unchanged.

- Standalone jobs: opt-in owner stamping of the resource queue (ADR-0019 accepted; #838 gap 3).
  `SimulationJob(stamp_resource_owner=True)` fixes the flag at `initialize` and stores it in the
  job checkpoint (omitted when off); a runner configured differently from the checkpoint is
  refused, so the flag cannot change for the life of the job. With it on, the job's demands,
  reservations and release intents carry its `job_id` as owner, its grants record occupancy
  history, and its canonical export includes `resource_interval` and `resource_occupancy`
  datasets, byte-identical across retry, restart and rebuild on memory, SQLite and PostgreSQL.
  The default is unchanged: canonical runs stamp no owner and the #702 baseline is untouched.
  Unstamped records are never attributed to a job. Preemptive resources (gap 4) move to #909.

- Audit, CAPA and complaints reference domain (#738, child of #711). New
  `audit_capa_complaints` domain, admitted only by `metric_domain_catalog()`; the #702 builtin
  baseline is unchanged.
  - It covers internal audits whose findings are graded nonconformities or observations, and
    auditee disputes.
  - Customer complaints are screened for duplicates and investigated by a finite, durable pool
    of quality engineers.
  - CAPAs run from root cause and plan through implementation to effectiveness verification,
    and reopen when a check fails.
  - Every transition is guarded and recorded through the Engine. Invariants ACC-R1 to R8 are
    checked.
  - `quality.audit_nonconformity_rate` and `quality.corrective_action_on_time_rate` are derived
    from recorded transitions. `quality.customer_complaint_rate` depends on an exogenous
    delivery volume and reports `input_missing` without it.
  - Opt-in workload mode (ADR-0012) samples complaint verdict, action and CAPA effectiveness,
    with exact mechanistic claims for the on-time and complaint rates.
  - Specification: `docs/examples/audit-capa-complaints/specification.md`.

- Software delivery reference domain (#735, child of #711). New `software_delivery` domain:
  - Change requests are reviewed, built by CI on shared runners and merged. Releases roll out
    to production under a deploy lock and then wait out a bake window.
  - A failed deployment opens an incident. The on-call responder restores it by rollback or by
    hotfix, and falls back to a rollback when the hotfix fails.
  - Three finite resources bind: `ci_runner`, `production_deploy_lock` and
    `on_call_responder`. The process manifest audits at PC5.
  - The canonical job is equivalent across restarts and crashes on memory, SQLite and
    PostgreSQL.
  - Opt-in workload mode (ADR-0012) samples review, build, rollout, bake and recovery
    decisions. `engineering.change_fail_rate` and `engineering.release_success_rate` have
    mechanistic ground truth.
  - Seven Engineering metrics are derived from persisted transitions. `service_availability`
    is a labelled proxy and `error_rate` is reported as not derivable.
  - Admitted by `metric_domain_catalog()` only, so canonical byte identity (#702) is
    unchanged. See `docs/examples/software-delivery/`.

- Workforce and Recruiting reference domain (#734, part of #711). New `workforce_recruiting`
  domain: a requisition is filled with durable recruiter and interviewer capacity, one offer at a
  time, with offers that expire on a durable schedule; the hire is then followed through
  onboarding, absence, role change, notice and exit. It derives the twelve `hr.*` catalog metrics
  (eight exact, absenteeism as a labelled proxy, three reported as not derivable), exposes the
  employee experience events #748 will use, and has an opt-in, seeded workload mode with ground
  truth. It is admitted through `sose.examples.catalog.metric_domain_catalog()`; `builtin_catalog`
  and canonical byte identity (#702) are unchanged.

- Troubleshooting index and frozen diagnostic issue codes (#972, 1.0 readiness §5).
  `docs/architecture/troubleshooting.md` lists the read-only commands and every issue
  code with its meaning and diagnostic path. It also covers the common recovery
  errors that carry no code. `docs/architecture/diagnostic-issue-codes.v1.json` is
  generated from the source by `tests/support/diagnostic_issue_codes.py`.
  `tests/unit/sose/architecture/test_diagnostic_issue_codes.py` fails on an
  unreviewed added, renamed or removed code, and on a code with no troubleshooting
  row; the scan fails loudly on a code it cannot read (a non-literal or
  malformed code, or tuples wrapped from an unscanned module). The §5 status table in `docs/architecture/version-1-readiness.md` records
  each criterion. Runtime behaviour is unchanged.

- Supply Chain demand forecast (#755). Warehouse Fulfillment workload mode can issue demand
  forecasts under forecast contract v1 (ADR-0016) from a `[domain.workload.forecast]` block with
  a `period`, pre-declared policies and `min_pairs`. The demand series is the customer order
  stream (orders and units requested per bucket); each forecast is issued when its cutoff bucket
  begins, from buckets that have already ended, as an immutable `sose.forecast` record.
  `sose.workload.forecast.evaluate` computes the contract's bias, MAE, RMSE, WAPE, accuracy and
  MAPE with their ground-truth claims; the bias claim is mechanistic only for order counts under
  Poisson arrivals. P2P, Logistics, O2C, Warehouse Management, Manufacturing and MRO are
  documented as having no suitable demand series. Workload specs without a forecast block, and
  canonical mode, are byte-identical. See `docs/architecture/supply-chain-demand-forecast.md`.

- Fleet Management: dataset reproducibility (#778). Integrated tests
  (`tests/integration/sose/examples/fleet_management/test_fleet_reproducibility.py`) compare
  SHA-256 fingerprints of every exported file and the manifest for the whole pipeline (workload
  run, transactions, telemetry, anomalies, validation, export). Fingerprints are equal across
  reruns, restarts at every trigger, replays, crash recovery inside ticks, retried ingestion, and
  SQLite and PostgreSQL stores reopened at every trigger. Another seed changes the stochastic draws
  and identities but never the tables, schemas, population or horizon. Domain invariants,
  validation, verification and duplicate checks run in every scenario; a larger profile runs under
  the `slow` marker. No runtime code changed. See `docs/examples/fleet-management/reproducibility.md`.

- Fleet Management: dataset export (#777).
  `fleet_management.export.export_fleet_dataset(job, root)` writes a committed Fleet workload run
  as a Fleet dataset: the run's canonical export (entities, state-entry histories, and fuel and
  toll transactions, with declared attribute columns); the telemetry, the #776 corrupted variants
  with their provenance column and ledgers, and the #775 validation diagnostics, as versioned
  JSON Lines record tables partitioned by tenant; and a `fleet_manifest.json` of Fleet contract
  1.1 with per-file SHA-256, the telemetry policy, the anomaly manifest, the validation summaries
  and the partitioning. Intentional anomalies are classified as flagged through mark-derived
  provenance flags and allowances, never as violations. Publication is atomic (temporary
  directory, manifest last, one rename) and idempotent, and exports are byte-identical across
  runs and the memory, SQLite and PostgreSQL adapters. `read_fleet_dataset` verifies existence,
  row counts and hashes. `FleetDomainConfig` gains an `anomalies` field, omitted from JSON while
  empty, so existing configurations are unchanged. See `docs/examples/fleet-management/export.md`.

- Fleet Management: declared anomaly profiles (#776). `fleet_management.anomalies`,
  `anomaly_records` and `anomaly_variants` add six declared anomaly kinds: `absence`,
  `association_ambiguity`, `resolution_inconsistency`, `delay`, `duplication` and `revision`
  (a reversal or a correction). Scope and rates can be set per tenant, source, vehicle, record
  type and period. Selection draws from an independent `anomaly` counter stream, keyed by
  profile id and record key, so adding a profile never changes another profile's selections.
  Corrupted variants are deep copies of an untouched reference set of telemetry observations and
  fuel and toll transactions. Every changed or added row carries an `anomalies` provenance
  column, and a ledger lists every selection, absences and suppressed selections included. A
  manifest fragment records the plan, its fingerprint and the reference and variant digests.
  `FleetDatasetConfig.anomalies` accepts the six kinds; configurations with no anomalies keep
  their hashes, and canonical mode is unchanged.

- Fleet Management: high-volume telemetry (#774). `fleet_management.telemetry_generation`
  streams telemetry observations (position, odometer, speed, fuel level, ignition) derived from
  the stored vehicle and trip history.
  - A vehicle reports only inside its trip intervals, and values follow the trip's #773
    quantities and its interruptions.
  - Every draw is a `CounterRandomSource` draw keyed by vehicle or trip and sample ordinal.
  - Each record has a deterministic `observation_id`, distinct `observed_at` and
    `ingested_at`, and derived `trip_id` and `assignment_id` columns.
  - `TelemetryPolicy` adds opt-in latency, gaps, late delivery (with ingestion-time
    ordering), duplicates and odometer counter resets. Each is traceable through flags, the
    counter epoch or missing ordinals.
  - Generation is a bounded-memory stream that writes nothing to the store, so canonical mode
    is unchanged. A `slow` stress test generates over a million records with an exact count.
  - See `docs/examples/fleet-management/telemetry.md`.
- 1.0 readiness §6 assessment (#973). The §6 status table in
  `docs/architecture/version-1-readiness.md` records every performance criterion as
  met. SOSE claims no performance target. `docs/benchmarks/runtime-performance.md`
  now says so and explains why: every benchmark runner is shared. Benchmark reports
  now record `machine_info.sose` (benchmark mode, SOSE version, PostgreSQL opt-in,
  SQLite library and backend package versions), through
  `benchmarks/pytest_benchmarks/conftest.py`. The fleet telemetry doc's throughput
  figure is now labelled as an uncontrolled indication. Runtime behaviour is
  unchanged.

- Benchmarks: opt-in PostgreSQL benchmarks for PC6 recovery (#728, PR 2).
  - `test_composition_work_loop_postgres.py` times four cases: `_pending_effects()`; one
    bounded recovery pass by backlog; a restarted worker's occurrence after the previous worker
    died with an effect admitted or certified but unreleased; and one organization's occurrence
    beside others.
  - `test_composition_resource_intents_postgres.py` times three cases: intent admission and
    release by completed history; deferral, and a retry before `ready_at`; and
    `reconcile_certified` beside other organizations' links.
  - Both run only with `SOSE_BENCHMARK_POSTGRES_DSN`, reuse the local recovery workload, and
    create one namespace per round outside the timing.
  - They assert order, idempotence (a second pass or replay executes nothing), restart
    equivalence and organization isolation. There are no time thresholds.
  - On one machine, the bounded pass was dominated by PostgreSQL's full-state refresh on
    every transaction: about 7.8 s for 16 actions at 1,000 deliveries.


- Sales Pipeline pipeline forecast (#757). At each bucket's cutoff, workload mode can now issue a
  pipeline forecast of the won amount. It uses only the deals known strictly before the cutoff
  (`history.open_pipeline`).
  - A contract v1 naive forecast of the won-amount series serves as the declared baseline. Both
    forecasts are durable, immutable records written before their period starts.
  - The domain-local contract `sales_pipeline.forecast` v1 reuses the grid, registry and error
    rules of ADR-0016. `store_immutable` and `pin_policy` are now public in
    `sose.forecast.registry`.
  - Two methods are available. `historical_win_rate` estimates per-stage win rates from deals
    closed before the cutoff. `stage_weighted` uses declared probabilities, is labelled an
    assumption-based proxy and never feeds the metric.
  - Each policy is compared with the baseline by MAE, and worse results are published. The seed
    matrix is in `docs/examples/sales-pipeline/forecast.md`.
  - `sales.forecast_accuracy` is now derivable (inferable) in workload mode, and `undefined`,
    never zero, elsewhere.
  - The `forecast` block is opt-in and is left out of the serialized configuration when unset.
    Canonical runs are byte-identical.


- Archetype falsification scenarios (#795).
  `docs/architecture/organization-archetype-falsification.v1.json` adds controlled comparative
  scenarios, with a Markdown twin rendered from it. In each scenario the same domain collection,
  units and process scope are configured as Unification, Coordination, Replication and
  Diversification, and only integration, standardization, autonomy, decision rights, ownership
  and contract scope vary.
  - Expected structural observations, per-case verdicts and a discrimination matrix over the
    six archetype pairs are declared before evaluation.
  - Negative, hybrid and unclassifiable cases come with ordered hybrid/inconclusive criteria,
    so no organization is forced into a quadrant.
  - The five minimum falsifiers are validator rules with tests and counterexamples:
    `indistinct_pair`, `sector_as_definition`, `sharing_as_control`,
    `undeclared_integration_mechanism` and `holding_executes_subsidiary`.
  - Reuses the #787–#789 and #791–#794 validators and readers. No runtime or matrix change.


- Forecast contract v1 (#754, ADR-0016 Accepted): new `sose.forecast` package
  and `docs/architecture/forecast-contract.md`.
  - Policy: declared before the run, with target, demand kind, method,
    parameters, horizon, bucket grid and history source.
  - Methods: three deterministic fixed-window methods (naive, moving average,
    exponential smoothing). A window that is not fully observed is recorded as
    insufficient data, never imputed.
  - Records: immutable, with a `deterministic_id`, the policy hash, cutoff,
    period, logical issue time, exact inputs and provenance. They are written in
    the owner's transaction before the forecast period starts.
  - Guards:
    - re-issuing different content is a conflict;
    - retuning a pinned policy is refused;
    - inputs at or after the cutoff are rejected as leakage.
  - Error metrics (bias, MAE, RMSE, WAPE and accuracy, MAPE) treat zero
    denominators and missing actuals as ineligible. A MECHANISTIC zero-bias
    claim is available only under a declared Poisson demand model.
  - Pipeline forecasts are reserved and refused.

  The change is purely additive: canonical runs, the export contract and the v1
  freezes are unchanged.

- Executable getting-started path (#974, 1.0 readiness §7).
  `tests/unit/sose/examples/tutorial_job/test_first_domain_guide.py` runs the Python
  blocks of `docs/getting-started/first-domain.md` and fails if they import anything
  but `sose.api` and `sose.backends.simpy`; `tests/unit/sose/cli/test_readme_quickstart.py`
  runs the README quickstart commands; `tests/unit/sose/architecture/test_public_api_tiers_doc.py`
  checks that the advanced modules named in `public-api.md` exist. The guide now
  passes the required `owner_id` to `Engine` and shows a restart built from public
  APIs instead of the `sose.testing` helper. The §7 status table in
  `docs/architecture/version-1-readiness.md` records each criterion. Runtime
  behaviour is unchanged.

- Organization reference catalog (#796).
  `docs/architecture/organization-reference-catalog.v1.json` is a versioned, closed catalog of
  the #779 organization reference models, with a Markdown twin rendered from it. It holds:
  - sources: external frameworks mirrored from the #785 registry, and pinned SOSE documents;
  - concepts bound to #787/#788/#789 terms and SOSE domains;
  - the four anchor archetypes as `proposed_archetype`;
  - typed relations, and evidence claims with status (external reference, SOSE executable,
    observed, inferable, assumed, proposed, unknown), confidence, scope, caveats and provenance.

  What it enforces:
  - The schema is closed and ids are stable. Broken references, missing versions, claims
    without provenance, incompatible statuses and admitted proposed archetypes are rejected.
    Each rejection code has counterexamples that yield exactly that code.
  - Tests prove a `proposed_archetype` never implies an admitted OrganizationDefinition.
  - Canonical serialization and the SHA-256 fingerprint are deterministic: reordering sets
    never changes the digest, and semantic changes do.
  - It reuses the #785, #788, #790 and #791–#794 validators and readers. DomainCatalog,
    ProcessManifest, OrganizationDefinition and the runtime are unchanged.


- Operations demand forecast (#756). MRO workload mode now has opt-in forecasts of maintenance
  demand, built from the seeded arrival process: work orders requested and requested repair
  minutes. They reuse the #755 `[domain.workload.forecast]` block and the ADR-0016 contract
  unchanged.
  - A forecast policy can declare, before the run, a `baseline` policy with the same target and
    horizon. `evaluate` then reports a paired comparison on their common buckets
    (`relative_mae`, `mae_skill`).
  - `docs/architecture/operations-demand-forecast.md` documents the admissibility audit:
    Manufacturing is excluded because its orders are a plan, and Warehouse Fulfillment is already
    used by #755. It also documents a seed matrix that includes a run worse than the naive
    baseline, and restart reproduction on SQLite and PostgreSQL.
  - Canonical mode, and specs without `baseline`, serialize exactly as before.


- Fleet Management: batch validation (#775). `fleet_management.validation.validate_partition`
  checks the referential and temporal consistency of one tenant partition of a Fleet store and
  one telemetry batch; `validate_store` runs it for every tenant. It composes `check_history`
  (#769) and the record validators with new rules: references to tenant, fleet, vehicle, driver,
  assignment, trip, transaction and work order within the tenant (FLEET-R1); FLEET-T3 for
  assignments and transactions; `MNT-WINDOW` for maintenance links; and telemetry correlation,
  ingestion, window and FLEET-T5, all by event time, never by ingestion order. Each diagnostic
  names its subject and rule and is a `violation`, `unresolved` (a legitimately unknown
  association) or `flagged` (an `Allowance` keyed by provenance flags). Reports are
  deterministic and identical on memory, SQLite and PostgreSQL, and validation never writes or
  repairs a record. Workload runs now draw telemetry from the job engine's own random source
  (`telemetry_generation.engine_telemetry`, `workload_telemetry.job_telemetry`), and
  `workload_telemetry.validate_job` validates a run with its telemetry. `check_history` no longer
  crashes on a trip whose vehicle is not recorded. See `docs/examples/fleet-management/validation.md`.

- Fleet workload mode (#772). Fleet Management gains a `DomainDefinition`
  (`sose.examples.fleet_management.definition`, not registered in a catalog) and an opt-in
  workload mode:
  - Trip requests arrive through the ADR-0012 workload driver and are routed by arrival index
    to staffed vehicles.
  - They are served through the Fleet assignment, trip, vehicle and MRO-maintenance lifecycles
    and the #769 reactions. Branches are drawn by the #761 runtime from the charts' own weights.
  - New `workload_checks.check_job` runs `check_history` per tenant plus request and trip
    invariants. New `workload_truth.assess_job` gives branch-share MECHANISTIC claims.
  - Runs are deterministic by seed and equivalent under restart, replay and crash on memory,
    SQLite and PostgreSQL. Canonical mode records only the population.
  - Weight overrides are not supported yet, because #698 decision points only apply to the
    workload case.


- Matrix reconciliation (#797). The canonical × domain × organization matrix moves to revision
  `1.1.0`; `schema_version` stays 1.
  - Its ten organizations are reclassified, not replaced, from "proposed archetypes" to
    domain-composition templates with verdict `inconclusive`. Under the ordered #795 criteria,
    `single_unit` applies, because no component is bound to a #787 unit; and F2 forbids
    reading a quadrant from the sector. Each records its justification, the #790 disposition
    and the #796 catalog archetype.
  - The four #790–#796 reference archetypes are mapped to SOSE domains. Each mapping carries
    the catalog relation, #791–#794 capabilities, evidence levels, scope, audited
    ProcessManifest maturity, Trading Company flow evidence and pinned sources.
  - The Trading Company flows are recorded as boundary/process evidence, not proof of a whole
    organization.
  - Coverage gaps and unclassified organizations are listed. #494–#496 stay the authority
    over composition and runtime.
  - A new validator (`test_canonical_domain_organization_matrix_reconciliation.py`) re-derives
    every reconciled field from the pinned documents and has one counterexample per rule.
  - The organization reference catalog moves to `1.1.0`. It pins the #795 scenarios as a
    source, adds an observed claim for the reclassification, restates the reconciliation gap
    and updates its fingerprint.


- MRO workload mode (#743, ADR-0012). The MRO reference accepts an opt-in
  `[domain.workload]`: a population of work orders
  (`mro_workload_work_order`, its own chart with a `pending` pre-arrival
  state) arrives at configured times. Each order is released or cancelled at
  the sampled `planning` decision (the canonical weights 0.98/0.02,
  overridable). Released orders are kitted first come first served from the
  durable `spare_parts` container; a shortage raises a `part_demand` restocked
  after `part_lead_minutes`. Orders then take a `technician` and a
  `maintenance_bay`; AOG orders may preempt a ROUTINE order's bay, which is
  interrupted until it gets a bay again. Each order completes exactly when its
  time in progress reaches `repair_minutes`. Readiness, interruption and
  resumption are deterministic, never sampled. MRO invariants cover capacity,
  a single terminal state, work and part conservation, release on close-out
  and interruption only by preemption. The canonical MRO reference and the
  frozen v1 MRO evidence are unchanged.

- 1.0 readiness §8 assessment (#975). The §8 status table in
  `docs/architecture/version-1-readiness.md` re-evaluates Money, TemporalCapacity,
  QualifiedResource and the generic inventory ledger against the v0.8 decision, and
  the ADR-0021 debt edges, each with a recommendation for a maintainer decision.
  `tests/unit/sose/architecture/test_unpromoted_abstractions.py` fails if one of the
  four abstractions appears in `sose.core` or `sose.api.__all__`. Runtime behaviour
  is unchanged.

- Fault injection at the export boundary (#707, PR 2). `sose inject-faults`
  (`sose.sinks.fault_export.inject_partition`) reads a published canonical export partition. It
  writes a seeded, faulted copy of every dataset under
  `sose_faults/v1/run_id=…/next_tick=…/profile_id=…/mode=<faulted|control>/`.
  - Each copy carries its fault ledger, a provenance link to the canonical batch, the expected
    and measured data-quality counts, and the declared denominators
    (`sose.export.faults.DENOMINATORS`). `faults.json` is written last, as the commit marker.
  - Publication is idempotent. A retry or restart resumes to the same bytes, and a duplicated,
    lost or changed fault file is refused, never overwritten.
  - `--control` writes the comparable fault-free baseline.
  - The job store and the canonical export are never written, and an output directory inside
    the canonical tree is refused.
  - The new row-level detection (`detect`, `expected_findings`) locates every injected defect.
    A copy whose detected defects differ from its ledger is not published.


- Storefront reference domain (#737). New `storefront` domain, registered in
  `metric_domain_catalog()`:
  - sessions with product views and cart add/remove;
  - checkout with an all-or-nothing hold on SKU allocation, the one finite resource, which
    refuses rivals;
  - payment authorize/decline with reasons, and order placement;
  - cancellations and returns with reasons.

  Fulfilment is left to `order_to_cash` / `warehouse_fulfillment` through a declared order
  hand-over bridge. The domain also has:
  - a PC5 process audit and invariants SF-01..SF-04;
  - 15 `ecommerce.*` and 3 `storefront.*` metrics, each with formula, timestamp basis and
    EvidenceClass; the metrics that cannot be derived and the net-merchandise-value proxy
    are labelled;
  - the canonical job on memory, SQLite and PostgreSQL, equivalent across restart and crash;
  - an opt-in ADR-0012 workload whose cart-add, return and authorization rates pass
    mechanistic ground-truth claims.

  Canonical output is byte-identical.


- Export fault injection, contract layer (#707; ADR-0015 and TRD-0009
  Accepted). The new `sose.export.faults` package injects five fault types into
  a copy of canonical export rows, never into persistence or canonical files:
  duplicate, late arrival, missing value, invalid value and schema violation.
  It provides:
  - `parse_profile` for a versioned `FaultProfile`;
  - `apply_faults`, with seeded, order-independent selection, a control mode
    and no input mutation;
  - a fault ledger linking each fault to its original row, with
    `ledger_header`;
  - `measure` and `expected_counts`, each with declared numerators and
    denominators.

  CLI and producer wiring follow in a later PR.
- Unit economics (#741). New read-only projector `sose.unit_economics` derives `finance.cac`,
  `finance.ltv`, `finance.cac_payback_months`, `finance.ltv_cac_ratio` and
  `hr.revenue_per_employee`, plus a separate `hr.revenue_per_fte` variant. Its sources are
  `marketing_funnel` campaign spend, `sales_pipeline` contracts, `workforce_recruiting`
  employment spans and recognized revenue from the #740 financial report.
  - All four acquisition metrics read one cohort: accounts whose first signed contract is new
    business in a half-open window.
  - CAC is blended and period-matched. LTV is booked value to an explicit horizon. Payback uses
    straight-line contract value. Revenue per employee divides by time-weighted headcount and
    is never mixed with FTE.
  - Each result carries derivability, evidence class, the sources it read (with how far each
    was observed), coverage and a reason.
  - Missing, duplicated, misdated, mixed-currency or not-yet-observed sources are
    `not_calculable`, and empty cohorts are `undefined`, never 0.
  - On main all five are proxies, because sales cost, recurring revenue, margin, retention and
    FTE are not modelled. See `docs/architecture/unit-economics.md`.


- Canonical byte-identity gate (#702, ADR-0012): a unit test reruns the canonical
  recurring job of all 28 built-in domains and compares every persisted
  collection (entities, ordered events, commands, scheduled work, resource,
  store, container, job, sink and boundary records) with a baseline generated
  from the pre-ADR-0012 source commit `47c5b324`. All 28 domains match. Mutation
  tests show that a changed attribute, a reordered event log, a changed
  configuration default and a failed run are each detected. See
  `docs/testing/canonical-byte-identity.md`.

- Subscription lifecycle source for unit economics (#963, part of #941). A new
  source contract in `sose.unit_economics` (`SubscriptionEvent`, `SubscriptionFacts`,
  `CostOfRevenue`; `cost_of_revenue_from_report` in `sose.unit_economics.subscriptions`) carries start, renewal, expansion,
  contraction and churn events per account with owner, currency and provenance, and
  cost of revenue per account or per period (cost of goods sold from the #740 report).
  `measure_unit_economics(..., subscriptions=, cost_of_revenue=)` then derives
  `finance.ltv` from observed accrued margin, margin-based `finance.cac_payback_months`
  and `finance.ltv_cac_ratio`, and a separate `finance.ltv_projected` (always a proxy,
  `assumed`, never reported as observed). Cash cost is never netted against accrued
  revenue, and a missing price, cost period or currency is `not_calculable`, never 0.
  No domain feeds the contract yet, so LTV, payback and LTV/CAC stay proxies on main and
  `finance.ltv_projected` is `not_derivable` there; without the
  new arguments results are unchanged apart from the new `finance.ltv_projected`
  (`not_calculable`). No domain, persisted row or canonical byte changes. See
  `docs/architecture/unit-economics.md`.

- Behavioral response contract v1 (#745, ADR-0014 Accepted). The new
  `sose.survey` package has typed, validated models for synthetic survey
  responses driven by simulated operational experience:
  - separate CSAT (1–5), NPS (0–10), CES (1–7) and engagement (1–5)
    instruments, each with its own metric;
  - an ordered-logit score over declared experience signals, with no fixed
    distributions, no leakage and no imputation;
  - explicit MCAR, MAR or MNAR non-response;
  - seeded, order-independent draws keyed by respondent and case identity;
  - records labelled `synthetic` and `assumed`, with model version, parameter
    hash and seed.

  Only MECHANISTIC and INVARIANT claims are accepted. The contract is
  `docs/architecture/behavioral-response-contract.md`, with an example model
  and responses. No domain behaviour or persisted data changes.
- Workforce employee engagement from experience (#748, ADR-0014). `workforce_recruiting` can now
  derive synthetic employee engagement through the behavioral response contract.
  - The model is the versioned `workforce-employee-engagement-v1`. It reads each employee's
    experience events as persisted by the domain.
  - Leavers stay in the population, so survivorship bias is avoided. Surveys sample at their
    scheduled instants, not at the end of the run.
  - Engagement is reported with its model provenance and labelled as synthetic, never as
    observed truth. See `docs/architecture/workforce-engagement-experience.md`.


- Subscription SaaS synthetic CSAT, NPS and lifecycle health (#747, ADR-0014).
  `sose.examples.subscription_saas.survey` binds the behavioral response contract
  (#745) to the persisted subscription lifecycle. The respondent is the customer
  account (`customer_id`), never the subscription or a person.
  - Plan-change CSAT (`saas-plan-change-csat` 1.0, 1–5, MAR non-response): one record
    per applied change whose entitlement switch was committed.
  - Relationship NPS (`saas-relationship-nps` 1.0, 0–10, MCAR): one record per account
    with a subscription not ended by the window end.
  - Signals come only from persisted facts: the wait between applying a change and its
    entitlement switch, and tenure. Cancellation is deliberately not a survey signal.
  - Lifecycle health (`saas-lifecycle-health` 1.0) is a derived composite on 0–100 with
    assumed weights. It reads no survey response and is labelled not observed.

  `job_experience_metrics(job)` reports each metric with coverage by exclusion reason; a
  metric is `None` unless coverage is exact. Responses are seeded by the job's
  `random_seed`, identical after a restart, and computed on demand without being
  written to the store. Usage, billing, renewals, request time and individual persons
  are not persisted; they are documented as gaps and not proxied. See
  `docs/architecture/subscription-saas-survey-experience.md`.
- Seeded workload mode for domain references (#697, ADR-0012, PRD-0007,
  TRD-0007). A `[domain.workload]` section declares an arrival process
  (`poisson`, `deterministic` or an explicit `schedule`), a horizon and optional
  per-case attribute distributions (`sose.workload.WorkloadSpec`). Before each tick
  advance, the job creates every case due in that tick through the domain's
  `WorkloadSupport` and schedules its arrival as durable `ScheduledWork`. The
  arrival is the case's first recorded transition, at its exact logical time.
  Every draw is keyed by seed, domain, stream and case index. The seed is fixed at
  initialization, and the workload is bootstrap-only.
  `tutorial_job` is the first domain with workload support. A domain without it
  refuses a workload before anything is written. `sose validate`, `sose plan` and
  `sose domains --name` report the workload. `SimulationJobState.workload_json` is
  omitted from the codec when `None`, so canonical jobs keep their bytes.

  Sampled transitions (#698): a `WorkloadSupport` declares decision points
  (`sose.workload.DecisionPoint`), and its reconciler calls `run.decide(...)` to
  choose among the enabled candidate events with the chart's declared weights or
  `[domain.workload.decisions.<point>]` overrides within declared bounds; 0/1
  weights force a path. Candidates without an explicit weight, or excluded from
  sampling, are refused. Draws are keyed by the fixed seed, case, point and visit,
  not by tick. The tutorial reference samples admission (start or cancel).

  Ground truth for workload runs (#699): `sose.workload.ground_truth.assess_job(job)` reports
  invariant claims (index continuity, one arrival per case, arrival replay from
  the seed, legal transition chains, horizon) and mechanistic claims derived from
  the configuration (Poisson or deterministic arrival counts, decision shares at
  always-enabled points) with a tolerance fixed before the run by a
  `StatisticalRule`. Claims without a derivable expectation or with too small a
  sample are reported as ineligible. `pool_results` counts outcomes per claim
  across seeds.

  ITSM workload mode (#700, PR 1): `itsm` accepts a `[domain.workload]`. Each
  workload incident (`itsm_workload_incident`, its own chart) is triaged, queues
  for a finite `support_agent` resource, is worked for its `handle_minutes` (an
  exact scheduled transition), and is then resolved or escalated (`outcome`
  decision, resolve 0.8 / escalate 0.2). An escalated incident waits for an
  `escalation_manager` and is resolved `escalation_minutes` later. A resolved
  incident is closed or reopened (`closure` decision, close 0.9 / reopen 0.1); a
  reopened one queues for an agent again. The canonical `itsm_incident` reference
  is unchanged. Decision visits may be any non-negative integer below the case's
  version; ITSM keys them by the case version at the decision.

  ITSM support metrics and offered load (#700, PR 2):
  `sose.examples.itsm.workload_metrics.job_support_metrics(job)` computes these
  metrics from persisted transitions and reservation intervals only:
  - volume;
  - first response (arrival to first assignment) and resolution time;
  - escalation and reopen rates;
  - first-response SLA breach against the configured `sla_delay`;
  - backlog over time;
  - per-resource utilization, with intervals still open at the window end cut there.

  The ITSM workload records each reservation release as an
  `itsm_workload.reservation_released` event.

  A domain can now declare its per-case service model with
  `WorkloadSupport.service_model` (see `sose.workload.service.attribute_service_model`).
  This makes the `workload.mechanistic.offered_load` claim eligible: it compares
  the offered erlangs with λ·E[S] (compound-Poisson tolerance), or with N·E[S]
  for fixed arrivals. ITSM declares `handle_minutes` (default 30).

  Limitations:
  - Durations that end at a reconciler action are quantized by `tick_step`.
  - A domain warehouse and attested jobs are not supported in workload mode yet.

- Marketing-to-sales lead bridge with cohort-matched attribution (#962, part of
  #941): a `sales_pipeline` case may name its `marketing_funnel` lead
  (`SalesCase.marketing_lead`, a `MarketingLeadLink` with lead id, owner and
  provenance), stored on the sales lead as `marketing_lead`; unset, it is omitted, so
  canonical bytes are unchanged. `sose.unit_economics.bridge` adapts the links and
  marketing leads, and `sose.unit_economics.attribution.attribute_cohorts` reports CAC
  and payback per campaign cohort of the window, with `unbridged` and `unresolved`
  buckets that are never attributed by guess. A campaign without a cost item has a
  `not_calculable` CAC, never 0. Attribution is `derived` when every acquired account
  is bridged; the per-cohort CAC and payback stay proxies (marketing-only cost,
  contract value rather than margin). See `docs/architecture/unit-economics.md`.

- ITSM customer contacts and exact first-contact resolution (#709).
  - Contact records:
    - ITSM workload runs whose spec declares the new `customer` attribute record
      customer contacts as append-only `itsm_workload.contact_received` and
      `itsm_workload.contact_responded` events.
    - Each contact has its own deterministic identity and links to its incident
      and customer.
    - A contact comes from the arrival, from a reopen, or from the new sampled
      `follow_up` decision (declared weights 0.25 and 0.75, overridable).
    - Contacts are recorded before the transitions that follow from them, so
      restarts and retried ticks neither lose nor duplicate them.
  - Metrics: `sose.examples.itsm.contact_metrics.job_contact_metrics` derives,
    only from persisted records:
    - contacts per incident;
    - contact response times;
    - exact first-contact resolution: closed within a declared window (default
      24h) with a single contact.

    It reports non-exact results when customer identity or contact linkage is
    missing. The "no escalation and no reopen" proxy is retired.
  - Unchanged: canonical mode, and workload runs without `customer` (TRD-0007
    §14.3).
- ITSM synthetic CSAT and customer effort (#746, ADR-0014). `sose.examples.itsm.survey`
  binds the behavioral response contract (#745) to closed ITSM workload incidents that
  have a customer identity. Scores come only from persisted experience
  (`sose.examples.itsm.experience`): time to first resolution, escalation, reopen,
  first-response SLA breach and repeat contacts. Two versioned, explicitly assumed
  models ship as package data under `src/sose/examples/itsm/survey_models/`:
  `itsm-workload-csat` 1.0 (1–5, MAR non-response) and `itsm-workload-ces` 1.0 (1–7,
  MCAR). `job_survey_metrics(job)` reports CSAT top-two-box, CES mean, response rate
  and coverage (open, without customer, unavailable, non-response); the metric is
  `None` unless coverage is exact. Responses are seeded by the workload seed, identical
  after a restart, labelled synthetic and assumed, and computed on demand without being
  written to the store. Canonical mode, workload runs and contact-defined FCR (#709)
  are unchanged. See `docs/architecture/itsm-survey-experience.md`.
- Warehouse Fulfillment workload mode (#744, ADR-0012): `warehouse_fulfillment`
  accepts an opt-in `[domain.workload]`. Workload orders (`warehouse_workload_order`,
  with their own chart and a `pending` pre-arrival state) arrive at their configured
  time and carry a declared promise (`promise_hours` sets `promised_by`).
  - Stock: orders allocate from workload-owned inventory lots through the domain's
    allocation chart, in full, in part (the rest short) or not at all (stocked out).
    Stock is a constraint, never a sampled decision.
  - Decision: at `confirmation` (confirm 0.9 / cancel 0.1, overridable) an order is
    confirmed or cancelled; a cancellation releases its stock.
  - Resources: pick, pack and ship each queue for the domain's finite
    `fulfillment_picker`, `packing_station` and `shipping_dock` (canonical
    capacities) and end exactly `<stage>_minutes` after the grant.
  - `workload_metrics` checks per-order and aggregate invariants: unit
    conservation, one terminal state, stage order with exact ends, capacity,
    allocation exclusivity and lot stock conservation.
  - It also derives cycle time, on-time rate, fill rate, throughput and
    reservation-based utilization from persisted data.
  - The canonical `warehouse_fulfillment_order` reference is byte-identical.

- Baseline audit of organization, domain and composition assets (#784):
  `docs/architecture/organization-assets-baseline-audit.md` classifies each
  asset by evidence class (executed, contract, normative, hypothesis, historical,
  gap), lists where the organization matrix Markdown, its JSON and the code
  diverge, and names the gaps the organization epic must close. A test checks
  that every cited path and symbol exists, that the matrix Markdown matches its
  v1 JSON, and that every domain and contract named in the dated §4.2/§4.3
  snapshot tables exists; `scripts/organization_assets_audit_tables.py` prints
  their current values.
- Attested, independently triggered component jobs (#496, P496-B):
  `sose.composition.organization_jobs.build_attested_component_jobs` runs every
  `ScheduledJob` of an admitted organization as its own `SimulationJob` behind its own
  job-scoped lease. Each job's checkpoint carries an immutable
  `OrganizationJobAttestation`. The binding is fail-closed: a runner with another
  binding is refused before it claims, and `observe_organization_jobs` reports
  `attested`. `SimulationJobState.organization_attestation` is optional and omitted
  from the codec when `None`, so existing checkpoints keep their bytes.
  `PersistentJobRunner.initialize` registers a job under its lease.
  `AttestedComponentJob.run_scheduled_trigger(scheduled_for=...)` runs one scheduled
  slot under the trigger identity `<ScheduledJob.trigger_namespace>:scheduled:<UTC
  slot>`. It is the only scheduling path for an attested job: the `job_id`-based
  `run_scheduled_trigger` refuses one. Replaying a completed slot returns its
  record; a slot left open by a dead worker needs `recover=True`.

  Limitations:
  - **Definition changes need re-attestation.** Any change to the admitted
    definition, including a new fingerprint or a `config_epoch` bump, makes existing
    attested jobs refuse to run until they are re-attested.
    `sose.composition.organization_reattest.reattest_component_jobs` does that as an
    explicit compare-and-swap. It checks every job (same component identity, exact
    `expected_previous`, no occurrence in flight) before writing anything, then
    rewrites each attestation under the job's own scoped lease. The rewrite is per
    job: after a failure partway, running the same call again converges.
  - **One job per component.** A component job must use its component's owner as
    its `job_id`.
  - **No downgrade.** Once a namespace holds an attested checkpoint, an older SOSE
    cannot read that namespace.

- Sales Pipeline workload mode (#732, ADR-0012). The domain now offers an opt-in workload
  mode. Each case is one deal (`sales_workload_deal`): a lead that, once qualified, becomes an
  opportunity of the same case. Deals arrive by seed and contend for each rep's finite
  portfolio capacity. Four decision points are sampled with declared weights: qualification,
  proposal, negotiation and close. A win still needs a signed contract, and every contract
  carries the drawn amount less its discount. `workload_invariants` reports violations of
  capacity, holding, release, delay and outcome. The decision rates have eligible
  ground-truth claims, and a biased draw fails its claim. Runs are deterministic by seed. On
  memory, SQLite and PostgreSQL a restarted, replayed or crashed job ends the same as an
  uninterrupted one. The canonical job is byte-identical with or without workload support,
  and the domain stays out of `builtin_catalog`. See specification section 17.


- Sales Pipeline reference domain (#732, workload mode pending). New executable domain
  `sose.examples.sales_pipeline`: leads, opportunities and contracts as StateCharts, a durable
  portfolio-capacity resource per sales rep, and quotas as exogenous input. It runs as a
  recurring job on memory, SQLite and PostgreSQL and is admitted by the new
  `sose.examples.catalog.metric_domain_catalog()`, not by `builtin_catalog`, so the #702
  canonical byte-identity baseline is unchanged. `history.open_pipeline` rebuilds opportunity
  stage, amount and expected close as of any instant without reading later facts (the base for
  #757), and `invariants.check_invariants` reports violations by specification id. The twenty
  `sales.*` metrics are declared with formula, timestamp, evidence class and derivability:
  twelve derivable, three proxies (bookings, not revenue), four that need quotas or assumed
  stage probabilities, and forecast accuracy not derivable until #757. See
  `docs/examples/sales-pipeline/`.

- Fleet Management: typed core entities (#763). `FleetTenant`, `FleetFleet`,
  `FleetVehicle` and `FleetDriver` (`sose.examples.fleet_management.entities`) are typed
  `Entity` classes.
  - `validate_entity` checks attributes against the vocabulary and recomputes each
    deterministic identity from `(tenant_id, ordinal)`.
  - `persist_population` validates every entity before the FLEET-R1 tenant-isolation
    check, and saves nothing if any entity fails.
  - `tenant_entity` and the now-typed `tenant_entities` are tenant-scoped reads on
    memory, SQLite and PostgreSQL.
  - No entity has a StateChart until the vehicle lifecycle (#765).
  - `fixture_population` builds small seeded populations for tests.
  - Labels, tank capacity and a vehicle's required licence class are derived from the
    ordinal or the vehicle class, and are no longer stored on population records.

  No random draw, identity or configuration hash changes. See
  `docs/examples/fleet-management/entities.md`.
- Marketing funnel reference domain (#733, child of #711). New executable domain
  `sose.examples.marketing_funnel`:
  - Campaigns with daily budgets and live periods bring visitors whose website sessions carry
    campaign provenance. A visitor may convert in a session by lead form or product signup.
  - A lead is nurtured by email (deliver, bounce, open, click, unsubscribe) and scored. It
    becomes an MQL or is recycled, then sales accepts it (SQL) or rejects it.
  - `stop_campaign` ends a live campaign or cancels a planned one, cancelling the traffic it
    would still bring and discarding its queued emails.
  - Canonical and opt-in workload modes (ADR-0012) share one process. Twelve of the 18
    `marketing.*` metrics are derived from persisted transitions with formula, timestamps and
    evidence class. The six revenue, customer and brand-search metrics are reported as not
    derivable, never 0. Five rates have mechanistic ground truth.
  - The domain records the visitors and signups behind `product.signup_conversion_rate` and
    documents the bridge that would make it derivable.
  - Admitted by `metric_domain_catalog()`, not `builtin_catalog()`, so canonical byte identity
    (#702) is unchanged. Restart and crash equivalence is tested on memory, SQLite and
    PostgreSQL. See `docs/examples/marketing-funnel/`.


- Registry of external organization reference frameworks (#785):
  `docs/architecture/organization-reference-frameworks.md` and its
  machine-readable `organization-reference-frameworks.v1.json` (registry 1.0.0)
  record 12 sources:
  - MIT CISR operating models;
  - APQC PCF v8.0 and its sector versions;
  - ASCM SCOR DS;
  - ANSI/ISA-95.00.01-2025;
  - IEC 62264;
  - TM Forum eTOM v26.0;
  - BIAN Service Landscape v14.0;
  - ISO 37000:2021 and ISO 37004:2023;
  - ISO/DIS 37014 (cited only as a draft);
  - the Dynamics 365 organization hierarchy (illustrative only).

  Each entry gives its authority, edition, date, category, status, usage
  limits, citation rule, a derived claim gate and its confidence. No primary
  source has been checked yet: unverified metadata is recorded as gaps, never
  guessed, and entries missing an edition or date are blocked from citation. A
  test keeps the Markdown and the JSON in sync and enforces these rules.
- Domain Warehouse and entity projection benchmarks (#725, part of #610):
  `benchmarks/pytest_benchmarks/test_domain_warehouse.py` times `DomainWarehouse.apply`
  for six outcomes (first application, next version, identical replay, superseded older
  version, identity conflict, version conflict). It also times point lookup and
  enumeration, straight from the warehouse or through the read-your-writes view as the
  pending delivery backlog grows, and `DomainMutationOutbox.flush()` over a deterministic
  mixed backlog. Memory, SQLite and PostgreSQL warehouses run the same workloads;
  PostgreSQL is opt-in through `SOSE_BENCHMARK_POSTGRES_DSN`. Every result, rejection and
  final entity version is asserted. No production code changed.

- Persistence benchmarks (#719): new pytest-benchmark families for persistence:
  - write batching: one transaction against one transaction per entity;
  - point and collection reads outside a read snapshot, with copy semantics asserted
    and allocation peaks recorded;
  - read cache states on file adapters: warm, invalidated by an independent writer,
    and reopen/recovery;
  - the cost of committed-history growth;
  - an opt-in PostgreSQL file (`SOSE_BENCHMARK_POSTGRES_DSN`) with the same workloads
    plus concurrent writers on disjoint entities.

  No timing thresholds. Results record the adapter and cardinalities.
- Multi-organization isolation and rebuild on SQLite and PostgreSQL (#718, #496).
  `test_organization_multiorg_equivalence` checks organizations interleaved in one
  namespace (disjoint domains) and in separate namespaces (same domains), in one process
  and with concurrent OS workers: a crash in one organization while the other keeps
  running, with recovery refused until explicitly requested; two workers racing for one
  job; reopened stores with the same snapshot, digest and causal DAG; and two
  organizations' boundary messages with lease expiry and reclaim. Each organization is
  compared with its own solo reference (snapshot plus every durable record). Two
  organizations running the same domain in one namespace are out of contract, and the
  snapshot refuses them.

- Organization snapshot conformance (#717, #496). `snapshot_organization` now fails
  closed when an attributed transition's `event_id` names more than one event in
  the read view (memory and SQLite incremental accept a repeated id on write;
  PostgreSQL refuses it). The digest of valid state is unchanged. A new conformance
  suite on memory, SQLite incremental and PostgreSQL covers owner and type
  attribution, one StateChart type shared by two owners, machines moved only
  outside the organization staying unattributed, checkpoints attested to another
  binding, ownerless and foreign resource records, a pending release intent not
  reported as a release, read-only access and the canonical digest form. The
  architecture note documents each field's source and the snapshot's temporal
  scope: one coherent read of one store, not a global cut of the components' clocks.

- Canonical organization snapshot (#496):
  `sose.composition.organization_snapshot.snapshot_organization` projects one
  coherent `read_snapshot()` view onto the admitted components. It includes each
  owner's machines: they are attributed by the owner's transition events and checked
  against the stored state, and a machine that any other owner also moved fails
  closed. It also includes the transition events, scheduled work and pending
  commands, the
  declared jobs (with `attested`), the organization's owner-qualified boundary
  messages, and a digest. The same durable state gives the same digest on every
  adapter and after a restart. Resources and physical pools are not included.

- Fleet Management: integrated scenarios and causality between lifecycles (#769). Five seeded
  scenarios run assignments, trips, vehicles, MRO work orders, and fuel and toll records
  together through the real Engine: regular operation, plus four alternatives (scheduled
  maintenance, breakdown, vehicle transfer and late transactions).
  - Cross-lifecycle effects are explicit reactions recorded as `fleet.reaction` events: breakdown
    fault, fault triage, fault work order, return to service and assignment transfer. Each
    records its cause, its declared effects and any sampled decision.
  - `provenance()` traces any event back to its root from the store alone.
  - `check_history()` verifies the hard Fleet invariants and the causal-order rules (CAUSE-1,
    CAUSE-2) over a stored history.
  - On memory, SQLite and PostgreSQL the scenarios replay without writing anything, and they
    end with the uninterrupted history after a restart or a crash. See
    `docs/examples/fleet-management/scenarios.md`.


- Fleet Management: fuel and toll transactions (#767). `fleet_fuel_transaction` and
  `fleet_toll_transaction` are immutable third-party evidence without a lifecycle, recorded
  through the Engine with one `fleet.*_transaction_recorded` event. Amounts are integer minor
  units in the tenant's currency (converted exactly with the `sose.accounting` rule) and volumes
  are integer millilitres; `occurred_at`, the issuer's `recorded_at`/`posted_at` and the ingestion
  instant are explicit and ordered. Identity is tenant, source and `external_id`, so a redelivery
  is recorded once and changed values are refused. Reversals and corrections are new records that
  supersede one record each, forming a chain whose status and effective values are derived;
  double postings are kept and grouped. An unresolved vehicle is `null`; the trip (#766 `trip_at`)
  and the driver (assignment in force) are derived, never stored. A purchase changes no vehicle,
  trip or fuel level. See `docs/examples/fleet-management/transactions.md`.

- Fleet Management: trip lifecycle (#766). Adds the `fleet_trip` aggregate (`trip_id` scoped by
  vehicle and ordinal) and a flat `TripChart` (`planned`, `in_progress`, `interrupted`,
  `completed`, `aborted`, `cancelled`). A trip is planned under a scheduled or active assignment
  and starts only while the assignment is active and the vehicle is `assigned`. Transitions record
  `departed_at`, `arrived_at` and interruptions at logical time, and guards keep them in order. The
  trip step precedes the vehicle's `depart` / `arrive`, both correlated by the trip id. Only the two
  process branches are sampled through `Engine.choose_transition` (`trip_progress`,
  `trip_interruption`); `start` and `cancel` are deterministic. Activity intervals and the trip of
  an observation (`trip_at`) are derived, not stored. Replay writes nothing, an interrupted step
  completes when called again, and a restarted engine continues the same history on memory, SQLite
  and PostgreSQL. See `docs/examples/fleet-management/trip-lifecycle.md`.

- Fleet Management: assignment history (#764). Adds the `fleet_assignment` aggregate
  and `AssignmentChart` (`scheduled`, `active`, `ended`, `cancelled`). Driver-to-vehicle
  assignments use half-open `[valid_from, valid_to)` intervals with exclusivity per
  vehicle (FLEET-X1) and per driver (FLEET-X2); coincident boundaries are allowed and
  open intervals block later starts. Effective time and recording time stay apart, and
  `history(known_at=)` / `effective_at()` rebuild the history as it was known at any
  recording instant. Transfers keep the tenant and link the new assignment to the old
  one (`transferred_from`) without changing past records. Every change runs as `Engine`
  transitions and drives the vehicle chart's `assign` / `release` with the right
  `assignment_open`; replaying a step writes nothing and an interrupted step completes
  when called again. See `docs/examples/fleet-management/assignment-history.md`.
  Canonical mode and the dataset-v1 fixtures are unchanged.

- Fleet Management: maintenance composed with MRO (#768). Fleet sends a vehicle to MRO and back
  without copying MRO's lifecycle: `build_composed_registry()` runs the Fleet charts and MRO's own
  `WorkOrderChart` and `PartDemandChart` in one `Engine`. Fleet owns only an immutable
  `fleet_maintenance` record linking a vehicle to an MRO work order, the vehicle's
  `schedule_maintenance` / `maintenance_completed` events, and maintenance windows derived from the
  vehicle's state changes (`windows`, `window_at`). `raise_work_order` records a planned MRO work
  order and its part demand, `link_work_order` attaches an existing one, and
  `reconcile_maintenance` returns the vehicle to service once MRO completes the work; after a
  cancellation the vehicle stays out until a successor is linked. MRO's reference flow is
  unchanged when linked. See `docs/examples/fleet-management/maintenance.md`.

- Fleet Management: vehicle lifecycle (#765). `fleet_vehicle` now has a flat,
  probabilistic `VehicleChart` (`available`, `assigned`, `in_operation`, `unavailable`,
  `under_maintenance`, `retired`) registered by `build_registry()`. Vehicles are created
  in `available` and change state only through `Engine` transitions. Fault triage
  (`clear_fault`, `request_maintenance`, `write_off`, the last weighted by the vehicle's
  initial odometer) is the only sampled decision, declared as the `FAULT_TRIAGE`
  decision point. Assignment, trip, maintenance, incident and decommissioning events
  are deterministic and excluded from sampling; guards read the `assignment_open` /
  `trip_in_progress` event keywords. `fleet_management.lifecycle` dispatches through
  `Engine.dispatch(once=True)`, `Engine.choose_transition()` and
  `Engine.dispatch_probabilistic()`, and an illegal event raises instead of being
  ignored. See `docs/examples/fleet-management/vehicle-lifecycle.md`. Canonical mode is
  unchanged.

- Fleet Management population (#771). `sose.examples.fleet_management` can now
  generate a deterministic multi-tenant population of tenants, fleets, vehicles
  and drivers (`population.py`, `vocabulary.py`, `factories.py`).
  - Totals follow the dataset profiles, including the 300-customer
    `reference_300` preset.
  - The new optional `population.tenant_skew` (Zipf exponent, 0 to 4) skews
    tenant size and keeps the totals exact. The canonical config JSON omits it
    at 0, so no existing `config_sha256` or `fleet_dataset_id` changes.
  - Fleet, vehicle and driver identities are scoped by tenant and ordinal.
  - Attributes are `CounterRandomSource` draws keyed by entity identity, so
    generation does not depend on order and uses no global random state.
  - The population is persisted as `fleet_*` entities through the unit of work,
    with tenant-isolation checks and a tenant-scoped read.

  It is not in the builtin catalog, and canonical mode is unchanged.
- Organization archetype reference models (#791–#794). Adds
  `docs/architecture/organization-archetype-models.v1.json` and five documents: an index, plus
  one each for Unification, Coordination, Replication and Diversification. They are
  non-executable reference models, one per #790 anchor card. Each model has:
  - a structure, assessment and decision rights validated by the #787/#788/#789 validators;
  - Mermaid diagrams of units, relations, owners, decisions and boundaries;
  - a capability × SOSE domain matrix, with evidence marked demonstrated, modeled or desired;
  - decision examples, contracts, and failure scenarios with a derived blast radius;
  - pole-based distinctions from the neighbouring quadrants.

  `test_organization_archetype_models.py` resolves every reference and checks each model
  against its anchor card. Every demonstrated claim must cite an existing `path::symbol` test.
  Unit-to-unit failure propagation is tied to the integration pole, and Trading Company stays a
  partial candidate. Each invariant has a counterexample. The Markdown is rendered from the
  JSON. No runtime, matrix or #790 content changes.


- Organization anchor archetypes (#790). Adds `docs/architecture/organization-anchor-archetypes.md`
  and its machine-readable `organization-anchor-archetypes.v1.json`. One non-executable anchor
  archetype per MIT CISR quadrant (Unification, Coordination, Replication, Diversification) is
  selected against explicit criteria: semantic distinction, property coverage, external
  evidence, SOSE domain mapping and falsifiability.
  - Each summary card is defined only by #788 facets and poles. The #788 reader re-derives its
    exclusion boundaries and falsifiers, and #788/#789 examples witness it.
  - The document also gives a coverage matrix, the case against per-industry archetypes, the
    disposition of the ten matrix organizations, and hybrid and uncovered cases.
  - Trading Company is recorded as a partial Unification candidate. Its demonstrated
    properties, which cite code and tests, are kept apart from the merely desired ones.
  - `test_organization_anchor_archetypes.py` validates every reference, domain and quadrant,
    with a counterexample per invariant. `test_organization_anchor_archetypes_docs.py` keeps the
    Markdown in sync with the JSON. No runtime, model or matrix change.


- Decision rights, delegation, policies and shared services (#789). Adds
  `docs/architecture/organization-decision-rights-model.md` and its machine-readable
  `organization-decision-rights-model.v1.json` (v1.0.0). Each allocation records, per
  decision class, scope, affected #787 units and time interval, who decides, who is
  accountable, who executes and who is consulted or informed; authority is central,
  delegated, local or joint. Delegation requires a #787 `delegation` relation and stays
  within the delegator's own right. Override, veto and escalation are separate rules,
  and joint decisions need an escalation rule. Global policies, temporary local
  exceptions and declared configurable parameters each record who may change them.
  Shared services and centers of excellence are providers, not owners; no right is
  derived from control, ownership, provision, archetype or observed autonomy. Each #788
  archetype has an example with both central authority and local autonomy. The
  validator reuses the #787 and #788 validators and pins both versions; 33
  counterexamples each break exactly one of 30 invariants. Only `iso_37000_2021` is
  cited, through the #785 registry with its caveat. No runtime change.

- Operating-model dimensions (#788). Adds `docs/architecture/organization-operating-model.md`
  and its machine-readable `organization-operating-model.v1.json` (v1.0.0). Integration,
  standardization and autonomy are categorical, evidence-backed properties of sets of
  units from the #787 structure model, assessed per process scope, view and time
  interval, with no scores. Facets, ordinal scales and 20 observables with explicit caps
  keep frequent communication from counting as integration and shared templates from
  counting as effective standardization. MIT CISR archetype names are cited only through
  the #785 registry, with its unverified-metadata caveat, and are derived readings (or
  `hybrid` / `undetermined`) rather than classes. Autonomy (execution, decision,
  configuration) is recorded separately and never inferred from the archetype. Rules
  cover hybrid, matrix and changing organizations; one example shows the same SOSE
  domain collection reading as four different archetypes. No runtime contract changes;
  decision rights remain with #789.

- Organization framework crosswalk (#786). Adds `docs/architecture/organization-framework-crosswalk.v1.json`
  (v1.0.0) and its Markdown twin, which compare the #785-registered frameworks with SOSE targets:
  #787 kinds and relations, #788 dimensions and archetypes, #789 roles (via a pinned vocabulary
  snapshot), catalog domains and PC0–PC6. Each relation is typed (equivalent, broader, narrower,
  related, no_mapping), carries its source's registry claim gate, a standing derived from that gate,
  and a justification. Coverage, incompatibilities, unmapped concepts, unanchored targets and
  anchoring recommendations are recorded, and rejected mappings are executable single-invariant
  counterexamples. No runtime, model or registry changes.

- Organizational structure reference model (#787):
  `docs/architecture/organization-structure-model.md` and its machine-readable
  `organization-structure-model.v1.json` (model 1.0.0). It is a typed vocabulary and
  conceptual model that separates organization, group, legal entity, units, locations,
  arrangements (franchise, joint venture, consortium, alliance) and external parties.
  - Nine typed relations, each with direction, per-instant cardinality, temporal
    validity and authority source.
  - Legal, operational, functional and geographic hierarchies.
  - Legal identity exists only on legal entities and stays apart from
    `organization_id`, `owner_id`, `component_id` and `correlation_id`.
  - Operating structure binds to existing `ProcessComponent` identities, with no
    runtime change.

  Tests validate the synthetic examples, require each counterexample to break exactly
  the invariant it declares, resolve every mapped SOSE field against the code, and keep
  the Markdown in sync with the JSON.
- Transition receipt verification in the organization snapshot (#494, #545):
  `TransitionAuthority.verify_history` authenticates one entity's whole chain of HMAC
  receipts, ending at the stored entity. `snapshot_organization(...,
  transition_authority=...)` verifies every attributed machine and marks it
  `authenticated`; a forged, unsigned, tampered or rewritten step fails closed.
  `SimulationJob`, `PersistentJobRunner` and `build_attested_component_jobs` accept a
  `transition_authority`. `authenticated` means a complete chain signed by that key
  and ending at the stored entity. It is not bound to the store: receipts copied
  with their entity into another store authenticate there too.
- Organization boundary conformance and recovery (#716). Adversarial tests certify the
  owner-qualified boundary protocol on memory, SQLite, SQLite incremental and
  PostgreSQL. They cover:
  - the source event's owner, entity type, correlation and order;
  - predecessors, which must be durable, from the same flow and organization, and
    certified, including the business certificate for terminal contracts;
  - duplicate publish, claim and consume;
  - stale, expired and forged leases;
  - wrong routes, and the generic path refused in both directions;
  - crash and restart at every transaction boundary, including worker processes killed
    mid-transaction, and racing workers.

  The published guarantee is at-least-once delivery with an exactly-once logical effect
  inside the consume transaction. It is documented with the failure matrix in
  `docs/architecture/organization-boundary-delivery-guarantees.md`.
- Attested attribute-only saves (#494, #545): under a `transition_authority`, a job's
  domain persistence attests every save that changes an entity's attributes without
  a transition. `Entity.attribute_revision` (omitted by the codec when 0) counts them
  within a version, and each issues an `engine.entity_attributes_attested` receipt
  chained with the transition receipts. A rolled-back revision, a state change that
  keeps the version, or a version-zero chain starting outside the chart's initial
  state fails closed. Before the domain registry is bound (`initialize`/seed, or
  while the first tick's runtime is built), a save of an entity still at version 0,
  revision 0 is stored unsigned, like a creation. `verify_history` also refuses a
  chain whose receipts change owner, or an attribute receipt naming a predecessor
  other than the one its revision implies. All 28 catalog domains now run attested
  and verify. `TransitionAuthority.verify_history` now takes `events=` (the
  entity's chain events in commit order) instead of
  `transitions=`/`receipts_by_source=`.
- Organization component job assembly (#715, #496).
  `build_attested_component_jobs` now checks every declared job's owner binding
  before it builds any job runner, so one misbound job refuses the whole
  assembly. A new conformance suite runs on memory, SQLite and PostgreSQL
  (`test_component_job_assembly_conformance.py`). It shows that:
  - a refused assembly persists nothing and fences no worker;
  - every field of `OrganizationJobAttestation` binds a job checkpoint before
    its lease is claimed;
  - two organizations in one namespace share no job, lease or trigger record;
  - the organization snapshot reports absent, unattested and attested job
    checkpoints separately.

  The P496 runtime note documents this. It also states that `owner_id == job_id`
  is a constraint of the current runtime, not a merger of the two namespaces.
- Ed25519 transition receipts (#494, #545): `Ed25519TransitionAuthority` signs
  transition and attribute receipts with a private key, and
  `Ed25519TransitionVerifier` checks them from the public key alone and cannot issue
  any. Install with `sose[attestation]` (`cryptography`). HMAC `TransitionAuthority`
  receipts are unchanged; both schemes now share `ReceiptAuthority`, and `Engine` and
  `SimulationJob` accept any `ReceiptAuthority`.
- Analytical sink outbox benchmarks (#726, part of #610):
  `benchmarks/pytest_benchmarks/test_sink_outbox.py` times `SinkOutbox` `prepare`,
  `deliver` and `flush` on the memory and SQLite incremental adapters with an
  idempotent in-process stub sink, across event history and checkpoint offset, batch
  size and payload width, sink count and other jobs' pending backlog. It also times a
  failed delivery, a retry after failures, and the recovery flush after a crash
  between the sink publish and the checkpoint commit. A tick-and-flush workload with
  healthy, fan-out, failing and lost-ACK sinks asserts delivered, retried, failed and
  replayed counts, contiguous exactly-once batches and the transaction count.
  `test_sink_adapters.py` measures the real adapters separately: the JSONL reference
  sink as its file grows, Snowflake and Databricks statement building through a fake
  connection (no network timed), and an opt-in PostgreSQL outbox flush
  (`SOSE_BENCHMARK_POSTGRES_DSN`). No production code changed.

- Boundary protocol and causal graph benchmarks (#727, part of #610).
  pytest-benchmark coverage of the boundary protocol:
  - publish (new message and idempotent replay) and consumer contract
    resolution;
  - `claim_next` with no selector, by destination and by correlation;
  - ACK, and reclaim of an expired lease;
  - a drain workload per worker, destination and correlation profile.

  And of the causal graph:
  - claims that skip causally blocked deliveries;
  - leaf publication, ancestry replay and causal audit over chain, tree and
    fan-out graphs of equal size;
  - late-parent descendant checks and cycle rejection.

  Setup is excluded from timing. The benchmarks assert ordering, fencing,
  idempotence, retry accounting and causal blocking, and pass with or without
  `--benchmark-disable`. There are no timing thresholds.
- Canonical export: resource occupancy history (#838, partial). Owner-stamped resource queues now
  keep a durable `ResourceOccupancy` history.
  - The grant opens a record with the request time and priority. The effective release closes
    it with the release time. When restart recovery finishes an interrupted release, the record
    keeps the logical time of the release intent.
  - The export publishes this history as the new `resource_occupancy.<resource>` dataset: one
    row per grant, occupying or released, with the wait and the closed occupancy interval. This
    raises the canonical export contract to 1.1, a minor version. `resource_interval` and
    `job_trigger` are unchanged.
  - Unstamped queues persist nothing new. Every canonical run is unstamped, so canonical
    persisted bytes are unchanged (#702).
  - TRD-0008 records a decision for each remaining #838 gap. ADR-0019 (Proposed) covers opt-in
    owner stamping for standalone jobs.


- Canonical export: resource intervals and job triggers (#752, ADR-0013). `sose export`
  and `sose.sinks.canonical_export` now also write `resource_interval.<resource>.jsonl`
  and `job_trigger.jsonl`:
  - `resource_interval.<resource>.jsonl`: one row per request of the run on the
    durable resource queue at the cut. Each row is `waiting` or `occupying` and is
    attributed by `owner_id`. Occupancy starts at the grant, and a release intent never
    ends it.
  - `job_trigger.jsonl`: the job's completed triggers.

  Retrying or restarting re-exports identical bytes. Records of other owners are never
  attributed to the run. What the runtime does not persist is documented in TRD-0008
  §3.4 and tracked in #838: the effective release time, the request time after a
  grant, the owner of a standalone job's queue, preemptive resources and failed
  triggers. Additive: no persisted record or existing dataset changes.
- Physical pools in the organization snapshot (#494, #496):
  `snapshot_organization(..., physical_ledger=True)` admits each `PhysicalPoolRef`
  against the PostgreSQL temporal resource ledger. The pool must exist in the scope
  its `owner_id` names. Active reservations by this organization's owners must
  belong to declared consumers, and an organization pool must have no active
  foreign owner.
  The snapshot then lists the pools and this organization's reservations by
  component, in the digest only when pools are declared. Building, reattesting and
  observing an organization's jobs accept the same `physical_ledger=True`, and
  `OrganizationBoundaryConsumerRegistry` a `physical_ledger_view`; without them,
  declared pools are refused as before.
- Organization composition and recovery benchmarks (#728, part of #610). New
  pytest-benchmark coverage on local adapters times:
  - the `_pending_effects()` backlog scan;
  - the per-organization pending filter, with 0, 4 or 16 foreign
    organizations;
  - the recovery trigger lifecycle, for a new occurrence and a replay, by
    completed-trigger history;
  - `charge_committed_work` after an interruption in each phase;
  - one organization's trigger beside others;
  - `observe_organization_events`, by the organization's own and by foreign
    history.

  Quick mode runs as a non-blocking smoke, with no timing thresholds. Resource
  intents and the bounded work loop need PostgreSQL and are not benchmarked yet.
- A component job's own resource queue in the organization snapshot (#494, #496):
  `ResourceDemand`, `ResourceReservation` and `ResourceReleaseIntent` take an
  optional `owner_id`, which the codec omits when `None`. Organization-attested
  jobs stamp it; standalone jobs do not, so their bytes are unchanged.
  `ComponentSnapshot.resource_queue` lists each component's records and enters the
  digest only when it is not empty.

- Dataset bindings manifest for downstream catalogs (#753). A published canonical
  export can now carry a `sose.dataset_bindings` v1 document (`sose export --bindings
  FILE`, or `write_bindings`) for catalogs such as `meta_metrics`. It is derived from
  the export manifest. It lists every dataset with its identity, schema version,
  schema hash and run provenance. It binds every column to a semantic id, a value
  kind and a fidelity (exact, assumed, proxy or missing). It also lists the dataset
  kinds missing from the export and the coverage gaps tracked by #838.
  `sose check-bindings` (or `check_published_bindings`) validates the document
  against the export files and fails on any disagreement. The document is written
  outside the export partition, so export files stay byte-identical.
  `AttributeColumn` gains optional `meaning` and `value_kind`. See
  `docs/architecture/dataset-bindings-manifest.md`.

- Canonical export: `entity` and `state_entry` datasets (#751, ADR-0013).
  `sose.sinks.canonical_export.export_job` and the new
  `sose export --config sose.toml --output DIR` command write a job's canonical
  export at its current cut under
  `sose_export/v1/run_id=<run_id>/next_tick=<next_tick>/`:
  - one `entity.<type>.jsonl` per entity type the run transitioned (a snapshot
    with typed attribute columns);
  - one `state_entry.<type>.jsonl` (one row per transition, with
    `entry_ordinal` for re-entries and a derived `entered_at`);
  - `manifest.json`, written last.

  Rows are selected by the job's owner, never the whole store, and
  runtime-internal `sose.*` types are excluded. Re-exporting a cut is a
  byte-identical no-op; different content for an exported cut is an error.
  Domains can declare attribute column types with
  `DomainDefinition.export_attributes` (`sose.export.AttributeColumn`).
  Undeclared attributes are inferred, and mixed types fail the export.
  `sose.export.Manifest` gains `to_dict()`/`to_json()`. Canonical bytes are
  unchanged.
- Scenario and probabilistic transition benchmarks (#724):
  `test_scenarios_and_probabilistic_transitions.py` times:
  - counter and legacy RNG draws;
  - `ScenarioEngine` evaluation as scenarios and active activations grow, and its
    replay;
  - effect resolution;
  - `ProbabilisticTransitionGraph.distribution` plus sampling with constant,
    contextual and scenario-weighted policies;
  - `Engine.choose_transition` on a guarded StateChart;
  - `dispatch_probabilistic` with an event-triggered scenario;
  - `advance_tick` as the scenario decision history grows.

  Every call is checked for seed determinism, guard-enabled legal transitions and the
  expected scenario effects. `advance_tick` cost grows linearly with the unpruned
  scenario decision history (#842).
- Canonical export contract v1 accepted (#750, ADR-0013, TRD-0008). The eight
  open questions are settled: JSON Lines in a Hive-style `run_id=/next_tick=`
  layout; the store namespace joins `run_id` (`run.store_namespace` in the
  manifest); exports are on demand or at job end, as full snapshots; domains
  declare attribute column types, undeclared ones are inferred and mixed types
  fail; v1 has no `event` dataset. New `sose.export` package with typed,
  self-validating models (`Manifest`, `DatasetSchema`, `Column`), the identity
  recipes, canonical row encoding, `validate_dataset_file` and the
  `minor_compatible` evolution rule. The v1 example fixtures were regenerated for
  the new `run_id` recipe; the v0 event stream is unchanged.

- Product usage domain (#731, part of #711). New `product_usage` reference domain modelling a
  self-serve SaaS user journey: trial, onboarding checklist, activation milestone, sessions,
  feature uses and purchase or upgrade from the free tier. It runs durably on memory, SQLite and
  PostgreSQL with restart equivalence and crash recovery. An opt-in workload mode (ADR-0012)
  samples engagement and purchase decisions, and day-1, day-7 and day-30 retention have
  mechanistic ground truth. Of the 20 `product.*` catalog metrics, 17 are derived from persisted
  events, the north star is a labelled proxy, and revenue per user and signup conversion are
  reported as not derivable. The domain is admitted through
  `sose.examples.catalog.metric_domain_catalog()`, audits at PC2 (it owns no finite resource),
  and leaves the canonical byte-identity baseline unchanged.

- Security operations reference domain (#736, child of #711). New `security_operations` domain:
  - Threats have a true onset, kept separate from what defenders observe. A threat is detected
    by an alert, by a hunt, or not at all.
  - A finite pool of analysts triages each detection: it either confirms it, opening an
    incident, or dismisses it as a false positive with a reason. Incidents move through
    containment, eradication and closure.
  - Vulnerabilities carry severity-based SLAs and end remediated (with a verified rescan) or
    accepted as risk. Controls are tested on a schedule.
  - The domain ships a PC5 process manifest and invariants SECOPS-R1 to R9.
  - Metrics: seven are derived from transitions (MTTD, MTTC, MTTR, remediation SLA rate, open
    critical vulnerabilities, control compliance, false positive rate). Phishing failure rate is
    declared not derivable.
  - The canonical job is equivalent across restarts and crashes on memory, SQLite and
    PostgreSQL. Opt-in workload mode (ADR-0012) has eligible ground truth for arrivals and
    decision shares, plus a lower bound for MTTC.
  - Admitted by `metric_domain_catalog()` only. See `docs/examples/security-operations/`.


- Exogenous input contract v1 (#710, ADR-0018 Accepted): new `sose.exogenous` package and
  `docs/architecture/exogenous-input-contract.md`. Typed, versioned input series for values
  SOSE does not simulate (market size, competitor share, wallet size, search volume, KPI targets,
  external forecasts, configured values), each with a unit (money in integer minor units of an
  ISO 4217 currency, count, quantity, duration, ratio), one UTC calendar granularity with
  contiguous coverage, dimensions, provenance and a content hash. Every series, result and
  document is labelled `input_dependent` (the `Derivability` of `sose.accounting.financial_metrics`),
  `data_origin: exogenous` and `ground_truth: ineligible`, recomputed on read. Gaps are explicit
  and never filled; ratios and differences refuse operands that differ in unit, currency, period
  or dimensions. Durable versions are immutable and consecutive (SQLite and PostgreSQL tested).
  The `sose.exogenous_inputs` v1 document accompanies a canonical export, linked by export id,
  run id and manifest SHA-256, and replays byte for byte. Canonical runs and the export and
  bindings v1 contracts are unchanged.

- Accounting: O2C postings in the Trading Company path and a PostgreSQL lock for the R2R period
  gate (#869).
  - `R2RPeriodGate` now reads the period through `uow.get_entity_for_share`. On PostgreSQL this
    re-reads the committed period `FOR SHARE`, so a posting can no longer commit into a period
    that a concurrent close has already closed. Memory and SQLite are unchanged.
  - The new `read_books` reads the R2R period states and the posted entries as one consistent
    view. It raises `PeriodsMoved` if a period keeps changing between reads.
  - The new `sose.composition.o2c_postings` builds O2C invoice and collection source effects.
    Their period comes from the R2R period the composition binds, never from time.
  - The new opt-in `run_customer_demand_path_with_postings` posts the Trading Company invoice
    in the same unit of work as the transition. The default path and its canonical bytes are
    unchanged.


- Financial consolidation from postings (#740). `sose.accounting` gains a read-only projection
  from the posting ledger to per-period statements and financial metrics. A `StatementMapping`
  classifies one chart major's revenue and expense accounts into P&L lines and its cash-moving
  rules into cash-flow activities, without adding accounts, rules or amounts. `consolidate()`
  builds component and owner statements per owner, period, currency and value status, with
  component and entry provenance, after checking the Record to Report period close, balance,
  reconciliation with source effects, cash buckets and duplicate source facts.
  `financial_report()` evaluates 16 metrics (revenue, cash received, net cash movement, gross
  profit, EBITDA, operating and net income with their margins, operating and free cash flow,
  burn, cash balance, runway), each with an explicit formula, period and recognition basis, and
  classified as computable, input-dependent or not derivable. Unpublished values are `None`
  with a reason, never zero. Under `sose.reference` 1.0 only revenue, cash received and net cash
  movement are computable; the chart is unchanged. See `docs/architecture/financial-consolidation.md`.

- Accounting: durable postings, replay and the Record to Report period gate (#739,
  ADR-0017; provisional API). Posting entries now persist through every SOSE
  persistence adapter as an append-only `posting_entries` record family.
  `sose.accounting.DurablePostingLedger` keeps the in-memory ledger's rules: an
  identical duplicate is a no-op and the same identity with other content raises
  `PostingConflict`, across restarts and between concurrent PostgreSQL writers, whose
  inserts meet at the primary key. `record_in` posts inside the caller's unit of work,
  and `replay()` rebuilds balances and the trial balance identically after a restart.
  `R2RPeriodGate` makes Record to Report's `accounting_period` lifecycle the authority
  for new postings: only `open` and `reopened` periods accept them, and exact replays
  stay no-ops. A store holding postings is refused by older SOSE versions (unknown
  durable record collection). Domain behaviour and canonical output are unchanged.

- Chart of accounts and posting contract (#739, ADR-0017 Accepted; provisional API).
  `sose.accounting` adds a versioned chart of accounts and the idempotent multi-domain
  posting contract `sose.accounting-postings` 1.0. Owner-qualified source effects map
  through per-event rules to balanced double-entry postings with deterministic
  identities. An identical duplicate is a no-op, and the same identity with different
  content is rejected. Balances and the trial balance are kept per owner, component,
  period, currency and observed/assumed status, and `reconcile()` matches postings
  with their source effects. A missing amount is never posted as zero, and revenue
  recognition stays separate from cash receipt. The reference chart `sose.reference`
  1.0 maps O2C invoice and collection and credit-loan disbursement and repayment.
  Durable storage and Record to Report integration follow in a later PR. No domain
  behavior or canonical output changes.
- Fleet Management: seeded operational quantity distributions (#773).
  `sose.examples.fleet_management.distributions` provides bounded fixed, uniform,
  triangular, truncated-normal and truncated-log-normal families, evaluated by inverse
  CDF. `sose.examples.fleet_management.quantities` (`QuantityModel` v1) declares nine
  variables: trip distance and speed, refuel fill fraction, fuel unit price, fuel
  recording delay, toll base tariff, toll posting delay, maintenance duration and the
  telemetry interval factor.
  - Each variable has a unit, bounds, a key and parameters labelled assumed-synthetic.
  - Every value is one `CounterRandomSource` draw keyed by stream, case identity,
    mechanism and draw index, so it does not depend on draw order.
  - Helpers derive trip duration, fuel volume and amount, toll amount, maintenance
    duration and telemetry intervals while keeping FLEET-P1, T4 and T5.
  - A deterministic scenario and a pinned model fingerprint support tests and
    versioning.

  Kolmogorov-Smirnov and mean z-tests on three seeds check every distribution, and
  mutation tests reject wrong parameters and swapped families. No configuration field,
  population draw, identity, `config_sha256` or canonical output changes. See
  `docs/examples/fleet-management/quantities.md`.
- Manufacturing workload mode (#742, ADR-0012, part of #701): `manufacturing`
  accepts an opt-in `[domain.workload]`. Workload orders
  (`manufacturing_workload_order`) use the canonical production-order chart plus a
  `pending` pre-arrival state.
  - Resources: orders queue FIFO for the canonical machine and operator
    (capacity 1 each) as durable resources.
  - Material: an order's quantity is issued from a durable raw-material container
    at setup and shipped into finished goods on completion. A material shortage is
    a deterministic readiness constraint, never a sampled decision.
  - Durations: `production_minutes`, `rework_minutes` and `repair_minutes` end in
    exact scheduled transitions.
  - Sampled decisions, with declared model weights: `release` (release 0.95 /
    cancel 0.05), `setup` (start_production 0.9 / breakdown 0.1) and `inspection`
    (complete 0.8 / hold_quality 0.2).
  - `assess_conservation` checks one terminal outcome per order, material issued
    and shipped per order and in aggregate (stock drawn = shipped + WIP), and
    resource capacity and release.
  - The canonical manufacturing path and the frozen v1 evidence are unchanged.

- Runtime diagnostics and observability benchmarks (#723, part of #610):
  `benchmarks/pytest_benchmarks/test_runtime_diagnostics_observability.py` times
  `collect_runtime_diagnostics` as each record family grows (resources, stores,
  containers, preemptive resources, scenario state, sink deliveries), every family on
  each local adapter, healthy versus degraded at fixed cardinality, and by the observed
  owner's share among foreign owners. It compares `OwnerEventCount` with a scan of
  `events()`, runs diagnostics with and without the optional capabilities and inside an
  open snapshot, and times opening a read snapshot as unrelated state grows. Counts,
  issue codes, owner scoping, branch equivalence and unchanged durable state are
  asserted. No timing thresholds; no runtime behaviour change. The owner-scoping gap it
  found is tracked as #857.

- Runtime benchmarks (#720): `benchmarks/pytest_benchmarks/test_engine_scheduled_execution.py`
  covers:
  - `Engine.dispatch()` as entity attributes and command payload grow;
  - live `dispatch_scheduled()` and `DurableScheduler.schedule()` behind a pending
    backlog, with and without an attached backend;
  - an end-to-end SimPy `run_until()` draining work rebuilt by
    `Engine.rebuild_backend()`, with setup kept outside the timed region.

  The dispatch, tick, durable-scheduler and temporal-backend benchmarks now assert on
  the calls actually made. They also pass with `--benchmark-disable` in full mode,
  where 39 failed before, and record the adapter and temporal backend in `extra_info`.
- Monte Carlo, initialization and long-horizon benchmarks (#730, part of #610):
  - `benchmarks/pytest_benchmarks/test_monte_carlo_replications.py` times one `tutorial_job`
    workload replication, R replications in series, and the same replications on a warm pool of
    W spawned processes, plus the pool start. It asserts seed reproducibility across processes,
    replication independence (same outcome per seed in any order, worker or completion order;
    distinct runs for distinct seeds) and convergence of the mean arrival count and the cancel
    fraction within a pre-declared 4 standard errors of their analytical values.
  - `test_startup_and_model_initialization.py` times cold interpreter starts, configuration
    parsing, the domain catalog and, per domain, `initialize` and the runtime rebuilt every tick.
  - `test_long_horizon.py` times H ticks with and without an analytical sink on the memory and
    SQLite incremental adapters, the next tick after H, and a resume from an H-tick checkpoint.
    It asserts the same engine state on every adapter and profile, no leaked scheduled work,
    exactly-once in-order sink delivery and restart equivalence; per-tick cost growth and history
    size go to `extra_info`. No compaction case: no adapter compacts its history.
  - Quick mode is a smoke test with no timing thresholds. No production code changed.

- Durable job and orchestration benchmarks (#729, part of #610):
  `test_durable_job_ticks.py` times `SimulationJob` runtime initialization (from
  config, `initialize` alone, reopen), the same ticks run through `run_tick`, a
  `run_trigger` batch or one-tick triggers, each `run_tick` phase alone (retry flush,
  claim, advance, reconcile, checkpoint, domain warehouse flush, sink flush), and a
  trigger as the completed-trigger history grows. `test_durable_job_orchestration.py`
  times a catalog of jobs sharing one SQLite file, recovery of a worker killed before
  the advance, after the advance committed, in reconcile or halfway through a batch,
  and leased ticks and takeover through `PersistentJobRunner`.
  `test_durable_job_postgres.py` repeats the lease, takeover and catalog cases on
  PostgreSQL when `SOSE_BENCHMARK_POSTGRES_DSN` is set. Job state, committed ticks and
  leases are asserted, and recovered jobs must equal a job that never crashed. No
  production code changed.

- Fleet Management: domain specification and dataset contract (#762, #770).
  - `docs/examples/fleet-management/specification.md` defines the Fleet
    vocabulary, aggregates, relations, identifier and timestamp rules,
    invariants, and the boundaries with MRO, Logistics & Transport and Cards &
    Payments. It contains no metrics.
  - `docs/examples/fleet-management/dataset.md` and `sose.examples.fleet_management`
    (`config`, `identity`, `dataset`) add a validated `FleetDatasetConfig` with
    scale-only profiles (`test`, `small`, `reference_300`) and deterministic
    dataset, job and tenant identities. They reuse the canonical export `run_id`.
  - A `fleet_manifest.json` pins the canonical export manifests of its shards by
    SHA-256, with a verified fixture.

  The domain is not yet in the catalog, and canonical mode is unchanged.
- Durable Store and Container benchmarks (#722):
  `test_durable_store_operations.py` and `test_durable_container_operations.py` time:
  - put/get on FIFO, priority and filter stores as live items or consumed history grow;
  - container level operations as completed history grows;
  - handoff to waiting getters and blocked putters, and container wake fan-out;
  - rebuild with pending waiters and crash replay of pending operations;
  - idempotent `ensure_put`/`ensure_selection` replays.

  Durable state is seeded outside the timed region. Each case asserts serving order,
  conservation and idempotence, and records the adapter and cardinalities. No timing
  thresholds.
- Frozen v1 replays are guarded against workload-mode leakage (#702, ADR-0012,
  ADR-0007). Before any replay, the historical replay governance checker now
  fails closed if the job:
  - injects job-level env or a container;
  - sets step env beyond `DOMAIN`, `SOURCE_SHA` and `EXPECTED_RESULT_SHA`;
  - mentions workload, `PYTHONPATH`, `VIRTUAL_ENV`, `UV_PROJECT` or `SOSE_`
    variables;
  - runs a command outside the frozen checkout, or reads the current checkout
    beyond the checker and the published-digest registry;
  - does not first install the frozen historical lock.

  New tests prove that each frozen Manufacturing, O2C and MRO v1 source
  predates the pre-ADR-0012 baseline and contains no `WorkloadSpec`. No freeze,
  digest or source identity changed.
- Preemptive resource benchmarks (#721):
  `benchmarks/pytest_benchmarks/test_resource_preemption.py` covers
  `DurablePreemptiveResourceManager`:
  - grant with its callback, and release;
  - withdrawing a queued request;
  - the two-callback preemption handshake beside N holders and waiters;
  - request cost as the preemption history grows;
  - restart over holders, waiters, history and interrupted releases;
  - preemption of a restored holder after a rebuild;
  - contention under escalating, queued, mixed and skewed profiles;
  - cross-resource skew for both resource managers.

  Assertions check ordering, idempotence and transaction counts under both
  `--benchmark-only` and `--benchmark-disable`. A restart between the two handshake
  callbacks crashes the SimPy backend (#845); it is not benchmarked until that is fixed.
- Archived three expiring GitHub Actions artifacts byte for byte under
  `docs/organizational/evidence/archive/expiring-actions-artifacts-20261206/`:
  the defective Stage-1 bootstrap (its digest is the one main already cites), the
  Stage-2 holdout state after checkpoint 002 (the predecessor of checkpoint-003)
  and the superseded A1 v1 result. They expire on 2027-01-04/05 and were not
  otherwise in the repository. A test pins each zip to GitHub's digest and checks
  both links into main's existing evidence.
- 1.0 readiness §2, durable semantic compatibility (#969): a §2 status table in
  `docs/architecture/version-1-readiness.md` gives each criterion a status and its
  evidence. Three criteria are met. Three are gaps: no test reopens Resource, Store,
  Container or preemption records written by a released wheel; Engine restart
  equivalence does not yet run on every supported adapter; and three legacy
  read-path windows are not recorded, which needs a maintainer decision. The new
  `docs/architecture/legacy-read-paths.md` lists every legacy durable read path
  (#633) with what the code does, its compatibility window and its guard test. Three
  windows (`sose migrate-owners`, the SQLite codec 1 stamp and the schema migrations)
  are not recorded; the page recommends keeping them for the whole 1.x line. Runtime
  behaviour is unchanged.

### Changed

- **Upgrade note: back up record stores first (#993).** The first open of a
  `sqlite_incremental`, `postgres`, `duckdb` or `ducklake` store with this release
  migrates it permanently, even a read-only use or `sose inspect`, `sose doctor` or
  `sose storage`. Older releases then refuse the store, and there is no downgrade.
  A JSONL journal is refused by older releases once this release appends to it.
  Back up every store before the first open
  ([Persistence compatibility § Backup and restore](docs/architecture/persistence-compatibility.md#backup-and-restore)).
- Performance (#842): `DurableScheduler.schedule()`/`schedule_in()` assign sequences through a
  new `UnitOfWork.max_scheduled_sequence()` instead of copying the pending backlog (about 130x
  faster at 10k pending; sequence values unchanged). PC6 restart charging reads the delivery
  backlog once per charge instead of once per enrolled item. Unit-of-work reads no longer
  deep-copy immutable boundary records, and copy only a Command's payload and a job state's
  `bootstrap_state` (recovery scans and trigger replay 10–190x faster in the #728 benchmarks).
  `SQLitePersistence` reuses its loaded state until another connection commits
  (`PRAGMA data_version`). Canonical persisted bytes are unchanged. The remaining findings
  (DuckDB and JSONL read caches, JSONL replay, PostgreSQL reloads and writer contention,
  trigger-history growth) are accepted with follow-up plans in
  `docs/benchmarks/runtime-performance.md`.
- CI: the `ducklake conformance` (#951) and `clickhouse concurrent writers` (#952)
  jobs are required checks now; the workflow comments and the capability matrix say
  so.

- CI runs the `pytest` job on Python 3.15 as well as 3.12–3.14 (#942, step 1).
  `pytest (Python 3.15)` is not a required check yet; it becomes one after two weeks
  green on main. The benchmark, release and evidence workflows keep their pinned
  version, and `requires-python` and the supported range are unchanged.

- BPMN stack review follow-ups (#940):
  - `resolve_collaboration` and `validate_collaboration` require `wire_aliases` as a
    keyword; callers with no alias pass `{}`.
  - The `.bpmn` reader decodes the bytes itself before expat sees them. Only UTF-8,
    UTF-16, US-ASCII and ISO-8859-1 are accepted (aliases such as `utf8`, `latin1` and
    `cp1252` are refused, as extension §4.2 now states), a declaration that contradicts
    the byte order mark is refused, and a failure in an element handler is no longer
    reported as an encoding problem.
  - The admission bridge leaves out of the candidate only participants whose component
    does not resolve. A disagreeing `ownerId`/`domain` claim no longer hides admission's
    findings, such as a cycle.
  - `sose.composition.organization_admission.boundary_cycle` is the public cycle check
    that admission and the BPMN bridge share; admission's behaviour and messages are
    unchanged.
  - An `implemented_not_admitted` flow that admission accepts gets an
    `INCOMPLETE_EVIDENCE` warning (stale label).
  - Docs: ADR-0020 and profile §6 record the Q1–Q3 answers (v1 keeps the table), the
    mapping contract states how its rules fold into the #914 codes, and its §5 generator
    covers P6 and M7. Scenario A's `PAY_settle` documents that it also covers capture;
    the file's semantic fingerprint is now
    `sha256:0a3e90c7991ac27e1d8483b45e5165db238cec0030cb0dd97be145bfa751c9b4`.

- Organization reference-frameworks registry 1.1.0: primary-source verification (#785, G01–G11).
  - Publisher pages read on 2026-12-18: MIT DSpace (the CISR URL redirects there), APQC, ASCM
    SCOR, ISA, IEC webstore, BIAN and Microsoft Learn. Each checked field is
    `verificado_na_fonte_primaria` with `verified_on` and `verification_note`. Only short
    identifying metadata is recorded, never framework content.
  - iso.org and tmforum.org showed a bot check and were not read: the ISO and TM Forum
    entries keep their issue-declared values.
  - APQC PCF cross-industry 8.0 gains its date (2026-02-27, G04), so its gate becomes
    `citavel_com_ressalva`; the #786 crosswalk re-evaluates XM07/XA07 to an anchor with
    caveat, still with no element-level mapping. G11 is closed; G05–G10 record what each
    publisher page states.
  - The #786 crosswalk, the #788/#789 models and the #796 catalog mirror the new registry
    version, gates and verification states; the catalog fingerprint is refreshed. No
    runtime change.

### Fixed

- DuckDB and DuckLake refuse a future schema before creating tables (#994). Opening a
  `duckdb` file or `ducklake` catalog stamped with an unsupported schema version used
  to create `sose_record_meta` and `sose_record` first, so a refused file that lacked
  `sose_record` gained an empty one. Both now read the version of an existing store
  through a read-only connection, so a pending `.wal` survives the refusal, and
  check again before any DDL, closing their connection on refusal. A new conformance test,
  `test_a_future_schema_is_refused_without_mutation`, stamps a future version on a real
  store of every durable adapter, including a live PostgreSQL namespace, and checks
  that the refusal leaves tables, row counts, the version row and file bytes
  unchanged. The 1.0 readiness §3 row "Future schemas and codecs rejected without
  mutation" is now met.
- DuckDB and DuckLake: `Engine.advance_tick` failed with "cannot start a transaction
  within a transaction" (#953). The tick reads the due schedule
  (`DurableScheduler.pending`) through a nested `transaction()` inside its write
  transaction; DuckDB refuses a nested `BEGIN` and has no savepoints. A nested
  `DuckDBPersistence.transaction()` now joins the open SQL transaction as a read
  scope over the state the outer transaction started from, which is what a nested
  MemoryPersistence transaction observes; a write in that nested scope raises
  `RuntimeError` instead of being merged. Other adapters are unchanged.
  `tests/unit/sose/persistence/test_duckdb_engine_tick.py` runs six ticks on both
  adapters and compares them with a MemoryPersistence run. The capability matrix and
  adapter roadmap no longer list the limitation.

- JSONL journal: a commit made after a torn (unterminated) last line was appended to
  that line, so it was silently lost and the next commit made the journal unreadable
  (#907). The writer now truncates a torn tail before appending; a tail that parses
  only gets its newline.

- `BoundaryService.consume` could return a consumed delivery's receipt to a lease
  naming a different message, letting a caller ACK a message that was never consumed
  and lose its effect. Such a lease is now refused with `StaleBoundaryClaimError`
  (#716).
- Hierarchical StateCharts (#808–#811, found by the #761 contract tests):
  - The durable codec stores a compound or parallel configuration (the
    `OrderedSet` python-statemachine writes to `entity.state`) as a sorted `set`,
    so SQLite and the other codec backends persist it (#808).
  - Attested dispatch refuses a chart with compound or parallel states with a
    clear `ValueError` before writing, instead of failing with `TypeError`:
    receipts sign one source and one target state (#809).
  - `done.state.*` / `done_state_*` completion events are extracted as eventless
    edges and are no longer sampled (#810).
  - `Engine.dispatch_probabilistic()` is at most once per decision: it commits an
    `engine.command_consumed` marker with the transition, so a replay of the same
    decision does nothing (#811). `Engine.dispatch(command, once=True)` exposes the
    same guard.

- Runtime diagnostics no longer report one owner's records to another owner (#857,
  found by the #723 benchmarks). `collect_runtime_diagnostics(persistence, owner_id=...)`
  and `Engine.diagnostics()` now count and check Resource demands, reservations and
  release intents only when they carry the owner's `owner_id`, and sink deliveries only
  for the owner's job. Before, these families were read store-wide, so an owner with
  no records could see another job's resource queue and `sink.delivery_failed` issues.
  Definitions stay global. Records that carry no owner (Store, Container and
  preemptive Resource records, and Resource records written without an owner) are
  reported in the new `RuntimeDiagnostics.unattributed` section, with its own
  `counts`, `issues` and `healthy`, and kept out of the owner's health. `sose doctor`
  and the owner migration still fail on unattributed issues. The #723 diagnostics
  benchmark is adjusted to the scoped result. `docs/architecture/runtime-diagnostics.md`
  now passes `owner_id` in its example, documents the owner scope and lists
  `sink.delivery_failed`.

- A component job bound to an organization no longer completes another owner's resource
  work when it rebuilds a shared namespace's resource queue (#718, found by the
  multi-organization tests). It used to commit another owner's pending grant at its
  own logical clock, so that owner's recovery later failed with "scheduled work cannot
  be created before backend logical time". It also finalized another owner's release
  intent while that owner was still releasing it, so the live owner failed with
  "resource release intent changed". The other owner's demand now keeps its place and
  capacity in the queue, and only its owner commits the grant or finalizes the release.
  Standalone jobs and records without an owner are unchanged.

- SimPy: a durable preemption no longer crashes when replayed after a restart (#845).
  On restart, a restored holder and a pending urgent preemptive demand are replayed in
  the same SimPy step. The holder was preempted before its lifecycle resumed from its
  resource request, and the `simpy.Interrupt` escaped the process, crashing
  `SimPyBackend.run_until`. The same crash happened without a restart whenever both
  were submitted in one step. The backend now reports this case as a grant followed
  by a preemption, with the same callbacks and order as an ordinary preemption, so the
  durable two-callback handshake commits exactly one preemption result. Regression
  tests restart at each handshake point on memory, SQLite and PostgreSQL. Every case
  matches an uninterrupted run.
- A batch trigger recovered after its worker died during a child tick recorded a
  wrong start in its `CompletedJobTrigger` (for example 3→3 instead of 2→3). The
  child tick's advance had already moved `next_tick`, and recovery derived the
  start from it. The domain state was correct; only the batch history was wrong.
  The batch's start tick is now recorded when the batch is claimed
  (`SimulationJobState.active_batch_start_tick`, optional and omitted from the codec
  when `None`) and used on recovery. Batches claimed before this change fall back to
  the old derivation. Found by the composed PostgreSQL equivalence test (#496).
  **No downgrade while a batch is open:** the field is set from the batch claim until
  the batch completes, including a batch left open by a crashed worker. During that
  time, a SOSE version from before this change cannot read the namespace. The field
  is cleared when the batch completes.

### Removed (deprecated in 0.13.0)

- Composition recovery under the namespace-wide writer lease, deprecated in 0.13.0
  (#635). `TradingCustomerRecoveryRunner(scoped_writer=False)` raises `TypeError`; the
  runner always uses its job-scoped lease and needs one `correlation_id`.
  `sose composition-recovery` always runs scoped, and `--scoped-writer` is accepted but
  has no effect. A job created under the global lease is refused until it is re-bound once
  with `--rebind-scoped` (`rebind_recovery_job_to_scope`), which stays available. Before
  upgrading, let any 0.13 occurrence in flight finish on 0.13: 0.14 cannot resume it, and
  the re-binding refuses an in-flight job.

## 0.13.0 — 2026-11-21

Release note: `docs/releases/v0.13.0.md`. Scoped writer leases on every backend, the
migration of recovery jobs off the namespace-wide lease, and that lease's deprecation
(removal in 0.14.0).

### Added

- `MemoryPersistence` implements writer fencing: the namespace-wide writer, job-scoped
  writers and `transaction(owner_epoch=, writer_scope=)`, with the SQLite/PostgreSQL
  contract; the scoped-writer conformance suite runs on memory, SQLite and PostgreSQL.
  `PersistentJobRunner` now works on memory. Memory leases are process-local and are
  not treated as durable fencing (`durable_writer_fencing = False`), so recovery and
  OD-5a still refuse a plain memory store (#637, #665).
- `sose composition-recovery --rebind-scoped` (and
  `sose.composition.recovery_rebind.rebind_recovery_job_to_scope`) moves an existing
  recovery job from the namespace-wide writer lease to its job-scoped lease, keeping
  its job id and history; `--scoped-writer` runs with the scoped lease. The global
  lease stays the default in 0.13 but is deprecated (see Deprecated) (#637, #666).

### Changed

- The example domains draw from the counter RNG (`CounterRandomSource`), keyed by
  logical identity. manufacturing, mro, order_to_cash and warehouse_fulfillment stay
  on the legacy RNG because they feed frozen evidence; legacy streams are unchanged.
  A database of a migrated example written by 0.12 and resumed now draws new
  decisions from the counter stream (#631, #668).

### Deprecated

- Composition recovery under the namespace-wide writer lease, deprecated in 0.13.0 and
  removed in 0.14.0 (#635). `TradingCustomerRecoveryRunner` without
  `scoped_writer=True` emits a `DeprecationWarning`, and
  `sose composition-recovery` without `--scoped-writer` prints the notice on stderr.
  Move an existing job once with `--rebind-scoped` (or
  `rebind_recovery_job_to_scope`), then run it with `--scoped-writer`. One scoped runner
  handles one `correlation_id`. Re-bind while no occurrence is in flight: 0.14 cannot
  resume an occurrence started under the namespace-wide lease (#672).

### Removed

- Incidental re-exports with no users and a canonical home elsewhere (#632, #667,
  #669): the `sose.backends.simpy` request/store/resource types (use
  `sose.backends.base`) and simpy's own `Container`/`Store`/`FilterStore`/
  `PriorityStore` classes (import them from `simpy`), `loads`/`MemoryPersistence`/`changes_for_dirty_records`
  from `sose.persistence.postgres`, `build_storage_plan` from `sose.cli`, and
  framework classes re-exported by `sose.examples.*.simulation` (including
  `RandomSource`). Modules that keep re-exports now declare them in `__all__`.

## 0.12.0 — 2026-11-20

Release note: `docs/releases/v0.12.0.md`. Completes the deprecation cycle
announced in 0.11.0 and adds owner-qualified organizational boundary routing.

### Added

- Owner-qualified organizational boundary routing (P496-A): v2 boundary messages
  bound to an admitted organization and producer/consumer component and owner,
  routed through `OrganizationBoundaryService`. Generic `BoundaryService` paths
  refuse or skip v2 messages; v1 message ids and codec bytes are unchanged
  (#496, #603).

### Removed (deprecated in 0.11.0)

- `ScenarioRule` (the `sose.scenarios.rules` module), `Engine(rules_for=...)` and
  `Engine.evaluate_entity`. Model external interventions with `Scenario` and
  `ScenarioEngine` (#634).
- The `sose.organizational.od2_legacy_audit` module (#634).
- The OD-2/3/4 module paths renamed in 0.11.0: `od2_actor_time_ledger`,
  `od3_decisions`, `od3_queue_runtime`, `od3_queue_ledger` and
  `od4_command_lineage` are gone; import from `actor_time_ledger`,
  `queue_decisions`, `queue_policy_runtime`, `queue_policy_ledger` and
  `work_command_lineage`. `od2_actor` and `od4_intake` remain only as the
  persisted class paths of `OrganizationalActor` and `ManagementWork`; import
  everything else from `actor_lifecycle` and `work_intake` (#629).

### Changed

- `make_random_source` defaults to `RNGMode.COUNTER` (order-independent draws).
  Pass `mode=RNGMode.LEGACY` to reproduce streams recorded with the legacy RNG;
  `RandomSource` itself is unchanged (#631).
- `BoundaryMessage` rejects a non-integer `contract_version` (bool/float) with
  "contract_version must be a positive integer (not bool/float)"; no in-tree
  producer ever wrote one (#603).
- CI runs PostgreSQL 19 (#658).

## 0.11.0 — 2026-11-20

Release note: `docs/releases/v0.11.0.md`. Completes the extended #634 removal,
announces the next deprecation cycle (removed in 0.12.0) and hardens the
organizational and transition-authority guards.

### Removed (deprecated in 0.9.0)

- Policy-less `TradingCustomerRecoveryRunner`: it raises `TypeError` without
  `resource_policies`. `sose composition-recovery` requires `--postgres-dsn` and
  `--resource-policies`; `--sqlite` is gone. Composition recovery is
  PostgreSQL-backed (#634, #659; tests ported in #656, #657).

### Deprecated (removed in 0.12.0)

- `ScenarioRule`, `Engine(rules_for=...)` and `Engine.evaluate_entity`; use
  `Scenario`/`ScenarioEngine` (#634, #654).
- The `sose.organizational.od2_legacy_audit` module (#634, #654).
- `make_random_source(...)` without an explicit `mode`; the implicit default
  becomes `RNGMode.COUNTER` in 0.12.0 (#631, #654).
- The OD-2/3/4 module paths, renamed to domain names: `od2_actor` →
  `actor_lifecycle`, `od2_actor_time_ledger` → `actor_time_ledger`,
  `od3_decisions` → `queue_decisions`, `od3_queue_runtime` →
  `queue_policy_runtime`, `od3_queue_ledger` → `queue_policy_ledger`,
  `od4_intake` → `work_intake`, `od4_command_lineage` → `work_command_lineage`
  (#629, #655). The persisted class paths
  `sose.organizational.od2_actor:OrganizationalActor` and
  `sose.organizational.od4_intake:ManagementWork` are **kept permanently** so
  existing data decodes.

### Security and integrity

- Opt-in `TransitionAuthority`: chained, owner-independent attested receipts
  with an attributes digest, a constant number of lookups per dispatch, and
  fail-closed handling of rollback and cross-owner forks (#545; #580, #602).
- OD-2 tracked actors: incremental actor-time ledger (#462, #587).
- OD-3 queues: owner-scoped durable ledger with seed anchor, items and
  applied-observation digests, and per-version slots against rollback; queues
  created by earlier versions are adopted on their first application (#463, #588).
- OD-4 intake: each new intervention re-verifies the original Command of every
  earlier paid decision, anchored to the work flow (#464, #589).
- OD-5a #477 bundles: detached RSA-SHA256 attestation verifier, RSA ≥2048,
  RSA-PSS refused (#585).

### Tests and tooling

- Coverage back above the 95% floor (95.5% on main): #591–#597, #599 (#590).
- Benchmarks: persistence, engine and temporal-backend tranches (#610; #611, #612).
- The release upgrade gate now starts from `v0.10.0`.

## 0.10.0 — 2026-11-19

Release note: `docs/releases/v0.10.0.md`. This release completes the ADR-0011
deprecation cycle started in 0.9.0. One window was extended instead.

### Removed (deprecated in 0.9.0)

- Names moved by the quality-ratchet splits can no longer be imported from the
  module they were split out of. Import them from the module that defines them,
  which each 0.9 warning named (#632, #649).
- `PersistentJobRunner` requires job-scoped writers: `scoped_writer_epoch`,
  `claim_scoped_writer` and `transaction(writer_scope=...)`. Persistence without
  them raises `TypeError`. SQLite and PostgreSQL provide them (#637, #650).
- Publishing a new boundary message that has a `causation_id` but no
  `causation_kind` raises `ValueError`. Untyped messages already durable stay
  readable and still satisfy re-derivation (#644, #652).

### Changed

- The #634 deprecation window is **extended to 0.11.0**: policy-less
  `TradingCustomerRecoveryRunner` and the SQLite path of `sose composition-recovery`.
  The roughly 75 recovery tests that use it are ported to PostgreSQL first.
  ADR-0011 gains an amendment allowing (never shortening) extensions (#651).
- The release upgrade gate works for any previous minor: it migrates unowned
  databases and opens owner-qualified ones directly. It now starts from `v0.9.0`.

## 0.9.0 — 2026-11-18

Release note and compatibility contract: `docs/releases/v0.9.0.md`.

### Breaking changes

- **Owner-qualified durable runtime only (ADR-0009).** Every live runtime is
  explicitly owned:
  - `Engine(..., owner_id=...)` is required;
  - the `Persistence` / `UnitOfWork` position, committed-tick and scenario-state
    methods take `owner_id=`;
  - `ScheduledWork`, `Command` and `DomainEvent` carry the owner;
  - the builtin domains' runtime factories (`build_runtime`, `seed_*`) take `owner_id`.
- **SOSE 0.8 SQLite databases are refused, not adopted.** Opening one raises
  `LegacyUnownedSnapshotError` and leaves the file untouched (SQLite snapshot codec
  2, #643). Migrate it offline into a new database with
  `sose migrate-owners --sqlite <old> --output <new> --owner <owner>` (#646). The
  release workflow proves this upgrade path from the real 0.8.0 wheel.

### Deprecated (removed in 0.10.0, ADR-0011)

- `TradingCustomerRecoveryRunner` without `resource_policies`, and with it the
  `--sqlite` path of `sose composition-recovery`. From 0.10, composition recovery
  requires PostgreSQL; use `--postgres-dsn` and `--resource-policies` (#634, #638).
- `PersistentJobRunner` on persistence without scoped writers, including subclasses
  whose `transaction()` lacks `writer_scope` (#637, #640).
- Importing a name from a module it was split out of during the quality-ratchet
  refactors. Each warning names the module to import from instead (#632, #642).
- Publishing a boundary message that has a `causation_id` but no `causation_kind`
  (#644, #647).

### Added

- `sose migrate-owners` / `sose.persistence.owner_migration` (#646):
  - offline, exclusive-lock owner migration of SOSE 0.8 SQLite databases;
  - keeps every identity, records a semantic digest and keeps a rollback copy;
  - verifies the result with the runtime diagnostics.
- Release upgrade gate (`scripts/check_release_upgrade.py`, `release.yml`):
  previous-minor wheel → migration → this release's runtime.
- Job-scoped writer leases on the SQLite backend, with the same contract as
  PostgreSQL. `PersistentJobRunner` claims a lease per job, so independent jobs in
  one namespace no longer fence each other out (#637, #639, #640).
- `sose composition-recovery --postgres-dsn/--namespace/--resource-policies` (#638).
- Deprecation policy and the `sose._deprecation` helpers (ADR-0011, #638).
- Codebase quality ratchet in CI (ADR-0010).
- Organizational composition and admission (ADR-0008), cross-domain boundary
  messages (ADR-0006), PC6 durable recovery, versioned scientific freezes (ADR-0007),
  and the OD-5a preregistered-experiment machinery.

- end-to-end recurring product contract covering domain configuration, persistent scheduler triggers, config revision, process reopen, and analytical sink delivery;

- read-only `sose plan` command resolving domain parameters, storage roles, runtime, and recurring job policy without opening external systems;

- recurring job policy CLI (`job show`, `job set-policy`) for declarative tick-batch configuration;

- CLI storage editing commands (`storage set-authoritative`, `storage add-sink`, `storage remove-sink`) with validate-before-write behavior;

- unified storage plan that classifies authoritative persistence and analytical sinks, validates required capabilities, and exposes a read-only `sose storage` inspection command;

- deterministic recurring-trigger identities derived from timezone-aware
  scheduler occurrence timestamps, exposed through Python and CLI;
- validated `sose config show` / `sose config set` commands for inspecting
  and editing declarative domain parameters without implicitly mutating durable jobs;
- domain-specific runtime controls across every builtin Reference, including
  pause/resume progression controls for otherwise fully automatic reconcilers;
- horizontal conformance that requires each builtin domain to expose at least
  one safe runtime-mutable operational parameter;
- runtime-vs-bootstrap parameter mutability metadata and enforcement for durable
  domain configuration revisions;
- optional Databricks and Snowflake analytical event sinks using idempotent SQL MERGE batches over the durable analytical outbox;

- durable analytical sink outbox with per-sink checkpoints, idempotent event batches, declarative sink configuration, and JSONL reference adapter;

- optional PostgreSQL remote persistence adapter using the shared incremental
  record/delta contract, with real-service CI conformance, restart, revision,
  and concurrent-writer tests;
- PostgreSQL-aware `sose init` scaffold using `SOSE_DATABASE_URL` rather
  than embedding credentials in sose.toml;
- bounded recurring job trigger batches with durable parent ownership, partial
  recovery, historical trigger idempotency, and configurable ticks per trigger;
- horizontal config contract requiring every builtin domain to expose
  domain-specific customizable parameters;
- persistence capability contract and declarative capability requirements for
  storage targets;
- CLI persistence metadata describing tested adapter guarantees;
- read-only `sose doctor` command for config drift, durable checkpoint,
  unresolved-trigger, and runtime consistency checks;
- end-to-end recurring-job acceptance flow from scaffolded MRO config through
  tick, inspect, reopen, and subsequent tick;
- recurring tick reconciliation across every builtin Reference plus the tutorial
  domain, with state-aware idempotent progression instead of end-to-end-only
  execution;
- recurring operational controls for Construction, Manufacturing, P2P,
  Record-to-Report, Transit, Aviation, Credit & Loans, Energy / Utilities,
  Insurance, and Order-to-Cash;
- recurring durable-job reconciliation for ITSM, Hospitals, Field Service,
  Hospitality, and Airports, including configurable capacities and temporal
  boundaries;
- recurring reconciliation hooks for Cards & Payments, Logistics, Telecom,
  Warehouse / Fulfillment, and Subscription / SaaS so durable jobs advance one
  tick per trigger instead of requiring end-to-end example execution;
- operational configuration knobs across Transit, Telecom, Aviation, Logistics,
  Hospitality, Field Service, Cards & Payments, Energy / Utilities,
  Subscription / SaaS, and Warehouse / Fulfillment, with executable evidence
  that overrides change durable truth;
- `sose apply --config sose.toml` for explicit idempotent application of
  edited domain configuration to an existing durable job;
- `sose init --domain <name>` scaffolding generated from each domain's actual
  validated defaults, with roundtrip coverage across the full builtin catalog;
- `sose` command-line interface for config validation, one-tick execution,
  durable inspection, domain discovery, and persistence-adapter discovery;
- declarative sose.toml job configuration with domain parameters, persistence
  adapter selection, runtime backend, and durable job identity;
- persistence adapter registry for memory, SQLite, incremental SQLite, JSONL,
  and optional DuckDB;
- durable recurring SimulationJob orchestration with one logical tick per external trigger, persisted config revisions, pause/resume, and crash-safe position recovery;

- structural copy-on-write UnitOfWork state forks that avoid deep-copying untouched durable records at transaction entry;

- incremental SQLite concurrency semantics covering independent readers,
  alternating writers, stale-cache refresh, lock contention, and conflicting
  Engine commands;
- persistence scaling curves at 10/100/1,000/10,000 durable entities for
  snapshot SQLite, incremental SQLite, JSONL, and DuckDB;
- UnitOfWork dirty-record tracking so record-oriented sinks encode only touched
  semantic identities instead of diffing the entire durable state;
- revision-aware incremental SQLite cache that avoids full record reloads when
  durable state has not changed;
- optional DuckDB persistence sink using the shared record/delta mapping;
- DuckDB benchmark comparison for scheduled execution and reopen/rebuild;
- incremental SQLite persistence using backend-neutral record deltas;
- append-only JSONL journal persistence using the same record-delta contract;
- benchmark comparison across snapshot SQLite, incremental SQLite, and JSONL;
- v0.9 adoption/operations roadmap, persistence adapter decision criteria, and
  explicit SOSE 1.0 readiness checklist;
- reproducible runtime benchmark harness with JSON output, CI smoke execution,
  and weekly/manual full benchmark workflow;
- read-only runtime diagnostics with durable counts, recovery position, and
  stable consistency issue codes;
- transactional SQLite schema migrations with independent schema/codec
  versioning and a tested v1 -> v2 path.

### Changed

- Composition flows publish typed causation (`causation_kind="boundary"`), so the
  causal audit sees no opaque links for current flows. New messages in those flows
  persist the discriminator. Messages recorded untyped are kept as written and
  still satisfy re-derivation (#644, #647).
- Structural refactors driven by the quality ratchet (#615–#628, #636) take the
  baseline from 244 to 24 violations without behaviour change. Moved names stay
  importable from their old modules, with a deprecation warning.
- Live single-instance and untyped modes are no longer labelled "legacy" in the
  code (#633, #645).

## 0.8.0 — 2026-09-28

### Added

- `sose.api` as the compatibility-relevant domain-author facade;
- SQLitePersistence as the first external transactional persistence adapter;
- tagged-JSON durable serialization without pickle;
- built wheel/source-distribution validation in CI;
- release-candidate workflow with tag/version/release-note checks;
- minimal restart-safe getting-started domain and tutorial;
- repeated-restart helper and semantic hardening stress tests;
- Reference conformance and horizontal anti-drift gates across 21 promoted domains;
- Telecommunications, Energy / Utilities, Public Transit / Rail, Field Service,
  Hospitality, Warehouse / Fulfillment, and Subscription / SaaS References.

### Changed

- development direction shifts from domain-frontier expansion to library
  stabilization and adoption;
- public/advanced/compatibility/internal API tiers are now documented;
- release documentation separates chronological changes, milestone closure,
  compatibility policy, and planned gates;
- durable lifecycle patterns for scheduling, Store selection, resources, and
  restart testing were consolidated across References;
- monetary References now preserve currency provenance and enforce explicit
  minor-unit arithmetic where arithmetic actually occurs;
- float-facing minor-unit validation uses ULP-aware tolerance capped strictly
  below half a minor unit instead of an arbitrary magnitude cutoff.

### Fixed

- restart/race defects found through cross-domain review, including resource and
  ScheduledWork lifecycle duplication, Store selection ownership, overlapping
  incident restoration, captured usage replay, appointment expiry cleanup,
  inventory selection eligibility, and monetary odd-cent/zero-partial behavior.

### Compatibility

- new domain/integration code should prefer `sose.api`;
- `context.schedules` remains the durable scheduling contract;
- `context.scheduler` remains compatibility-only;
- concrete optional backends remain explicit imports;
- SQLite persisted dataclass/enum module paths are persistence compatibility
  concerns before 1.0.

### Architectural decisions

- no core Money primitive yet;
- no generic TemporalCapacity primitive yet;
- no generic QualifiedResource primitive yet;
- no generic inventory-ledger primitive yet.

The v0.8 milestone is complete when the release commit passes the Python
3.12/3.13/3.14 matrix, coverage, distribution build/install smoke, and release
candidate metadata validation.

## 0.7.0 — 2026-09-26

### Added

- durable FIFO, priority, and filter Store semantics;
- durable Store get completion results and terminal request identity;
- durable Container definitions, levels, intents, and terminal operation results;
- crash-consistent durable preemption with terminal preemption records;
- full v0.7 multi-restart runtime equivalence gate;
- deterministic crash-injection test utilities and recovery matrix;
- reusable persistence conformance suite;
- named runtime recovery participants and explicit recovery ordering;
- CI matrix for Python 3.12, 3.13, and 3.14 with an 80% branch-coverage gate;
- formal cross-domain implementation blueprints.

### Changed

- Runtime recovery validates the complete durable plan before reconstruction.
- Durable Container replay is ordered explicitly by semantic sequence.
- Container quantities reject non-finite values.
- Runtime reconstruction is coordinated through named participants instead of
  subsystem-specific RuntimeRebuilder arguments.
- README and durable-runtime architecture documentation now describe the v0.7
  boundary.

### Compatibility

- `context.schedules` is the durable scheduling API.
- `context.scheduler` remains a legacy in-memory compatibility bridge and
  should not be used by new domain examples.
- SimPy-native environments, processes, events, queues, callbacks, requests,
  and generators remain intentionally non-durable.

### Architectural boundary

```text
durable semantic truth
    ≠
backend-native execution state
```

The next milestone is domain implementation, beginning with operational examples
that exercise the complete durable runtime.
