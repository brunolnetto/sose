# Generate an integrated commerce export

This guide is for a consumer of an end-to-end commerce population, such as the
DGM-AB analytical benchmark of sqldim
([brunolnetto/sqldim#204](https://github.com/brunolnetto/sqldim/issues/204)).
It explains how to generate one export in which the storefront, Warehouse
Fulfillment, Logistics, Warehouse Management and Procure-to-Pay records come
from one simulated organization, under one seed and one cutoff (#1029, part of
#1020).

## One command

```bash
sose commerce-export --profile small --output out/commerce
# or, from your own configuration file:
sose commerce-export --config commerce.toml --output out/commerce
```

The same in Python:

```python
from sose.examples.commerce_run import SMALL_PROFILE, generate_commerce_export

result = generate_commerce_export(SMALL_PROFILE, "out/commerce")
assert result.complete
```

`sose commerce-export` is
`sose organization-export --organization commerce` (#1078): commerce is declared
as data in
[`src/sose/examples/organizations/commerce.toml`](../../src/sose/examples/organizations/commerce.toml),
and both commands write the same bytes. See
[Run and export any declared organization](organization-export.md).

The bundled small profile is
[`src/sose/examples/commerce_run/profiles/small.toml`](../../src/sose/examples/commerce_run/profiles/small.toml).
Copy it to start your own configuration.

## The configuration file

One TOML (or JSON) file describes the run (`CommerceRunConfig`):

| Key | Meaning |
|---|---|
| `organization_id` | The organization; part of every derived seed. |
| `root_seed` | The one seed of the run. Every job's `random_seed` is `organization_component_seed(root_seed, organization_id, job_id)` (#965); the storefront workload takes the storefront's seed. |
| `cutoff` | An ISO 8601 duration after the storefront's `start_at`, a whole number of ticks: the common cut of every job. |
| `[storefront]`, `[workload]` | The storefront configuration and its workload (ADR-0012), with the opt-in accounts (#1021), categories (#1022), promises and item returns (#1023) and campaign contacts (#1024). |
| `[warehouse_fulfillment]` | Its `storefront_intake` (#1025); `origin_warehouses` defaults to the network's warehouses. |
| `[warehouse_management]` | Its `network` (#1027); `purchasing` is always the P2P job. With `count_calendars` (#1062), every count is a `warehouse_stock_count` row. |
| `[p2p]` | Its supplier `population` (#1028). |
| `[logistics]` | Its `fulfillment_intake` (#1026). |

A component may not set `random_seed`, the workload may not set `seed`, and the
jobs other than the storefront may not set `start_at` or `tick_step`: they take
the storefront's tick grid. The configuration is refused otherwise.

## What the export holds

```text
out/commerce/
  sose_export/v1/run_id=<run_id>/next_tick=<n>/   one canonical export partition per job
  bindings/<job_id>.bindings.json                   dataset bindings (#753)
  contracts/<job_id>/<dataset>.odcs.yaml            ODCS v3 contracts (#1031)
  seed-manifest.json                                root seed and each job's derived seed (#943)
  references.json                                   the referential check report
  commerce-run.json                                 the directory's claim: this run's configuration hash
  commerce-manifest.json                            written last
```

Each partition is the job's [canonical export](../architecture/canonical-export-contract.md),
with its own `manifest.json`; all five share the same `next_tick` and logical
time. `commerce-manifest.json` indexes them (ADR-0023: it does not restate the
canonical manifests) and records the SOSE version and commit, the validated
configuration and its SHA-256, the root seed, the cut, the seed manifest digest,
the referential check summary and the SHA-256 of every other file. The commit is
read from the SOSE Git checkout, and is null for an installed package.

`verify_commerce_export(directory)` checks every file against the manifest and
runs the referential check again.

## Determinism and restart

The same SOSE version, configuration and seed give files with identical
hashes. Another `root_seed` gives different data. Without `--state` the run is
held in memory. With `--state run.sqlite3` it is durable: a run stopped part way
(`--max-triggers`, or a crash between triggers) and started again with the same
command resumes at the first trigger some job has not committed, and writes the
bytes of a run that never stopped. A state file holds one run; one whose jobs
carry other seeds is refused, and so is an export directory that already holds
another run's cut.

## How the domains link

| Link | Column |
|---|---|
| fulfillment order -> storefront order | `warehouse_storefront_order.storefront_order_id` |
| fulfillment order -> its shipments | `warehouse_storefront_order.shipment_ids` (each id) |
| shipment -> fulfillment order, storefront order | `warehouse_shipment.order_id`, `.storefront_order_id` |
| shipment item -> order item | `warehouse_shipment.items[].line` and `.sku` = `storefront_order.lines[line][0]` |
| delivery -> shipment | `logistics_delivery.warehouse_shipment_id` |
| reading, freight -> delivery | `logistics_route_reading.delivery_id`, `logistics_freight_charge.delivery_id` |
| reading -> its cause | `logistics_route_reading.causation_id`: an earlier reading, of the same delivery or, for a problem that spread (#1059), of another one; the first reading's is its delivery's `message_id` |
| pick -> shipment | `warehouse_stock_pick.warehouse_shipment_id` |
| stock movement -> its cause | `warehouse_stock_movement.cause_type` and `.cause_id` (null for an adjustment) |
| purchase order -> reorder, contract, supplier | `p2p_purchase_order.replenishment_id`, `.contract_id`, `.supplier_id` |
| receipt -> purchase order | a `receipt` movement's `cause_id` is the purchase order's `replenishment_id` |
| order -> campaign contacts | `storefront_order_contact.order_id`, `.contact_id` |
| return line -> order item | `storefront_return_line.order_id`, `.line`, `.sku`, `.return_id` |

The referential check (`sose.examples.commerce_run.references`) is collected from
the declarations of the five domains and the boundary contracts
(`src/sose/examples/organizations/domains/`, `contracts/`). It reads only the
exported files and fails the export, before its manifest is written, when any
of these references does not resolve, when an item is not an item of its order,
when a route reading's cause is not strictly earlier than it (or, for a first
reading, is not its delivery's hand-over message), when a delivered delivery has
no delivery reading,
when two paths to one storefront order disagree, when a shipped shipment has no
delivery or pick, when a received purchase order has no receipt, or when a
released order has no fulfillment order or a reorder no purchase order, unless
it happened in the cut's last tick (below).

The export directory must be absent, empty, or hold this same run left part way
(`commerce-run.json` records the configuration hash): another run's files are
refused, never mixed in. The manifest hashes only the files this run wrote, and
stale contract files are removed.

## Known limitations

These are facts of the simulated process, kept in the export and counted by
name in `references.json` (`known_limitations`); they are never dangling
references:

- **Fulfillment exceptions are not fed back** (#1054). A short pick in the
  network (`warehouse_stock_pick.units_short > 0`) does not change the
  storefront order, which keeps the delivery it assumed
  (`short_pick_not_fed_back`).
- **The storefront does not consume the delivery notice.** Logistics publishes
  `logistics.shipment_delivered`, but the storefront order is `delivered` after
  its own `delivery_lead_time`, so it can be delivered before the carrier
  delivered every shipment (`storefront_delivered_before_carrier`). The actual
  delivery is `logistics_delivery` and its `delivered` reading, joined by
  `storefront_order_id`.
- **The cut's last tick.** A producer and its consumer run in the same trigger,
  but a consumer's first transition on what it received runs at the next tick.
  A storefront order released in the last tick `(cut - tick_step, cut]` has no
  fulfillment order yet (`released_in_the_last_tick`), and a reorder placed in it
  is bought at the next tick (`reordered_in_the_last_tick`). Both facts carry
  that `window`; the same gap anywhere earlier is a dangling reference.
- **Route readings arrive late only when asked.** By default a reading is
  recorded in the first tick that reaches its `observed_at`, the `entered_at` of
  its state entry. The opt-in `fulfillment_intake.recording_lag` (#1060) records a
  drawn share of readings later, never before its cause, so a reading observed
  but not yet recorded at the cut is not exported, and a delivery is `delivered`
  only with its delivery reading in the export (both are checked). ADR-0015's
  `late_arrival` fault is different: it moves a row's ingestion stamp after the
  cut, on a faulted copy, and leaves the history in order.

## Size and time

The small profile is a day of hourly ticks (`cutoff = "PT24H"`, 24 triggers).
With `root_seed = 20261225` at SOSE 0.14.0 it exports 210 storefront orders with
226 order items (335 units), 5 379 checked references and none dangling, in
about 7 MB (144 files). Generation took 222 to 333 s across runs
(`generate_commerce_export`, in memory) on a WSL2 laptop under a load average of
8 to 10 from other work, so
expect less on an idle machine. Most of the time is the boundary scans that read
the whole event log at every trigger (#1042), so it grows faster than linearly
with the population and the number of ticks. A durable `--state` SQLite run is
slower again (about 3.5 times in a 20-trigger measurement). The tests use a
sixteen-trigger configuration (`tests/support/commerce_run.py`); it also turns on the
Logistics route exceptions (#1058) and lets half of them spread to another shipment
(#1059), so its export carries `exception` readings, some caused across shipments, for
the referential check; a third of its readings reach the job late (#1060).
