# Run and export any declared organization

`sose organization-export` builds, statically admits, runs and exports an organization
declared as data (#1078, part of #1075). It generalizes
[`sose commerce-export`](commerce-export.md) (#1029): commerce is the first
declared organization, and `commerce-export` is the same run of it, with the
same bytes.

```bash
sose organization-export --organization commerce --profile small --output out/commerce
sose organization-export --organization commerce --config commerce.toml --output out/commerce \
  [--state run.sqlite3] [--max-triggers N]
# A declaration file outside the package:
sose organization-export --organization my_org.toml --config run.toml --output out/my_org
```

The same in Python:

```python
from sose.examples.organization_run import admit, generate_organization_export

organization = admit("commerce")
result = generate_organization_export(organization, organization.declaration.profile("small"), "out/commerce")
assert result.complete and result.manifest["references"]["dangling"] == 0
```

The run, restart, export layout and referential check are those of
`commerce-export`; only the file names of the manifest and the run marker come
from the declaration (`organization-manifest.json` and `organization-run.json`
by default; commerce keeps `commerce-manifest.json` and `commerce-run.json`).
The command prints the outcome and the static fingerprint of the statically admitted organization.

## Declarations

Three kinds of TOML file, package data of `sose.examples.organizations`
(`src/sose/examples/organizations/`). A new organization or boundary contract
adds files there and, when it has rules beyond plain references, one small module
under `organizations/checks/`. No Python registry changes.

### An organization: `<id>.toml`

| Key | Meaning |
|---|---|
| `id`, `version`, `description` | The organization. `id` is the default `organization_id` of its run configuration. |
| `clock` | The job whose `start_at` and `tick_step` every other job takes. |
| `initialize` | Optional order in which the jobs are initialized (by default, the job order). |
| `[profiles]` | Bundled run configurations by name, relative to the `sose.examples` package. |
| `[export]` | `kind`, `label`, `manifest` and `run_marker` of the export. |
| `[[job]]` | `id` (job and component id, and the run configuration's section), `domain`, `trigger` (the trigger namespace: a job ticks with trigger id `t<n>:<trigger>`) and, for a workload job, `workload` (the section of its workload). |
| `[[boundary]]` | `id`, `contract` (a declared contract), `producer` and `consumer` (job ids). |
| `[[step]]` | One trigger, in order: `tick = "<job>"` or `publish = "<boundary>"`. Every job ticks once and every boundary is published once. A publication reads its producer's durable transitions up to the producer's logical time. |

See `src/sose/examples/organizations/commerce.toml` and the minimal test
organization `tests/support/organizations/storefront_delivery.toml` (two
boundaries).

A job id is a section of the run configuration, so it may not be `organization_id`,
`root_seed`, `cutoff` or an attribute of a pydantic model (`mro`, `copy`, `json`, ...):
an MRO job is named `maintenance`, say.

### A boundary contract: `contracts/<name>.toml`

| Key | Meaning |
|---|---|
| `name`, `version` | The ADR-0006 contract. |
| `producer` or `producers` | The one producer domain, or, for a producer-independent contract (#1077), several, or `["*"]` for any domain. |
| `consumers` | The domains that may consume it; `["*"]` for a reply whose destination the publisher reads from the message. |
| `publish` | The publisher, `module:function` under `sose.examples`, called as `publish(persistence, owner_id=<producer job>, until=<logical time>, destination=<consumer domain>)`. |
| `destination_argument` | `false` for a publisher with one fixed (or message-derived) destination and no `destination` argument. |
| `[source]` | Producer domain -> `module:name` of its source, for a producer-independent publisher `publish(persistence, source, *, owner_id, until[, destination])`. A function is called with the producer job and returns one source or a tuple (the publisher runs once per source); any other object is the source itself. Required with `producers`; every producer of the organization needs one. |
| `[intake]` | Consumer domain -> the block of its configuration that turns the intake on (`{}` when the run configuration leaves it unset). |
| `[consume]` | Consumer domain -> `module:name` of the `(name, version)` key its intake reads deliveries with. Every consumer with an `[intake]` names one; admission compares it with the contract's `name` and `version`. |
| `[wire]` | Consumer domain -> `wire(producer, consumer, *, producer_id, consumer_id)`, which completes the two job configurations in place (the network's `purchasing` job, the intake's `origin_warehouses`). |
| `[[reference]]`, `[[rule]]` | What the contract adds to the referential check; `consumer` and `producer` limit an entry to one destination or source domain. |

### A domain: `domains/<domain>.toml`

The domain's own `[[reference]]` and `[[rule]]` entries and, only when its
definition registers no StateChart types, its `statecharts`. A domain without a
file adds nothing to the check.

A `[[reference]]` says `child.column` names an `entity_id` of `parent` in the same
export (`nullable`, `many` for a list column, `also` for other columns it may name,
`parent_column` for a key other than `entity_id`). A typed reference names
`type_column` instead of `parent`: the child row's column that holds the parent's
entity type, for a requester that may be any domain (#1077).
A `[[rule]]` names `check = "module:function"`, a function of
`sose.examples.organization_run.Check` that states what must hold, what may wait for
the tick after the cut, and the facts the run keeps on purpose (known limitations).

### The shared contracts of #1077

| Contract | Producers | Consumers | Sources |
|---|---|---|---|
| `p2p.material_requested` | `manufacturing`, `construction` | `p2p` | `manufacturing` (its production orders' `wait_for_material`) |
| `p2p.material_received`, `p2p.material_declined` | `p2p` | `manufacturing` | — |
| `mro.maintenance_requested` | any | `mro` | `aviation` (its failed inspections) |
| `mro.maintenance_completed` | `mro` | `aviation` | — |
| `ledger.postable_fact` | any | `record_to_report` | `order_to_cash` (`organizations/checks/finance.py`: invoices and collections, in the job's currency) |
| `billing.payment_requested` | any | `cards_payments` | `order_to_cash` (`organizations/checks/finance.py`: card payment attempts) |
| `billing.payment_outcome` | `cards_payments` | any (the requester) | — |

A domain named as a producer but without a source (construction) is refused at
admission until it declares one. P2P's `material_intake.sources`, MRO's
`maintenance_intake.sources`, Manufacturing's `purchasing` and Aviation's
`maintenance_provider` name the other side's domain, which a `[wire]` function is
not given: a run configuration sets them, and these contracts declare no intake.

### Organizations of the inventory: `static/<id>.toml`

Three organizations of the [organization inventory](../architecture/organization-inventory.md)
(#1076) are declared with every boundary that has an ADR-0006 contract, and admit
statically: `industrial_manufacturer` (6 boundaries), `airport_ecosystem` (2) and
`trading_company` (8). They are not bundled organizations: they have no profile and
do not run. The inventory's missing boundaries have no contract, and the trading
company's composed-flow contracts (`o2c.*`, `warehouse.*`,
`accounting.entry_requested`, `logistics.delivery_completed`,
`p2p.inventory_receipt_ready`) have no boundary publisher, so neither is declared.
Their checks are the referential checks of the opt-in compositions of #1077: the
procured plant, the maintained fleet and Order to Cash's finance.

## The referential check

The organization collects its check from its declarations: the references and
rules of each job's domain, and those of each boundary's contract that apply to
the boundary's consumer domain, each once. A contract that is not in the
organization adds nothing: the minimal test organization checks the storefront,
fulfillment and logistics links, and none of the network's or P2P's.

## Static admission

`admit` is a static admission: it checks the declarations, not the domains'
audited process evidence. It refuses, before anything runs:

- a declaration whose jobs, boundaries or steps are inconsistent (an unknown
  job, a job ticked twice, a boundary never published, a duplicate section);
- a boundary whose contract is not declared, is not produced by the producer's
  domain, or is not consumed by the consumer's domain, and a producer-independent
  contract without a source for the producer;
- a contract whose `name` and `version` are not the ones its publisher's module
  declares (a `*CONTRACT_NAME` with its `CONTRACT_VERSION`, as the organization
  inventory reads them), or not the `[consume]` key the consumer's intake reads, so a
  wrong version never reaches a `BoundaryBinding` or the static fingerprint;
- a job of an unknown domain, a publisher, source, wiring or rule that does not
  resolve, and a domain without StateChart types.

A module that declares two contracts (P2P's `receipt_handoff` and
`requisition_handoff`) is not told apart statically: a test runs each of their
declared publishers once on a small run and checks the contract every message it
emits carries (`tests/integration/sose/examples/organization_run/test_declared_publishers.py`).

The admitted organization is a static `OrganizationDefinition` (#495): one
component per job, one `BoundaryBinding` per boundary, one `ScheduledJob` per
job; its static fingerprint identifies the declared topology. This is not
`validate_organization_admission`, which needs PC6 process manifests the workload
domains do not have yet and refuses every boundary cycle. Here a cycle (commerce's
Warehouse Management and P2P) is admitted because one trigger ticks each job once
and publishes each boundary once: the loop advances one tick per trigger.

## Determinism and restart

Every job's seed is `organization_component_seed(root_seed, organization_id,
job_id)`. The run resumes at the first trigger some job has not committed, so a
run stopped part way and started again on the same `--state` writes the bytes of
a run that never stopped.
